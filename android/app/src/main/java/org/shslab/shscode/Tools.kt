package org.shslab.shscode

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.*
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.ViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.nio.file.Files
import org.json.JSONArray

private val ansi = mapOf(
    "black" to 0x15191F, "red" to 0xFF8080, "green" to 0x80DDA2, "brown" to 0xE1BF69,
    "blue" to 0x7DAFFF, "magenta" to 0xD99BEC, "cyan" to 0x74CFD9, "white" to 0xE1E6EC,
    "brightblack" to 0x91A0B0, "brightred" to 0xFFAAAA, "brightgreen" to 0xABF2BD, "brightbrown" to 0xFFE677,
    "brightblue" to 0xA4CDFF, "brightmagenta" to 0xEDC2FF, "brightcyan" to 0xA1FAFF, "brightwhite" to 0xFFFFFF,
)

private fun terminalColor(name: String, fallback: Color): Color {
    val rgb = ansi[name] ?: name.takeIf { it.length == 6 }?.toIntOrNull(16) ?: return fallback
    return Color(rgb or 0xFF000000.toInt())
}

internal fun terminalText(text: String, styles: JSONArray?) = buildAnnotatedString {
    append(text)
    for (i in 0 until (styles?.length() ?: 0)) {
        val span = styles?.optJSONArray(i) ?: continue
        val start = span.optInt(0)
        val end = span.optInt(1)
        if (start < 0 || end <= start || end > text.length) continue
        val reverse = span.optBoolean(8)
        val fg = terminalColor(span.optString(2), if (reverse) Color.White else Color.Unspecified)
        val bg = terminalColor(span.optString(3), if (reverse) slate else Color.Unspecified)
        val decorations = listOfNotNull(TextDecoration.Underline.takeIf { span.optBoolean(6) },
            TextDecoration.LineThrough.takeIf { span.optBoolean(7) })
        addStyle(SpanStyle(color = if (reverse) bg else fg, background = if (reverse) fg else bg,
            fontWeight = FontWeight.Bold.takeIf { span.optBoolean(4) },
            fontStyle = FontStyle.Italic.takeIf { span.optBoolean(5) },
            textDecoration = if (decorations.isEmpty()) null else TextDecoration.combine(decorations)), start, end)
    }
}

@Composable
internal fun Shell(s: EngineState) {
    // A shell draft can contain credentials. Keep it out of the saved-state bundle.
    var showProgram by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(s.programRunning) { if (s.programRunning) showProgram = true }
    var launch by remember { mutableStateOf(false) }
    val program = showProgram && s.program.isNotBlank()
    val output = if (program) s.programOutput else s.terminal
    var command by remember(program) { mutableStateOf("") }
    val scroll = rememberScrollState()
    LaunchedEffect(output) { scroll.scrollTo(Int.MAX_VALUE) }
    fun write(text: String) = EngineService.send(if (program) "program" else "terminal", "text" to text)
    fun enter() { write(command + "\r"); command = "" }
    Column(Modifier.fillMaxSize().padding(vertical = 8.dp)) {
        if (!keyboardVisible()) Row(full.horizontalScroll(rememberScrollState()), verticalAlignment = Alignment.CenterVertically) {
            FilterChip(!program, { showProgram = false }, { Text("Bash") })
            if (s.program.isNotBlank()) {
                Spacer(Modifier.width(8.dp))
                FilterChip(program, { showProgram = true }, { Text(s.program) })
            }
            TextButton({ launch = true }, enabled = !s.programRunning) { Text("Launch program") }
        }
        if (launch) ProgramLauncher(s.programs, { launch = false }) { name, args ->
            EngineService.send("launch", "program" to name, "args" to args)
            showProgram = true
            launch = false
        }
        BoxWithConstraints(full.weight(1f).background(slate, RoundedCornerShape(12.dp)).padding(8.dp)) {
            val columns = with(LocalDensity.current) { (maxWidth.toPx() / 8.2.sp.toPx()).toInt() }
            LaunchedEffect(columns) { EngineService.send("resize", "columns" to columns) }
            SelectionContainer {
                Text(output, Modifier.verticalScroll(scroll).horizontalScroll(rememberScrollState()),
                    fontFamily = mono, fontSize = 13.sp, lineHeight = 18.sp, softWrap = false)
            }
        }
        if (program && !s.programRunning) return@Column
        Row(full.horizontalScroll(rememberScrollState())) {
            for ((label, code) in listOf("Ctrl+C" to "\u0003", "Ctrl+D" to "\u0004", "Tab" to "\t", "Esc" to "\u001b",
                "↑" to "\u001b[A", "↓" to "\u001b[B", "←" to "\u001b[D", "→" to "\u001b[C", "⌫" to "\u007f", "Clear" to "\u000c")) {
                TextButton({ write(command + code); command = "" }) { Text(label) }
            }
        }
        OutlinedTextField(command, { command = it }, full, singleLine = true,
            textStyle = TextStyle(fontFamily = mono, fontSize = 14.sp), placeholder = { Text("Command or input") },
            keyboardOptions = KeyboardOptions(autoCorrectEnabled = false, imeAction = ImeAction.Send),
            keyboardActions = KeyboardActions(onSend = { enter() }),
            trailingIcon = { IconButton({ enter() }) { Icon(Glyphs.enter, "Enter") } })
    }
}

