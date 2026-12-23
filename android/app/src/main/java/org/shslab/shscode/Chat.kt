package org.shslab.shscode

import android.content.Intent
import android.speech.RecognizerIntent
import android.speech.tts.TextToSpeech
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts.*
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.*
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

internal fun showError(message: String) = EngineService.state.update { it.copy(error = message) }

@Composable
internal fun Respond(request: JSONObject) {
    var answer by remember { mutableStateOf("") }
    val approval = request.getString("kind") == "approval"
    fun respond(value: String?) = EngineService.send("answer", "id" to request.getString("id"), "answer" to value)
    AlertDialog(onDismissRequest = { respond(null) }, title = { Text(if (approval) "Allow this action?" else "Question from SHS Code") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = gap) {
                SelectionContainer { Text(request.getString("text"), fontFamily = if (approval) mono else null) }
                if (!approval) OutlinedTextField(answer, { answer = it }, full, label = { Text("Your answer") })
            }
        }, confirmButton = {
            Button({ respond(if (approval) "allow" else answer) }, enabled = approval || answer.isNotBlank()) {
                Text(if (approval) "Allow once" else "Reply")
            }
        }, dismissButton = { TextButton({ respond(null) }) { Text(if (approval) "Deny" else "Cancel") } })
}

@Composable
internal fun Chat(s: EngineState, editor: EditorState, commands: () -> Unit) {
    val context = LocalContext.current
    val focus = LocalFocusManager.current
    val scope = rememberCoroutineScope()
    var prompt by editor.prompt
    var attachment by editor.attachment
    var mode by rememberSaveable { mutableStateOf("Ask first") }
    var agent by rememberSaveable { mutableStateOf("SHS Code") }
    var workers by rememberSaveable { mutableStateOf("4") }
    val scroll = rememberLazyListState()
    val picker = rememberLauncherForActivityResult(OpenDocument()) { uri ->
        if (uri != null) scope.launch {
            try { attachment = withContext(Dispatchers.IO) { context.attachment(uri) } }
            catch (e: Exception) { showError(e.message ?: "Unable to open this attachment") }
        }
    }
    val voice = rememberLauncherForActivityResult(StartActivityForResult()) { result ->
        result.data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)?.firstOrNull()?.let { prompt += it }
    }
    var ttsReady by remember { mutableStateOf(false) }
    val tts = remember { TextToSpeech(context.applicationContext) { ttsReady = it == TextToSpeech.SUCCESS } }
    DisposableEffect(Unit) { onDispose { tts.shutdown() } }
    val grouped = mode in listOf("Team103", "Multi-agent")
    val single = !grouped && mode != "Detached"
    val compact = keyboardVisible()
    val count = s.lines.size + if (s.delta.isEmpty()) 0 else 1
    LaunchedEffect(count, s.session) { if (count > 0) scroll.scrollToItem(count - 1) }
    Column(Modifier.fillMaxSize().padding(vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        if (!compact) Row(full.horizontalScroll(rememberScrollState()), verticalAlignment = Alignment.CenterVertically) {
            Choice(mode, listOf("Ask first", "Autonomous", "Multi-agent", "Team103", "Detached")) {
                if (!s.busy) mode = it
            }
            TextButton(commands) { Text("Commands") }
            if (single) Choice(agent, listOf("SHS Code", "Browser", "Data analysis", "Integrations")) {
                if (!s.busy) agent = it
            }
            if (mode == "Team103") Choice("$workers workers", listOf("2", "4", "8", "16", "32", "64", "100")) { workers = it }
            if (s.session.isNotEmpty() && !grouped) Text("  #${s.session.take(8)}", style = MaterialTheme.typography.labelMedium, color = subtle)
        }
        if (mode != "Ask first") Text(if (compact) "$mode • automatic tool execution" else "Autonomous tools can change files and run commands without confirmation.",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
        if (single && !compact && agent == "Integrations") Text("Adds email, platform and planning tools. Keep credentials out of prompts.",
            style = MaterialTheme.typography.bodySmall, color = subtle)
        LazyColumn(Modifier.weight(1f).fillMaxWidth(), state = scroll, verticalArrangement = gap,
            contentPadding = PaddingValues(vertical = 8.dp)) {
            if (count == 0) item {
                Column(verticalArrangement = gap) {
                    Spacer(Modifier.height(8.dp))
                    Text("What are we building?", style = MaterialTheme.typography.headlineSmall)
                    Text("Ask about the project or give SHS Code a task. Approve commands here as they come up.", color = subtle)
                    listOf("Explain this project", "Review my changes", "Find and run the tests").forEach { idea ->
                        Surface({ prompt = idea }, full, shape = RoundedCornerShape(14.dp), color = slate) {
                            Row(full.padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
                                Text(idea, Modifier.weight(1f)); Icon(Glyphs.insert, null, tint = mint)
                            }
                        }
                    }
                }
            }
            items(s.lines) { line ->
                val tool = line.role.startsWith("Tool") || line.role == "Output"
                val mine = line.role == "You"
                Surface(full.padding(start = if (mine) 26.dp else 0.dp), shape = RoundedCornerShape(16.dp),
                    color = when { mine -> MaterialTheme.colorScheme.secondaryContainer; tool -> slate; else -> ink }) {
                    Column(Modifier.padding(if (mine || tool) 12.dp else 4.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(line.role, Modifier.weight(1f), color = if (tool) subtle else mint,
                                style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.Bold)
                            if (!mine && !tool && ttsReady) IconButton({
                                if (tts.isSpeaking) tts.stop() else line.text.chunked(3000).forEachIndexed { i, text ->
                                    tts.speak(text, TextToSpeech.QUEUE_ADD, null, "message-$i")
                                }
                            }) { Icon(Glyphs.audio, "Read aloud or stop", tint = subtle) }
                        }
                        SelectionContainer { Text(line.text, fontFamily = if (tool) mono else null,
                            style = if (tool) MaterialTheme.typography.bodySmall else MaterialTheme.typography.bodyLarge) }
                    }
                }
            }
            if (s.delta.isNotEmpty()) item { SelectionContainer { Text(s.delta) } }
        }
        if (s.busy) {
            LinearProgressIndicator(full)
            Text(if (s.step > 0) "Step ${s.step}" else "Working…", color = mint, style = MaterialTheme.typography.labelSmall)
        }
        attachment?.let { InputChip(selected = true, onClick = { attachment = null }, label = { Text(it.getString("name")) },
            trailingIcon = { Icon(Icons.Outlined.Close, "Remove attachment") }) }
        val slash = prompt.trimStart().takeWhile { !it.isWhitespace() }.lowercase() in s.commands
        OutlinedTextField(prompt, { prompt = it }, full, placeholder = { Text("Message SHS Code or type /help") },
            shape = RoundedCornerShape(18.dp), maxLines = if (compact) 3 else 6, trailingIcon = {
                IconButton(onClick = {
                    if (slash) {
                        EngineService.send("cli", "command" to prompt.trim(), "session" to s.session)
                        prompt = ""
                        focus.clearFocus()
                        commands()
                        return@IconButton
                    }
                    val op = when (mode) { "Team103" -> "team"; "Multi-agent" -> "multi"; else -> "run" }
                    val label = prompt + (attachment?.let { "\n+ ${it.getString("name")}" } ?: "")
                    EngineService.state.update { it.copy(busy = true, lines = it.lines + Line("You", label)) }
                    EngineService.send(op, "prompt" to prompt, "session" to s.session, "workers" to workers.toInt(),
                        "agent" to if (single) agent else "SHS Code",
                        "mode" to if (mode == "Ask first") "plan" else "build", "detach" to (mode == "Detached"),
                        "files" to JSONArray().apply { attachment?.let { put(it) } })
                    prompt = ""; attachment = null; focus.clearFocus()
                }, enabled = !s.busy && prompt.isNotBlank() && (!(grouped || slash) || attachment == null)) {
                    Icon(Icons.AutoMirrored.Outlined.Send, "Send", tint = if (!s.busy && prompt.isNotBlank()) mint else subtle)
                }
            })
        if (!compact) Row(full.horizontalScroll(rememberScrollState()), verticalAlignment = Alignment.CenterVertically) {
            IconButton({ picker.launch(arrayOf("*/*")) }, enabled = !grouped) { Icon(Glyphs.clip, "Attach text") }
            IconButton({
                runCatching { voice.launch(Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                    .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)) }
                    .onFailure { showError("Install a speech recognition service to dictate.") }
            }) { Icon(Glyphs.microphone, "Dictate with system speech service") }
            if (!s.busy) WakeControl { text -> prompt = (prompt + " " + text).trimStart() }
            if (!grouped) Text("Text files • up to 64 KiB", color = subtle, style = MaterialTheme.typography.labelSmall)
        }
    }
}

