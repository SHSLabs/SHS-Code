package org.shslab.shscode

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import android.util.Base64
import androidx.documentfile.provider.DocumentFile
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import org.json.JSONObject
import java.io.File
import java.io.InputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption

internal fun child(parent: File, name: String): File {
    require(name.isNotBlank() && name !in listOf(".", "..", ".sessions") && '/' !in name && '\u0000' !in name) {
        "Choose a file name without paths or reserved names."
    }
    return File(parent, name).also { require(!Files.isSymbolicLink(it.toPath())) { "Use the terminal for links." } }
}

internal fun readText(input: InputStream, limit: Int): String {
    val bytes = input.use { source ->
        val buffer = ByteArray(limit + 1)
        var count = 0
        while (count < buffer.size) {
            val n = source.read(buffer, count, buffer.size - count)
            if (n < 0) break
            count += n
        }
        buffer.copyOf(count)
    }
    require(bytes.size <= limit && 0.toByte() !in bytes) { "Choose UTF-8 text up to ${limit / 1024} KiB." }
    return bytes.decodeToString(throwOnInvalidSequence = true)
}

internal fun Context.attachment(uri: Uri): JSONObject {
    val name = contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
        if (it.moveToFirst()) it.getString(0) else null
    } ?: "document.txt"
    val text = readText(checkNotNull(contentResolver.openInputStream(uri)), 65536)
    require(text.isNotEmpty()) { "This file is empty." }
    return json("name" to name, "data" to Base64.encodeToString(text.toByteArray(), Base64.NO_WRAP))
}

/** A model can be many GiB. Stream it outside the project until the copy succeeds. */
internal suspend fun importModel(base: File, workspace: File, source: InputStream, progress: (Long) -> Unit): String =
    source.buffered(256 * 1024).use { input ->
        val magic = "GGUF".toByteArray()
        require(magic.all { input.read() == it.toInt() }) { "Select a GGUF model file." }
        val tmp = File.createTempFile("model-", ".part", base)
        try {
            tmp.outputStream().use { out ->
                out.write(magic)
                val block = ByteArray(256 * 1024)
                var size = magic.size.toLong()
                while (true) {
                    currentCoroutineContext().ensureActive()
                    val n = input.read(block)
                    if (n < 0) break
                    out.write(block, 0, n)
                    size += n
                    progress(size)
                }
                require(size >= 24) { "The GGUF header is incomplete." }
            }
            val file = child(workspace, if (workspace.resolve("model.gguf").exists()) "${tmp.nameWithoutExtension}.gguf" else "model.gguf")
            Files.move(tmp.toPath(), file.toPath())
            "/workspace/${file.name}"
        } finally { tmp.delete() }
    }

internal fun saveText(root: File, file: File, original: String, text: String) {
    check(file.canonicalFile == file.absoluteFile && file.toPath().startsWith(root.toPath())) { "Workspace path changed" }
    check(file.isFile && readText(file.inputStream(), 1024 * 1024) == original) { "File changed on disk. Reopen it before saving." }
    require(text.toByteArray().size <= 1024 * 1024) { "Editor limit: 1 MiB" }
    val temp = File.createTempFile(".edit-", null, file.parentFile)
    try {
        temp.writeText(text)
        if (file.canExecute()) check(temp.setExecutable(true))
        Files.move(temp.toPath(), file.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
    } finally { temp.delete() }
}

/** Import into a staging directory; never merge over a user's edited files. */
internal fun Context.importFolder(uri: Uri): String {
    val source = checkNotNull(DocumentFile.fromTreeUri(this, uri))
    val stage = Files.createTempDirectory(filesDir.toPath(), "import").toFile()
    fun copy(dir: DocumentFile, dest: File, depth: Int) {
        require(depth < 100) { "Folder nesting exceeds 100 levels" }
        for (doc in dir.listFiles()) {
            val name = checkNotNull(doc.name)
            if (name == ".sessions") continue
            val target = child(dest, name)
            if (doc.isDirectory) {
                check(target.mkdir())
                copy(doc, target, depth + 1)
            } else {
                check(target.createNewFile())
                checkNotNull(contentResolver.openInputStream(doc.uri)).use { input ->
                    target.outputStream().use { input.copyTo(it) }
                }
            }
        }
    }
    try {
        copy(source, stage, 0)
        val files = stage.listFiles().orEmpty()
        val target = if (work.listFiles().orEmpty().all { it.name == ".sessions" }) work else {
            val folder = child(work, (source.name ?: "project") + "-" + System.currentTimeMillis())
            check(folder.mkdir())
            folder
        }
        for (file in files) {
            val out = child(target, file.name)
            check(!out.exists() && file.renameTo(out)) { "Could not import ${file.name}" }
        }
        return "Imported to /workspace/" + target.relativeTo(work).path
    } finally { removeTree(stage) }
}

internal fun Context.exportFolder(uri: Uri): String {
    val tree = checkNotNull(DocumentFile.fromTreeUri(this, uri))
    val snapshot = checkNotNull(tree.createDirectory("SHS-${System.currentTimeMillis()}"))
    var skipped = 0
    fun copy(src: File, dest: DocumentFile) {
        for (file in checkNotNull(src.listFiles())) {
            if (file.name == ".sessions" || Files.isSymbolicLink(file.toPath())) { skipped++; continue }
            if (file.isDirectory) copy(file, checkNotNull(dest.createDirectory(file.name)))
            else if (file.isFile) {
                val doc = checkNotNull(dest.createFile("application/octet-stream", file.name))
                checkNotNull(contentResolver.openOutputStream(doc.uri)).use { output ->
                    file.inputStream().use { it.copyTo(output) }
                }
            }
        }
    }
    copy(work, snapshot)
    return "Exported ${snapshot.name}. Skipped $skipped links or session folders."
}