@Composable
private fun ProgramLauncher(programs: List<String>, dismiss: () -> Unit, start: (String, String) -> Unit) {
    var program by remember { mutableStateOf("shscode") }
    var args by remember { mutableStateOf("") }
    val servers = listOf("shscode-server", "run_server.py", "run_mcp_server.py")
    AlertDialog(onDismissRequest = dismiss, title = { Text("Launch program") }, text = {
        Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = gap) {
            Choice(program, programs) {
                program = it
                args = when (it) {
                    in servers -> "--host 127.0.0.1"
                    "shscode-sessions" -> "list"
                    "shscode-cron", "shscode-webhook" -> "--list"
                    "shscode-ssh" -> "--port 2222"
                    "shscode-channels", "shscode", "SHSCode", "python -m app", "main.py" -> ""
                    else -> "--help"
                }
            }
            OutlinedTextField(args, { args = it }, full, singleLine = true, label = { Text("Arguments") })
            TextButton({ args = "--help" }) { Text("Show options on launch") }
            Text(when (program) {
                in servers -> "Keep this server on 127.0.0.1 for local use. Other addresses may expose tools to your network."
                "shscode-gateway" -> "Enter configured channels separated by spaces, e.g. telegram discord. Only allow trusted senders."
                "shscode-ssh" -> "Local management shell on 127.0.0.1. Add trusted public keys to ~/.shscode/ssh/authorized_keys."
                else -> "Quote arguments that contain spaces. Interactive input goes to a separate terminal."
            }, color = subtle)
            Text("CLI tools can run autonomously and modify files. Use Ctrl+C to interrupt.", color = MaterialTheme.colorScheme.error)
        }
    }, confirmButton = { Button({ start(program, args) }) { Text("Launch") } },
        dismissButton = { TextButton(dismiss) { Text("Cancel") } })
}

// Keep large buffers in memory through configuration changes; putting an entire
// file in savedInstanceState can exceed Android's Binder transaction limit.
internal class EditorState : ViewModel() {
    val prompt = mutableStateOf("")
    val attachment = mutableStateOf<org.json.JSONObject?>(null)
    val current = mutableStateOf<File?>(null)
    val baseline = mutableStateOf("")
    val document = mutableStateOf(TextFieldValue())
    val dirty get() = current.value != null && document.value.text != baseline.value
}