@Composable
internal fun History(s: EngineState, page: String, select: (String) -> Unit, open: () -> Unit, shell: () -> Unit) {
    var search by rememberSaveable { mutableStateOf("") }
    val pages = listOf("sessions", "commands", "runs", "tasks", "git", "diff", "qa", "memory", "tools", "channels", "servers", "logs", "config", "help")
    val localPage = page in listOf("help", "commands", "servers")
    fun refresh() {
        if (localPage) return
        if (page == "qa") EngineService.state.update { it.copy(busy = true) }
        EngineService.send(page)
    }
    LaunchedEffect(page) { if (page !in listOf("qa", "commands")) refresh() }
    Column(Modifier.fillMaxSize().padding(vertical = 12.dp), verticalArrangement = gap) {
        if (!keyboardVisible()) Row(full, horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
            Choice(page.replaceFirstChar { it.uppercase() }, pages.map { it.replaceFirstChar { c -> c.uppercase() } }) { select(it.lowercase()) }
            if (!localPage) TextButton({ refresh() }, enabled = !s.busy) { Text(if (page == "qa") "Run verification" else "Refresh") }
        }
        when (page) {
            "sessions" -> {
                OutlinedTextField(search, { search = it }, full, label = { Text("Find a conversation") }, singleLine = true)
                val results = s.sessions.filter { it.optString("goal").contains(search, true) || it.getString("id").contains(search, true) }
                if (results.isEmpty()) Text("No matching sessions yet.", color = subtle)
                LazyColumn(verticalArrangement = gap) {
                    items(results) { item ->
                        Surface({ EngineService.send("history", "session" to item.getString("id")); open() },
                            full, enabled = !s.busy, shape = RoundedCornerShape(14.dp), color = slate) {
                            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                Text(item.optString("goal"), maxLines = 2, overflow = TextOverflow.Ellipsis)
                                Text("${item.optString("state")} • ${item.optInt("step_count")} steps • ${item.getString("id").take(8)}", color = mint,
                                    style = MaterialTheme.typography.labelMedium)
                            }
                        }
                    }
                }
            }
            "help" -> SelectionContainer { Text("""Use Ask first to review changes. Build, team and detached modes execute autonomously. Stop cancels the current foreground turn. Stopping Linux ends all jobs.

Choose Commands from this menu for the full command list. Try /help, /doctor, /mcp or /skills. Chat and Commands share your session. New programs inherit the selected model. Close existing shells with Ctrl+D to pick up changes.

Shell → Launch program lists the CLI, session tools, scheduler, channels, webhooks, gateway, MCP, server and multi-agent launchers. Use “Show options on launch” for arguments. See /opt/shs/docs.

Only allow trusted senders. Incoming messages can run tools. After configuring a polling adapter, start it with shscode-gateway followed by its name. Use Ctrl+C to stop. Webhook adapters require the server.

Choose Servers from this menu to start the web GUI, WebChat, Canvas or MCP server and view your temporary server key.

The workspace is /workspace. Export a snapshot in Settings before uninstalling. Read /opt/shs/NOTICES.md for licensing.""", Modifier.verticalScroll(rememberScrollState())) }
            "commands" -> CommandConsole(s, open)
            "servers" -> LocalServers(s, shell)
            else -> key(page) { Panel(s, page, open, shell) }
        }
    }
}

