package org.shslab.shscode

import kotlinx.coroutines.runBlocking
import com.sun.net.httpserver.HttpServer
import org.junit.Assert.*
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.File
import java.net.InetSocketAddress
import java.nio.file.Files
import java.security.MessageDigest
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import org.json.JSONObject

class RuntimeTest {
    private fun temp(test: (File) -> Unit) {
        // The full guest exceeds the capacity of small /tmp tmpfs mounts.
        val root = Files.createTempDirectory(File("build").toPath(), "shs-test-").toFile()
        try { test(root) } finally { removeTree(root) }
    }
    @Test fun actualArchives() = temp { base ->
        val dir = File("../generated/assets")
        val manifest = JSONObject(File(dir, "runtime.json").readText())
        val archive = File("../generated/payload/linux.shs")
        val root = File(base, "linux")
        val home = File(base, "home").apply { mkdir(); resolve("keep").writeText("home") }
        val workspace = File(base, "workspace").apply { mkdir(); resolve("keep").writeText("work") }
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            createContext("/linux.shs") { exchange ->
                exchange.sendResponseHeaders(200, archive.length())
                exchange.responseBody.use { out -> archive.inputStream().use { it.copyTo(out, 262144) } }
            }
            start()
        }
        val link: (String, File) -> Unit = { target, file -> Files.createSymbolicLink(file.toPath(), File(target).toPath()) }
        var progress = 0f
        try {
            runBlocking {
                // First setup leaves the URL field blank and uses the APK's manifest.
                manifest.getJSONObject("linux.shs").put("url", "http://127.0.0.1:${server.address.port}/linux.shs")
                installPayload(base, manifest, "", null,
                    { File(dir, "core.shs").inputStream() }, link) { _, fraction ->
                    assertTrue(fraction >= progress)
                    progress = fraction
                }
            }
        } finally { server.stop(0) }
        assertEquals(1f, progress, 0.001f)
        assertTrue(base.resolve("downloads").listFiles()!!.isEmpty())
        // Simulate interruption after moving the old guest and after moving the core.
        assertTrue(root.renameTo(base.resolve("previous")))
        runBlocking {
            installPayload(base, manifest, "", null, { error("Unexpected core update") }, link) { _, _ -> error("Offline restart") }
            assertTrue(root.resolve("opt/shs").renameTo(root.resolve("opt/shs.previous")))
            installPayload(base, manifest, "", null, { error("Unexpected core update") }, link) { _, _ -> error("Offline restart") }
            root.resolve(".core-version").writeText("old")
            root.resolve("opt/local-package").writeText("keep")
            installPayload(base, manifest, "", null, { File(dir, "core.shs").inputStream() }, link) { _, _ -> }
        }
        assertEquals("home", home.resolve("keep").readText())
        assertEquals("work", workspace.resolve("keep").readText())
        assertEquals("keep", root.resolve("opt/local-package").readText())
        for (name in listOf("bin/bash", "usr/bin/git", "lib/ld-linux-aarch64.so.1", "usr/local/bin/node", "usr/local/bin/python3")) {
            val program = File(root, name)
            assertTrue(name, program.canExecute())
            assertEquals(name, 183, program.inputStream().use { it.readNBytes(20)[18].toInt() and 255 })
        }
        assertEquals(29, File(root, "opt/shs/app/skills/builtin").listFiles()!!.size)
        assertTrue(File(root, "opt/shs/bridge.py").isFile)
        assertTrue(File(root, "opt/shs/bin/shscode").canExecute())
        assertTrue(File(root, "opt/shs/app/server/static/gui.html").isFile)
    }

    @Test fun localFileAndLinuxOnlyUpgrade() = temp { base ->
        fun zip(path: String, text: String): ByteArray {
            val bytes = ByteArrayOutputStream()
            ZipOutputStream(bytes).use { out ->
                for (entry in listOf("D/opt", "D/opt/shs", "F/$path")) out.putNextEntry(ZipEntry(entry))
                out.write(text.toByteArray())
            }
            return bytes.toByteArray()
        }
        fun metadata(data: ByteArray) = json("entries" to 3, "size" to data.size, "bytes" to 100,
            "sha256" to MessageDigest.getInstance("SHA-256").digest(data).joinToString("") { "%02x".format(it) })
        val core = zip("opt/shs/bridge.py", "same")
        fun install(guest: ByteArray, actual: ByteArray = guest) = runBlocking {
            val manifest = json("linux.shs" to metadata(guest), "core.shs" to metadata(core))
            installPayload(base, manifest, "", { actual.inputStream() }, { core.inputStream() }, { _, _ -> error("link") }) { _, _ -> }
        }
        val initial = zip("version", "old")
        val update = zip("version", "new")
        install(initial)
        assertThrows(IllegalStateException::class.java) { install(update, ByteArray(update.size)) }
        assertEquals("old", base.resolve("linux/version").readText())
        install(update)
        assertEquals("new", base.resolve("linux/version").readText())
        assertEquals("same", base.resolve("linux/opt/shs/bridge.py").readText())
    }

    @Test fun consoleAndProgramStateStaySeparate() {
        val initial = EngineState(busy = true).event(JSONObject("""{"event":"terminal","text":"😄shell","styles":[[2,7,"red","default",true,false,false,false,false]]}"""))
        val menu = json("commands" to org.json.JSONArray(listOf("/help")), "output" to "help", "verb" to "/help")
        val frame = json("event" to "panel", "name" to "cli", "data" to menu)
        val state = initial.event(frame).event(frame).event(json("event" to "program_started", "name" to "shscode"))
            .event(json("event" to "program", "text" to "version")).event(json("event" to "program_closed"))
        assertTrue(state.busy && !state.programRunning && state.programOutput.contains("version"))
        assertEquals("😄shell", state.terminal.text)
        val span = state.terminal.spanStyles.single()
        assertEquals(2, span.start)
        assertEquals(7, span.end)
        assertEquals(androidx.compose.ui.text.font.FontWeight.Bold, span.item.fontWeight)
        assertEquals(androidx.compose.ui.graphics.Color(0xFFFF8080), span.item.color)
        assertEquals(2, state.console.size)
        menu.put("action", "clear")
        assertTrue(state.event(frame).console.isEmpty())
    }

    @Test fun traversalAndDamageRejected() = temp { root ->
        for (entry in listOf("F/../oops", "F/file")) {
            val bytes = ByteArrayOutputStream()
            ZipOutputStream(bytes).use { it.putNextEntry(ZipEntry(entry)); it.write(7) }
            val result = runCatching { runBlocking { extract(bytes.toByteArray().inputStream(), root, "bad", 1, { _, _ -> }, {}) } }
            assertTrue(result.isFailure)
        }
    }

    @Test fun offlineModelImport() = temp { base ->
        val workspace = base.resolve("workspace").apply { mkdir() }
        val data = "GGUF".toByteArray() + ByteArray(650000)
        fun copy(bytes: ByteArray) = runBlocking { importModel(base, workspace, bytes.inputStream()) {} }
        assertThrows(IllegalArgumentException::class.java) { copy(ByteArray(100)) }
        assertThrows(IllegalArgumentException::class.java) { copy(data.copyOf(8)) }
        assertEquals("/workspace/model.gguf", copy(data))
        assertNotEquals("/workspace/model.gguf", copy(data + 1.toByte()))
        assertArrayEquals(data, workspace.resolve("model.gguf").readBytes())
        assertEquals(2, workspace.listFiles()!!.size)
        assertEquals(1, base.listFiles()!!.size)
    }
    @Test fun safeEdits() = temp { root ->
        val file = child(root, "source.py").apply { writeText("one") }
        saveText(root, file, "one", "two")
        assertEquals("two", file.readText())
        assertThrows(IllegalStateException::class.java) { saveText(root, file, "one", "stale") }
        assertThrows(IllegalArgumentException::class.java) { child(root, "../elsewhere") }
        Files.createSymbolicLink(File(root, "link").toPath(), file.toPath())
        assertThrows(IllegalArgumentException::class.java) { child(root, "link") }
    }

    @Test fun streamingAndConcurrentApprovals() {
        var state = EngineState(busy = true)
        fun event(name: String, text: String = "", id: String = "") {
            state = state.event(json("event" to name, "text" to text, "id" to id))
        }
        event("llm_delta", "hel"); event("llm_delta", "lo")
        event("prompt", id = "first"); event("prompt", id = "second"); event("dismiss", id = "first")
        assertEquals("second", state.prompts.single().getString("id"))
        assertEquals("hello", state.delta)
        event("result", "hello"); event("idle")
        assertEquals("hello", state.lines.single().text)
        assertTrue(state.prompts.isEmpty() && !state.busy && state.delta.isEmpty())
    }

    @Test fun credentialDestination() {
        assertNotNull(endpointError("http://example.org/v1", true))
        assertNotNull(endpointError("https://name:secret@example.org/", true))
        assertNull(endpointError("http://127.0.0.1:8080/v1", true))
        assertNull(endpointError("https://example.org/v1", true))
        assertNotNull(validateConnections(mapOf("EMAIL_IMAP_PORT" to "bad")))
        assertNotNull(validateConnections(mapOf("IRC_PORT" to "65536")))
        val mcp = mapOf("SHSCODE_MCP_API_KEY" to "test-only")
        assertNotNull(validateConnections(mcp))
        assertNotNull(validateConnections(mcp + ("SHSCODE_MCP_URL" to "http://example.org")))
        assertNull(validateConnections(mcp + ("SHSCODE_MCP_URL" to "https://example.org")))
        assertNull(validateConnections(mapOf("IRC_PORT" to "6667", "EMAIL_POLL_INTERVAL" to "15")))
    }

    @Test fun liveModelSelection() {
        val selection = json("provider" to "universal", "model" to "custom")
        val ready = json("event" to "ready", "programs" to org.json.JSONArray(listOf("shscode")),
            "commands" to org.json.JSONArray(listOf("/model")), "selection" to selection)
        val state = EngineState().event(ready)
        assertEquals("/model", state.commands.single())
        assertEquals("custom", state.selectedModel)
        val thinking = state.event(json("event" to "selection", "selection" to selection.put("thinking", "high")))
        assertEquals("high", thinking.thinkingLevel)
        selection.remove("thinking")
        val next = thinking.event(json("event" to "selection", "selection" to selection.put("model", "other")))
        assertEquals("default", next.thinkingLevel)
        assertEquals("other", next.selectedModel)
        assertEquals("universal", next.selectedProvider)
    }

    @Test fun runtimeDownloadResumesAndChecksHash() = temp { root ->
        val content = ByteArray(3 * 1024 * 1024 + 73) { ((it * 31) xor (it ushr 8)).toByte() }
        val sha = MessageDigest.getInstance("SHA-256").digest(content).joinToString("") {
            "%02x".format(it.toInt() and 0xff)
        }
        var rangeHeader = ""
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            createContext("/linux.shs") { exchange ->
                val header = exchange.requestHeaders.getFirst("Range").orEmpty()
                val offset = header.removePrefix("bytes=").removeSuffix("-").toIntOrNull() ?: 0
                rangeHeader = header
                exchange.responseHeaders.add("Content-Range", "bytes $offset-${content.size - 1}/${content.size}")
                exchange.sendResponseHeaders(if (offset == 0) 200 else 206, content.size - offset.toLong())
                exchange.responseBody.use { it.write(content, offset, content.size - offset) }
            }
            start()
        }
        try {
            val partial = File(root, "downloads/linux.shs").apply {
                parentFile!!.mkdirs()
                writeBytes(content.copyOfRange(0, 8192))
            }
            var lastProgress = 0L
            runBlocking {
                downloadArchive("http://127.0.0.1:${server.address.port}/linux.shs", partial,
                    content.size.toLong(), sha) { lastProgress = it }
            }
            assertEquals("bytes=8192-", rangeHeader)
            assertArrayEquals(content, partial.readBytes())
            assertEquals(content.size.toLong(), lastProgress)
            assertTrue(runCatching {
                runBlocking {
                    downloadArchive("http://127.0.0.1:${server.address.port}/linux.shs", partial,
                        content.size.toLong(), "0".repeat(64)) {}
                }
            }.isFailure)
            assertFalse(partial.exists())
        } finally {
            server.stop(0)
        }
    }

    @Test fun runtimeUrlRequiresSecureRemoteTransport() {
        assertEquals("https", runtimeUri("https://downloads.example.org/linux.shs").scheme)
        assertTrue(runCatching { runtimeUri("http://downloads.example.org/linux.shs") }.isFailure)
        assertTrue(runCatching { runtimeUri("https://user:password@downloads.example.org/linux.shs") }.isFailure)
        assertEquals("http", runtimeUri("http://127.0.0.1:8000/linux.shs").scheme)
    }

    @Test fun wakePhrase() {
        assertNull(afterWake("just type this"))
        assertNull(afterWake("hey shs codebase"))
        assertEquals("", afterWake("Hey S H S Code!"))
        assertEquals("explain it", afterWake("hey SHS code, explain it"))
    }

    @Test fun restoreToolOutputWithEmptyError() {
        val state = EngineState(busy = true).event(JSONObject("""{"event":"history","session_id":"one",
            "messages":[{"role":"user","ts":1,"content":"test"}],"calls":[{"tool_name":"bash",
            "args":"pwd","output":"/workspace","error":"","success":1,"ts":2}]}"""))
        assertFalse(state.busy)
        assertEquals("pwd\n/workspace", state.lines.last().text)
    }
}
