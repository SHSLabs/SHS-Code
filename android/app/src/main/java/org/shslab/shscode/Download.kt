package org.shslab.shscode

import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URI
import java.security.MessageDigest
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.delay

internal fun runtimeUri(value: String): URI = URI(value).also {
    require(it.host != null && it.userInfo == null && it.fragment == null &&
        (it.scheme == "https" || it.scheme == "http" && it.host in setOf("localhost", "127.0.0.1", "::1", "[::1]"))) {
        "Use an HTTPS runtime URL, or loopback HTTP for development."
    }
}

internal suspend fun downloadArchive(url: String, partial: File, size: Long, sha: String,
                                     progress: (Long) -> Unit) {
    var uri = runtimeUri(url)
    val coroutine = currentCoroutineContext()
    partial.parentFile?.mkdirs()
    if (partial.length() > size) partial.delete()
    for (attempt in 0..5) {
        if (partial.length() == size) break
        coroutine.ensureActive()
        val offset = partial.length()
        try {
            val connection = uri.toURL().openConnection() as HttpURLConnection
            connection.connectTimeout = 15_000
            connection.readTimeout = 60_000
            connection.instanceFollowRedirects = false
            connection.setRequestProperty("Accept-Encoding", "identity")
            if (offset > 0) connection.setRequestProperty("Range", "bytes=$offset-")
            try {
                val code = connection.responseCode
                if (code in setOf(301, 302, 303, 307, 308)) {
                    check(attempt < 5) { "Too many runtime download redirects." }
                    val next = runtimeUri(uri.resolve(checkNotNull(connection.getHeaderField("Location"))).toString())
                    check(uri.scheme != "https" || next.scheme == "https") { "Runtime download redirected to HTTP." }
                    uri = next
                    continue
                }
                if (code == 408 || code == 429 || code >= 500) {
                    check(attempt < 5) { "Runtime server is temporarily unavailable (HTTP $code). Retry to resume." }
                    delay(500L shl attempt)
                    continue
                }
                check(code == 200 || code == 206) { "Runtime download failed (HTTP $code). Check the runtime URL and retry." }
                if (code == 206) check(offset > 0 && connection.getHeaderField("Content-Range") == "bytes $offset-${size - 1}/$size") {
                    "Runtime server returned an unexpected byte range. Use a mirror with standard byte-range support and retry."
                }
                var received = if (code == 206) offset else 0L
                FileOutputStream(partial, code == 206).use { out ->
                    connection.inputStream.use { input ->
                        val bytes = ByteArray(256 * 1024)
                        var reported = received - 1_048_576
                        while (true) {
                            coroutine.ensureActive()
                            val count = input.read(bytes)
                            if (count < 0) break
                            received += count
                            check(received <= size) { "Runtime download exceeds the expected size." }
                            out.write(bytes, 0, count)
                            if (received - reported >= 1_048_576) { progress(received); reported = received }
                        }
                    }
                }
            } finally {
                connection.disconnect()
            }
        } catch (e: IOException) {
            if (attempt == 5) throw IOException("Runtime download was interrupted. Retry to resume from ${partial.length()} bytes.", e)
            delay(500L shl attempt)
        }
    }
    check(partial.length() == size) { "Runtime download is incomplete. Retry to resume." }
    verifyArchive(partial, sha)
    progress(size)
}

internal suspend fun importArchive(input: InputStream, archive: File, size: Long, sha: String, progress: (Long) -> Unit) {
    val coroutine = currentCoroutineContext()
    input.use { source ->
        archive.parentFile?.mkdirs()
        archive.outputStream().use { out ->
            val buffer = ByteArray(256 * 1024)
            var received = 0L
            while (true) {
                coroutine.ensureActive()
                val n = source.read(buffer)
                if (n < 0) break
                received += n
                check(received <= size) { "Choose the matching linux.shs file. This one is too large." }
                out.write(buffer, 0, n)
                progress(received)
            }
            check(received == size) { "The selected file is incomplete. Choose the matching linux.shs file." }
        }
    }
    verifyArchive(archive, sha)
}

private suspend fun verifyArchive(partial: File, sha: String) {
    val coroutine = currentCoroutineContext()
    val hash = MessageDigest.getInstance("SHA-256")
    partial.inputStream().use { input ->
        val bytes = ByteArray(256 * 1024)
        while (true) {
            coroutine.ensureActive()
            val count = input.read(bytes)
            if (count < 0) break
            hash.update(bytes, 0, count)
        }
    }
    val digest = hash.digest()
    val actual = buildString(digest.size * 2) {
        val digits = "0123456789abcdef"
        digest.forEach { byte ->
            val value = byte.toInt() and 0xff
            append(digits[value ushr 4])
            append(digits[value and 0x0f])
        }
    }
    check(actual == sha) {
        partial.delete()
        "Runtime SHA-256 mismatch. Use the matching linux.shs file or URL and retry."
    }
}