@Composable
private fun LocalServers(s: EngineState, shell: () -> Unit) {
    var reveal by remember { mutableStateOf(false) }
    fun start(program: String) {
        EngineService.send("launch", "program" to program, "args" to "--host 127.0.0.1")
        shell()
    }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()), verticalArrangement = gap) {
        Section("Local servers", "These optional servers let clients run tools on your device. Use trusted clients only. Check Shell for the startup message and stop with Ctrl+C.")
        if (s.programRunning) TextButton(shell) { Text("View running program: ${s.program}") }
        Button({ start("shscode-server") }, enabled = !s.programRunning) { Text("Start web server") }
        SelectionContainer { Text("http://127.0.0.1:8765/gui\nhttp://127.0.0.1:8765/chat\nhttp://127.0.0.1:8765/canvas", fontFamily = mono) }
        Text("Enter the server key in WebChat. For the GUI and Canvas, append ?api_key= followed by the key in a private browser tab. The URL grants access until you restart Linux.", color = subtle)
        OutlinedButton({ start("run_mcp_server.py") }, enabled = !s.programRunning) { Text("Start MCP server") }
        SelectionContainer { Text("http://127.0.0.1:8000", fontFamily = mono) }
        Text("Use the X-API-Key header for HTTP requests. Manage MCP clients in Commands with /mcp.", color = subtle)
        TextButton({ reveal = !reveal }) { Text(if (reveal) "Hide server key" else "Show temporary server key") }
        if (reveal) SelectionContainer { Text(EngineService.serverKey, fontFamily = mono) }
    }
}

