package org.shslab.shscode

import android.content.Context
import android.net.ConnectivityManager
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.system.Os
import android.util.Base64
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import org.json.JSONObject
import java.io.File
import java.io.InputStream
import java.nio.file.Files
import java.security.DigestInputStream
import java.security.KeyStore
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.zip.ZipInputStream
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

// Android may alias the app data directory. Resolve that prefix once in the
// path, keeping the workspace and its children subject to the editor's link checks.
internal val Context.work get() = File(filesDir.canonicalFile, "workspace").apply { mkdirs() }

internal class Vault(context: Context) {
    private val prefs = context.getSharedPreferences("connection", Context.MODE_PRIVATE)
    private val alias = "shscode-provider-v1"
    fun reset() {
        KeyStore.getInstance("AndroidKeyStore").apply { load(null); deleteEntry(alias) }
        check(prefs.edit().remove("profile").commit())
    }
    private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(alias, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance("AES", "AndroidKeyStore")
        generator.init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256).build())
        return generator.generateKey()
    }
    fun save(profile: JSONObject) {
        // Preserve the Python secrets store across model changes and restarts.
        val fernet = load()?.optString("fernet").orEmpty().ifEmpty {
            Base64.encodeToString(ByteArray(32).also(SecureRandom()::nextBytes), Base64.NO_WRAP or Base64.URL_SAFE)
        }
        val dataToSave = JSONObject(profile.toString()).put("fernet", fernet)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key())
        val data = cipher.iv + cipher.doFinal(dataToSave.toString().toByteArray())
        check(prefs.edit().putString("profile", Base64.encodeToString(data, Base64.NO_WRAP)).commit())
    }
    fun load(): JSONObject? {
        val data = Base64.decode(prefs.getString("profile", null) ?: return null, Base64.NO_WRAP)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, data, 0, 12))
        return JSONObject(String(cipher.doFinal(data, 12, data.size - 12), Charsets.UTF_8))
    }
}

internal fun removeTree(file: File) {
    if (!Files.isSymbolicLink(file.toPath())) file.listFiles()?.forEach(::removeTree)
    Files.deleteIfExists(file.toPath())
}

internal suspend fun extract(
    input: InputStream, root: File, sha: String, expected: Int,
    link: (String, File) -> Unit, progress: (Int) -> Unit,
) {
    val digest = MessageDigest.getInstance("SHA-256")
    val links = mutableListOf<Pair<String, File>>()
    var count = 0
    val coroutine = currentCoroutineContext()
    val buffer = ByteArray(128 * 1024)
    val source = DigestInputStream(input.buffered(buffer.size), digest)
    ZipInputStream(source).use { zip ->
        while (true) {
            val entry = zip.nextEntry ?: break
            coroutine.ensureActive()
            val path = entry.name.substringAfter('/')
            require(entry.name.getOrNull(1) == '/' && path.split('/').none { it in listOf("", ".", "..") })
            val out = File(root, path)
            when (entry.name.first()) {
                'D' -> check(out.isDirectory || out.mkdir()) { "Cannot create $path" }
                'L' -> links.add(String(zip.readBytes(), Charsets.UTF_8) to out)
                'X', 'F' -> {
                    check(!out.exists()) { "Duplicate file: $path" }
                    out.outputStream().use { file ->
                        while (true) {
                            val n = zip.read(buffer)
                            if (n < 0) break
                            file.write(buffer, 0, n)
                        }
                    }
                    if (entry.name.first() == 'X') check(out.setExecutable(true, true))
                }
                else -> error("Invalid archive record")
            }
            if (++count % 250 == 0) progress(count)
        }
        // Digest the central directory too (ZipInputStream stops at its start).
        while (source.read(buffer) != -1) coroutine.ensureActive()
    }
    val actual = digest.digest().joinToString("") { "%02x".format(it) }
    check(count == expected && actual == sha) {
        "Installation archive is incomplete or corrupt ($count/$expected entries; ${actual.take(12)} instead of ${sha.take(12)})."
    }
    links.forEach { (target, dest) -> link(target, dest) }
    progress(count)
}

internal class Runtime(private val context: Context) {
    private val base = context.filesDir
    private val guest = File(base, "linux")
    private val home = File(base, "home").apply { mkdirs() }
    private val nativeDir = context.applicationInfo.nativeLibraryDir

    suspend fun install(runtimeUrl: String, localFile: android.net.Uri?, progress: (String, Float) -> Unit) {
        val manifest = JSONObject(context.assets.open("runtime.json").bufferedReader().use { it.readText() })
        val source = localFile?.let { uri -> { checkNotNull(context.contentResolver.openInputStream(uri)) } }
        installPayload(base, manifest, runtimeUrl, source, { context.assets.open("core.shs") },
            { target, file -> Os.symlink(target, file.path) }, progress)
    }

    fun dns() {
        val manager = context.getSystemService(ConnectivityManager::class.java)
        val servers = manager.getLinkProperties(manager.activeNetwork)?.dnsServers.orEmpty()
        File(guest, "etc/resolv.conf").writeText(servers.joinToString("") { "nameserver ${it.hostAddress}\n" })
    }