@Composable
internal fun FilesPane(copying: Boolean, editor: EditorState, notice: (String) -> Unit) {
    val root = LocalContext.current.work
    val scope = rememberCoroutineScope()
    var relative by rememberSaveable { mutableStateOf("") }
    val directory = if (relative.isBlank()) root else File(root, relative)
    var entries by remember { mutableStateOf(emptyList<File>()) }
    var refresh by remember { mutableIntStateOf(0) }
    var file by editor.current
    var original by editor.baseline
    var input by editor.document
    var create by remember { mutableStateOf("") }
    var name by remember { mutableStateOf("") }
    var discard by remember { mutableStateOf(false) }
    var saving by remember { mutableStateOf(false) }
    val dirty = editor.dirty
    fun back() {
        if (saving) return
        if (dirty) discard = true
        else if (file != null) file = null
        else if (relative.isNotEmpty()) relative = directory.parentFile!!.relativeTo(root).path
    }
    BackHandler(file != null || relative.isNotEmpty()) { back() }
    fun open(item: File) {
        scope.launch {
            try {
                val text = withContext(Dispatchers.IO) {
                    require(item.canonicalFile == item.absoluteFile && item.isFile) { "Use Shell for special files." }
                    readText(item.inputStream(), 1024 * 1024)
                }
                original = text; input = TextFieldValue(text); file = item
            } catch (e: Exception) { showError(e.message ?: "Could not open this file") }
        }
    }
    LaunchedEffect(relative, refresh, copying) {
        entries = withContext(Dispatchers.IO) {
            if (directory.canonicalFile != directory.absoluteFile) emptyList() else directory.listFiles().orEmpty()
                .filter { it.name != ".sessions" && !Files.isSymbolicLink(it.toPath()) }
                .sortedWith(compareBy({ !it.isDirectory }, { it.name.lowercase() }))
        }
    }
    Column(Modifier.fillMaxSize().padding(vertical = 8.dp), verticalArrangement = gap) {
        Row(full, verticalAlignment = Alignment.CenterVertically) {
            if (file != null || relative.isNotEmpty()) IconButton({ back() }) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, "Back to folder") }
            Text(file?.name ?: "/workspace/$relative", Modifier.weight(1f), maxLines = 2, overflow = TextOverflow.Ellipsis, fontFamily = mono)
            val current = file
            if (current == null) {
                IconButton({ create = "File" }) { Icon(Glyphs.newDocument, "New file") }
                IconButton({ create = "Folder" }) { Icon(Glyphs.newFolder, "New folder") }
                IconButton({ refresh++ }) { Icon(Icons.Outlined.Refresh, "Refresh files") }
            } else Button({
                val snapshot = input.text
                saving = true
                scope.launch {
                    try {
                        withContext(Dispatchers.IO) { saveText(root, current, original, snapshot) }
                        original = snapshot; notice("Saved ${current.name}")
                    } catch (e: Exception) { showError(e.message ?: "Save failed") }
                    finally { saving = false }
                }
            }, enabled = dirty && !saving) { Text("Save") }
        }
        if (file == null) {
            if (entries.isEmpty()) Section("Empty folder", "Create a file here or import a project in Settings.")
            LazyColumn {
                items(entries, key = { it.path }) { item ->
                    ListItem(headlineContent = { Text(item.name, maxLines = 2, overflow = TextOverflow.Ellipsis) },
                        leadingContent = { Icon(if (item.isDirectory) Glyphs.folder else Glyphs.document, null,
                            tint = if (item.isDirectory) mint else subtle) },
                        modifier = Modifier.clickable {
                            if (item.isDirectory) relative = item.relativeTo(root).path else open(item)
                        })
                }
            }
        } else {
            val style = TextStyle(color = MaterialTheme.colorScheme.onSurface, fontFamily = mono, fontSize = 14.sp, lineHeight = 21.sp)
            val numbers = remember(input.text) { (1..(1 + input.text.count { it == '\n' })).joinToString("\n") }
            Row(full.weight(1f).background(slate, RoundedCornerShape(12.dp)).padding(8.dp).verticalScroll(rememberScrollState())) {
                Text(numbers, style = style, color = subtle)
                Spacer(Modifier.width(12.dp))
                BasicTextField(input, { input = it }, Modifier.weight(1f).horizontalScroll(rememberScrollState()),
                    cursorBrush = SolidColor(mint), textStyle = style,
                    keyboardOptions = KeyboardOptions(autoCorrectEnabled = false, keyboardType = KeyboardType.Ascii))
            }
            Row(full.horizontalScroll(rememberScrollState()), verticalAlignment = Alignment.CenterVertically) {
                if (dirty) Text("Unsaved", color = mint)
                for (snippet in listOf("    ", "{", "}", "[", "]", "(", ")", "=", ":", ";", "\"", "'")) {
                    TextButton({
                        val at = input.selection.min
                        input = TextFieldValue(input.text.replaceRange(at, input.selection.max, snippet),
                            androidx.compose.ui.text.TextRange(at + snippet.length))
                    }) { Text(if (snippet.isBlank()) "Tab" else snippet, fontFamily = mono) }
                }
            }
        }
    }
    if (create.isNotEmpty()) AlertDialog(onDismissRequest = { create = "" }, title = { Text("New ${create.lowercase()}") },
        text = { OutlinedTextField(name, { name = it }, label = { Text("Name") }, singleLine = true) },
        confirmButton = { Button({
            try {
                check(directory.canonicalFile == directory.absoluteFile)
                val dest = child(directory, name)
                if (create == "File") { check(dest.createNewFile()) { "File already exists" }; open(dest) }
                else check(dest.mkdir()) { "Folder already exists or could not be created" }
                create = ""; name = ""; refresh++
            } catch (e: Exception) { showError(e.message ?: "Creation failed") }
        }) { Text("Create") } })
    if (discard) AlertDialog(onDismissRequest = { discard = false }, title = { Text("Discard unsaved changes?") },
        confirmButton = { TextButton({ file = null; discard = false }) { Text("Discard") } },
        dismissButton = { TextButton({ discard = false }) { Text("Keep editing") } })
}