@Composable
private fun CommandConsole(s: EngineState, open: () -> Unit) {
    // Arguments can include provider keys. Keep them out of saved state and history.
    var command by remember { mutableStateOf("") }
    val focus = LocalFocusManager.current
    val exitAtStart = remember { s.consoleExit }
    val available = s.commands.ifEmpty { listOf("/help") }
    LaunchedEffect(Unit) { EngineService.send("cli", "command" to "") }
    LaunchedEffect(s.consoleExit) { if (s.consoleExit != exitAtStart) open() }
    Column(Modifier.fillMaxSize(), verticalArrangement = gap) {
        if (!keyboardVisible()) {
            Text(if (s.session.isBlank()) "Commands • new chat" else "Commands • ${s.session}",
                style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
            Text("Commands use the active chat. /continue asks before running tools. /bg and /team103 run autonomously.",
                color = subtle, style = MaterialTheme.typography.bodySmall)
            Row(full.horizontalScroll(rememberScrollState()), verticalAlignment = Alignment.CenterVertically) {
                Choice("Insert command", available) { command = "$it " }
                TextButton(open) { Text("Go to chat") }
            }
        }
        OutlinedTextField(command, { command = it }, full,
                label = { Text("CLI command") }, placeholder = { Text("/help") }, singleLine = true,
                trailingIcon = {
                    IconButton(onClick = {
                        val value = command.trim()
                        if (value.isNotEmpty()) {
                            EngineService.send("cli", "command" to value, "session" to s.session)
                            command = ""
                            focus.clearFocus()
                        }
                    }, enabled = command.isNotBlank() && (!s.busy || command.trim().lowercase().removePrefix("/") in listOf("stop", "pause", "status"))) {
                        Icon(Icons.AutoMirrored.Outlined.Send, "Run CLI command", tint = mint)
                    }
                })
        HorizontalDivider(color = slate)
        if (s.console.isEmpty()) {
            Text("Try /help to see the SHS Code command reference.", color = subtle)
        } else LazyColumn(Modifier.weight(1f).fillMaxWidth(), verticalArrangement = gap) {
            items(s.console.asReversed()) { entry ->
                Surface(full, shape = RoundedCornerShape(12.dp), color = slate) {
                    SelectionContainer { Text("${entry.role}\n${entry.text}", Modifier.padding(12.dp), fontFamily = mono,
                        style = MaterialTheme.typography.bodySmall) }
                }
            }
        }
    }
}

@Composable
private fun Panel(s: EngineState, page: String, open: () -> Unit, shell: () -> Unit) {
    if (s.panel != page) {
        Text(if (page == "qa") "Run the project's checks and review the report here." else "Loading…", color = subtle)
        return
    }
    val data = remember(s.report) { JSONObject(s.report) }
    val list = data.optJSONArray(page)
    val entries = remember(data) {
        if (page == "channels" && data.has("channels")) {
            val adapters = data.getJSONObject("channels")
            adapters.keys().asSequence().sorted().map { name ->
                Triple(name, adapters.getJSONObject(name), if (adapters.getJSONObject(name).optBoolean("configured")) "Configured" else "See Settings → Connections")
            }.toList()
        } else if (list != null) list.rows().map { row ->
            val title = when (page) {
                "tasks" -> row.optString("goal")
                "runs" -> row.optString("prompt")
                else -> row.optString("name")
            }
            Triple(title, row, when (page) {
                "tasks" -> "${row.optString("status")} • ${row.optInt("step_count")} steps • ${row.optInt("tool_calls")} tools"
                "runs" -> "${row.optString("status")} • ${row.optString("run_id")}"
                else -> row.optString("description")
            })
        } else data.keys().asSequence().map { field ->
            val value = data.opt(field)
            val text = when (value) {
                null -> "—"
                is JSONObject -> if (value.has("content")) value.optString("content") else value.toString(2)
                is JSONArray -> (0 until value.length()).joinToString("\n") { value.optString(it) }
                else -> value.toString()
            }
            Triple(field.replace('_', ' ').replaceFirstChar { it.uppercase() }, JSONObject(), text)
        }.toList()
    }
    var channel by remember { mutableStateOf("") }
    if (channel.isNotBlank()) {
        val server = channel in setOf("webchat", "teams", "whatsapp", "google_chat")
        AlertDialog(onDismissRequest = { channel = "" }, title = { Text("Start $channel?") },
            text = { Text((if (server) "This starts the local web server on 127.0.0.1:8765 for WebChat and HTTP webhooks. External services need a trusted relay. " else "This starts the $channel gateway. ") +
                "Incoming messages can run tools without approval. Only allow trusted senders. Stop with Ctrl+C in Shell.") },
            confirmButton = { Button({
                EngineService.send("launch", "program" to if (server) "shscode-server" else "shscode-gateway",
                    "args" to if (server) "--host 127.0.0.1" else channel)
                channel = ""
                shell()
            }) { Text("Start") } }, dismissButton = { TextButton({ channel = "" }) { Text("Cancel") } })
    }
    LazyColumn(verticalArrangement = gap) {
        if (entries.isEmpty()) item { Text(data.optString("error", "No $page yet."), color = subtle) }
        items(entries) { (title, row, description) ->
            var expanded by remember(row) { mutableStateOf(false) }
            Surface(full, shape = RoundedCornerShape(14.dp), color = slate) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(title, color = mint, maxLines = 3, overflow = TextOverflow.Ellipsis, fontWeight = FontWeight.SemiBold)
                    SelectionContainer { Text(description.ifEmpty { "—" }, style = MaterialTheme.typography.bodyMedium,
                        fontFamily = if (list == null) mono else null) }
                    if (page == "channels" && (row.optBoolean("configured") || title == "webchat")) {
                        TextButton({ channel = title }, enabled = !s.programRunning) {
                            Text(if (s.programRunning) "Stop the current program in Shell first" else "Start in Shell")
                        }
                    }
                    if (list != null) Row(full.horizontalScroll(rememberScrollState())) {
                        TextButton({ expanded = !expanded }) { Text(if (expanded) "Less" else "Details") }
                        if (page == "runs" && row.optString("run_id").isNotBlank()) {
                            TextButton({
                                EngineService.send("launch", "program" to "shscode", "args" to "--attach ${row.getString("run_id")}")
                                shell()
                            }, enabled = !s.programRunning) { Text("Attach") }
                        }
                        if (page == "runs" && row.optString("session_id").isNotBlank()) {
                            TextButton({ EngineService.send("history", "session" to row.getString("session_id")); open() },
                                enabled = !s.busy && !row.optBoolean("alive")) { Text("Resume chat") }
                        }
                    }
                    if (expanded) SelectionContainer { Text(row.toString(2), fontFamily = mono, style = MaterialTheme.typography.bodySmall) }
                }
            }
        }
    }
}