    fun start(): Process {
        dns()
        val command = listOf("$nativeDir/libproot.so", "--kill-on-exit", "--link2symlink", "--sysvipc",
            "-0", "-r", guest.path, "-b", "/dev", "-b", "/proc", "-b", "/sys",
            "-b", "$home:/home/shs", "-b", "${context.work}:/workspace", "-w", "/workspace",
            "/usr/bin/env", "-i", "HOME=/home/shs", "USER=shs", "LANG=C.UTF-8", "TMPDIR=/tmp",
            "PATH=/opt/shs/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", "SHELL=/bin/bash", "TERM=xterm-256color",
            "PYTHONPATH=/opt/shs", "SHSCODE_HOME=/home/shs/.shscode", "SHSCODE_WORKSPACE=/workspace",
            "PLAYWRIGHT_BROWSERS_PATH=/opt/browsers", "OPENBLAS_NUM_THREADS=1", "APP_ENV=prod",
            "python3", "-P", "-u", "/opt/shs/bridge.py")
        return ProcessBuilder(command).directory(base).apply {
            environment().apply {
                clear()
                put("PATH", "/system/bin")
                put("LD_LIBRARY_PATH", "$guest/opt/launcher")
                put("PROOT_TMP_DIR", context.cacheDir.path)
                put("PROOT_LOADER", "$nativeDir/libloader.so")
                put("PROOT_NO_SECCOMP", "1")
            }
        }.start()
    }
}

internal suspend fun installPayload(base: File, manifest: JSONObject, runtimeUrl: String, source: (() -> InputStream)?,
                                   core: () -> InputStream, link: (String, File) -> Unit, progress: (String, Float) -> Unit) {
        val guest = File(base, "linux")
        val linuxMeta = manifest.getJSONObject("linux.shs")
        val coreMeta = manifest.getJSONObject("core.shs")
        val linuxVersion = linuxMeta.getString("sha256")
        val coreVersion = coreMeta.getString("sha256")
        val previous = File(base, "previous")
        if (previous.exists() && !guest.exists()) check(previous.renameTo(guest))
        if (previous.exists()) removeTree(previous)
        val currentCore = File(guest, "opt/shs")
        val oldCore = File(guest, "opt/shs.previous")
        if (!currentCore.exists() && oldCore.exists()) check(oldCore.renameTo(currentCore))
        else if (currentCore.exists() && oldCore.exists()) removeTree(oldCore)
        val linuxMarker = File(guest, ".linux-version")
        val coreMarker = File(guest, ".core-version")
        val linuxCurrent = linuxMarker.isFile && linuxMarker.readText() == linuxVersion
        val coreCurrent = linuxCurrent && File(currentCore, "bridge.py").isFile &&
            coreMarker.isFile && coreMarker.readText() == coreVersion
        if (linuxCurrent && coreCurrent) return
        if (!linuxCurrent) {
            val downloadDir = File(base, "downloads")
            val archive = File(downloadDir, "$linuxVersion.shs")
            val url = runtimeUrl.trim().ifBlank { linuxMeta.optString("url") }
            check(url.isNotBlank() || source != null) {
                "In Settings, select linux.shs or enter its HTTPS download URL, then save to retry."
            }
            val stage = File(base, "staging")
            if (stage.exists()) removeTree(stage)
            val size = linuxMeta.getLong("size")
            val needed = (size - (archive.takeIf { it.isFile }?.length() ?: 0L))
                .coerceAtLeast(0L)
            check(base.usableSpace > linuxMeta.getLong("bytes") + needed + 500_000_000) {
                "Not enough free storage to download and extract the Linux runtime. Free space and retry; your workspace is preserved."
            }
            val transfer: (Long) -> Unit = { received ->
                val action = if (source == null) "Downloading" else "Copying"
                progress("$action Linux • ${received / 1_048_576} of ${size / 1_048_576} MiB",
                    received.toFloat() / size * .25f)
            }
            if (source == null) downloadArchive(url, archive, size, linuxVersion, transfer)
            else importArchive(source(), archive, size, linuxVersion, transfer)
            check(stage.mkdir())
            val total = linuxMeta.getInt("entries")
            extract(archive.inputStream(), stage, linuxVersion, total, link) { count ->
                progress("Installing Linux • $count of $total files", .25f + count * .70f / total)
            }
            File(stage, ".linux-version").writeText(linuxVersion)
            if (guest.exists()) check(guest.renameTo(previous))
            try {
                check(stage.renameTo(guest))
            } catch (e: Exception) {
                if (previous.exists() && !guest.exists()) previous.renameTo(guest)
                throw e
            }
            if (previous.exists()) removeTree(previous)
            archive.delete()
        }
        if (!coreCurrent) {
            val stage = File(base, "core-staging")
            if (stage.exists()) removeTree(stage)
            check(stage.mkdir())
            val total = coreMeta.getInt("entries")
            extract(core(), stage, coreVersion, total, link) { count ->
                progress("Updating SHS Code • $count of $total files", .95f + count * .05f / total)
            }
            val current = File(guest, "opt/shs")
            val incoming = File(stage, "opt/shs")
            val old = File(guest, "opt/shs.previous")
            if (!current.exists() && old.exists()) check(old.renameTo(current))
            else if (current.exists() && old.exists()) removeTree(old)
            if (current.exists()) check(current.renameTo(old))
            try {
                check(incoming.renameTo(current))
                val markerTemp = File(guest, ".core-version.tmp")
                markerTemp.writeText(coreVersion)
                check(markerTemp.renameTo(coreMarker))
                removeTree(old)
            } catch (e: Exception) {
                if (!current.exists() && old.exists()) old.renameTo(current)
                throw e
            }
            removeTree(stage)
        }
}
