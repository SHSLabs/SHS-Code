package org.shslab.shscode

import android.content.Intent
import android.app.NotificationManager
import android.provider.Settings
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.viewModels
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts.*
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.*
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.net.URI

internal val mint = Color(0xFF83E1C4)
internal val ink = Color(0xFF0C1117)
internal val slate = Color(0xFF16202A)
internal val subtle = Color(0xFFAABAC8)
internal val mono = FontFamily.Monospace
internal val gap = Arrangement.spacedBy(12.dp)
internal val full = Modifier.fillMaxWidth()

@Composable
internal fun keyboardVisible() = WindowInsets.ime.getBottom(LocalDensity.current) > 0

class MainActivity : ComponentActivity() {
    private val editor by viewModels<EditorState>()
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        setContent {
            MaterialTheme(colorScheme = darkColorScheme(primary = mint, onPrimary = ink, secondary = mint,
                surface = ink, background = ink, surfaceContainer = slate, surfaceVariant = slate,
                secondaryContainer = Color(0xFF204139), onSecondaryContainer = mint)) { Workbench(editor) }
        }
    }
}

@Composable
internal fun Section(title: String, description: String = "") {
    Text(title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
    if (description.isNotEmpty()) Text(description, color = subtle, style = MaterialTheme.typography.bodyMedium)
}

@Composable
internal fun Choice(value: String, values: List<String>, change: (String) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    Box {
        OutlinedButton(onClick = { expanded = true }) {
            Text(value, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Icon(Icons.Outlined.ArrowDropDown, null)
        }
        DropdownMenu(expanded, { expanded = false }) {
            values.forEach { item -> DropdownMenuItem(text = { Text(item) }, onClick = { expanded = false; change(item) }) }
        }
    }
}

@Composable
internal fun Workbench(editor: EditorState) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val s by EngineService.state.collectAsStateWithLifecycle()
    val vault = remember { Vault(context) }
    var profile by remember { mutableStateOf<JSONObject?>(null) }
    var unreadable by remember { mutableStateOf(false) }
    var confirmReset by remember { mutableStateOf(false) }
    var loaded by remember { mutableStateOf(false) }
    var tab by rememberSaveable { mutableIntStateOf(0) }
    var historyPage by rememberSaveable { mutableStateOf("sessions") }
    val editing = editor.dirty
    val tabsState = rememberSaveableStateHolder()
    var notice by remember { mutableStateOf("") }
    var transferring by remember { mutableStateOf(false) }
    val snackbar = remember { SnackbarHostState() }
    fun alert(e: Throwable) { EngineService.state.update { it.copy(error = e.message ?: e.javaClass.simpleName) } }
    LaunchedEffect(Unit) {
        try {
            profile = withContext(Dispatchers.IO) { vault.load() }
            if (profile == null) tab = 4
            else if (s.status == "Stopped" && s.error == null) EngineService.start(context)
        } catch (e: Exception) { tab = 4; unreadable = true; alert(e) }
        loaded = true
    }
    LaunchedEffect(notice) {
        if (notice.isNotEmpty()) { snackbar.showSnackbar(notice); notice = "" }
    }
    fun transfer(block: suspend () -> String) {
        transferring = true
        scope.launch {
            try { notice = withContext(Dispatchers.IO) { block() } }
            catch (e: Exception) { alert(e) }
            finally { transferring = false }
        }
    }
    val folder = rememberLauncherForActivityResult(OpenDocumentTree()) { uri ->
        if (uri != null) transfer { context.importFolder(uri) }
    }
    val export = rememberLauncherForActivityResult(OpenDocumentTree()) { uri ->
        if (uri != null) transfer { context.exportFolder(uri) }
    }
    val tabs = listOf("Chat" to Glyphs.chat, "Files" to Glyphs.folder,
        "Shell" to Glyphs.shell, "History" to Glyphs.history, "Settings" to Icons.Outlined.Settings)
    BackHandler(tab != 0 && profile != null && !editing) { tab = 0 }
    val compact = keyboardVisible()
    Scaffold(snackbarHost = { SnackbarHost(snackbar) }, modifier = Modifier.imePadding(), bottomBar = {
        if (profile != null && !compact) NavigationBar(containerColor = slate) {
            tabs.forEachIndexed { index, (title, icon) -> NavigationBarItem(selected = tab == index,
                enabled = !editing || tab == index, onClick = {
                    if (index == 3) historyPage = "sessions"
                    tab = index
                },
                icon = { Icon(icon, title) }, label = { Text(title, maxLines = 1) }) }
        }
    }) { padding ->
        Column(Modifier.fillMaxSize().padding(padding).padding(horizontal = 16.dp)) {
            if (!compact || s.busy || !s.ready) Row(full.heightIn(min = if (compact) 44.dp else 58.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(Glyphs.code, null, tint = mint, modifier = Modifier.size(30.dp))
                Spacer(Modifier.width(10.dp))
                Column(Modifier.weight(1f)) {
                    if (!compact) Text("SHS Code", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                    val activeModel = s.selectedModel.ifBlank { profile?.optString("model").orEmpty() }
                    Text(if (s.ready) "$activeModel  •  ${if (s.busy) "Running" else "Ready"}" else s.status,
                        color = if (s.ready) mint else subtle, maxLines = 1, overflow = TextOverflow.Ellipsis,
                        style = MaterialTheme.typography.labelMedium)
                }
                if (s.busy) TextButton(onClick = { EngineService.send("cancel") }) { Text("Stop") }
                else if (tab == 0 && s.ready) IconButton(onClick = {
                    EngineService.state.update { it.copy(session = "", lines = emptyList(), delta = "") }
                }) { Icon(Icons.Outlined.AddCircle, "New chat") }
            }
            HorizontalDivider(color = slate)
            if (transferring) Text("Copying workspace…", color = mint)
            s.progress?.let { LinearProgressIndicator(progress = { it }, modifier = full) }
            if (transferring || (!s.ready && s.progress == null && s.status != "Stopped")) LinearProgressIndicator(full)
            if (!loaded) return@Column
            tabsState.SaveableStateProvider(tab) { when (tab) {
                4 -> if (unreadable) {
                    Column(Modifier.verticalScroll(rememberScrollState()).padding(vertical = 18.dp), verticalArrangement = gap) {
                        Section("Could not unlock settings", "Unlock your device and reopen SHS Code to retry. You can still export your workspace.")
                        OutlinedButton({ export.launch(null) }, enabled = !transferring) { Text("Export copy") }
                        OutlinedButton({ confirmReset = true }) { Text("Reset connection") }
                        if (confirmReset) AlertDialog(onDismissRequest = { confirmReset = false },
                            title = { Text("Reset connection?") },
                            text = { Text("This deletes the saved provider credentials and encryption key. Secrets encrypted with that key cannot be recovered. Your project files and chats stay on this device.") },
                            confirmButton = { TextButton({
                                confirmReset = false
                                scope.launch {
                                    try { withContext(Dispatchers.IO) { vault.reset() }; unreadable = false }
                                    catch (e: Exception) { alert(e) }
                                }
                            }) { Text("Reset") } },
                            dismissButton = { TextButton({ confirmReset = false }) { Text("Cancel") } })
                    }
                } else Setup(s, profile, transferring,
                    onImport = { folder.launch(null) }, onExport = { export.launch(null) }, onChat = { tab = 0 },
                    save = { next, test, archive ->
                        scope.launch {
                            try {
                                withContext(Dispatchers.IO) { vault.save(next) }
                                profile = next
                                EngineService.start(context, test, archive)
                                if (!test) tab = 0
                            } catch (e: Exception) { alert(e) }
                        }
                    })
                1 -> FilesPane(transferring, editor) { notice = it }
                else -> if (!s.ready) {
                    Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.Center) {
                        Section(if (s.status == "Stopped") "Engine stopped" else "Preparing your workspace",
                            if (s.status == "Stopped") "Restart to resume from session history." else "The first install can take several minutes. Keep the notification active.")
                        if (s.status == "Stopped") Button({ EngineService.start(context) }) { Text("Restart") }
                    }
                } else when (tab) {
                    0 -> Chat(s, editor) { historyPage = "commands"; tab = 3 }
                    2 -> Shell(s)
                    3 -> History(s, historyPage, { historyPage = it }, { tab = 0 }, { tab = 2 })
                }
            } }
        }
    }
    s.prompts.firstOrNull()?.let { request -> key(request.getString("id")) { Respond(request) } }
    s.error?.let { message ->
        val close = { EngineService.state.update { it.copy(error = null) } }
        AlertDialog(onDismissRequest = close, title = { Text("Something needs attention") }, text = {
            SelectionContainer { Text(message, Modifier.verticalScroll(rememberScrollState())) }
        }, confirmButton = { TextButton(close) { Text("OK") } })
    }
}

private val presets = linkedMapOf(
    "openai" to listOf("gpt-4o-mini", "gpt-4o", "gpt-5"),
    "anthropic" to listOf("claude-sonnet-4-5", "claude-opus-4-1"),
    "google" to listOf("gemini-2.5-flash", "gemini-2.5-pro"),
    "mistral" to listOf("mistral-small-latest", "mistral-large-latest"),
    "universal" to listOf("openai/gpt-oss-20b"), "openrouter" to listOf("openai/gpt-4o-mini"),
    "groq" to listOf("llama-3.3-70b-versatile"), "together" to listOf("meta-llama/Llama-3.3-70B-Instruct-Turbo"),
    "perplexity" to listOf("sonar"),
    "huggingface" to listOf("Qwen/Qwen2.5-Coder-7B-Instruct"),
    "bedrock" to listOf("anthropic.claude-3-5-sonnet-20241022-v2:0"),
    "ollama" to listOf("llama3.2:3b", "qwen2.5-coder:7b"), "lmstudio" to listOf("local-model"),
    "gguf" to listOf("/workspace/model.gguf"), "mock" to listOf("offline-demo"))

private val compatibleTemplates = linkedMapOf(
    "NVIDIA NIM" to ("https://integrate.api.nvidia.com/v1" to "openai/gpt-oss-20b"),
    "7llm" to ("https://api.7llm.com/v1" to "gpt-4o"),
    "Ollama Cloud" to ("https://ollama.com/v1" to "gpt-oss:120b"),
    "OpenCode Zen" to ("https://opencode.ai/zen/v1" to "deepseek-v4-flash-free"),
    "Pollinations" to ("https://text.pollinations.ai/openai" to "openai"),
)

internal fun endpointError(url: String, hasSecret: Boolean): String? {
    val uri = runCatching { URI(url) }.getOrNull()
    if (uri?.host == null || uri.scheme !in listOf("http", "https") || uri.userInfo != null || uri.query != null || uri.fragment != null)
        return "Enter a base URL without credentials or query parameters."
    if (uri.scheme == "http" && hasSecret && uri.host !in listOf("localhost", "127.0.0.1", "[::1]"))
        return "Use HTTPS to protect your key."
    return null
}

@Composable
private fun Setup(s: EngineState, profile: JSONObject?, copying: Boolean, onImport: () -> Unit,
                  onExport: () -> Unit, onChat: () -> Unit, save: (JSONObject, Boolean, android.net.Uri?) -> Unit) {
    val context = LocalContext.current
    val focus = LocalFocusManager.current
    var provider by remember { mutableStateOf(profile?.optString("provider") ?: "openai") }
    var model by remember { mutableStateOf(profile?.optString("model") ?: presets.getValue(provider).first()) }
    var url by remember { mutableStateOf(profile?.optString("url").orEmpty()) }
    var secret by remember { mutableStateOf(profile?.optString("key").orEmpty()) }
    var steps by remember { mutableStateOf(profile?.optString("steps") ?: "30") }
    var access by remember { mutableStateOf(profile?.optString("access").orEmpty()) }
    var region by remember { mutableStateOf(profile?.optString("region") ?: "us-east-1") }
    var runtimeUrl by remember { mutableStateOf(profile?.optString("runtimeUrl").orEmpty()) }
    val connections = remember {
        val saved = profile?.optJSONObject("connections")
        mutableStateMapOf<String, String>().apply {
            saved?.keys()?.forEach { name -> this[name] = saved.getString(name) }
        }
    }
    var archive by rememberSaveable { mutableStateOf<android.net.Uri?>(null) }
    val picker = rememberLauncherForActivityResult(OpenDocument()) { if (it != null) archive = it }
    val scope = rememberCoroutineScope()
    var modelMiB by remember { mutableStateOf<Long?>(null) }
    val models = rememberLauncherForActivityResult(OpenDocument()) { uri ->
        if (uri != null) scope.launch {
            modelMiB = 0
            try {
                val path = withContext(Dispatchers.IO) {
                    importModel(context.filesDir, context.work, checkNotNull(context.contentResolver.openInputStream(uri))) {
                        modelMiB = it / 1_048_576
                    }
                }
                if (provider == "gguf") model = path
            } catch (e: kotlinx.coroutines.CancellationException) { throw e }
            catch (e: Exception) { showError(e.message ?: "Could not copy the model. Check available space.") }
            finally { modelMiB = null }
        }
    }
    val runtimeMeta = remember {
        runCatching { JSONObject(context.assets.open("runtime.json").bufferedReader().use { it.readText() }) }
            .getOrNull()
    }
    val bundledRuntimeUrl = runtimeMeta?.optJSONObject("linux.shs")?.optString("url").orEmpty()
    val installedVersion = runtimeMeta?.optJSONObject("linux.shs")?.optString("sha256").orEmpty()
    val runtimeInstalled = remember(installedVersion, s.ready, s.status == "Stopped") {
        val marker = java.io.File(context.filesDir, "linux/.linux-version")
        marker.isFile && marker.readText() == installedVersion
    }
    val runtimeUrlError = when {
        archive != null || runtimeInstalled -> null
        runtimeUrl.isNotBlank() -> runCatching { runtimeUri(runtimeUrl.trim()) }.exceptionOrNull()?.message
        bundledRuntimeUrl.isNotBlank() -> null
        else -> "Enter an HTTPS download URL or select the matching linux.shs file."
    }
    val endpoint = provider in setOf("universal", "openrouter", "lmstudio", "ollama", "huggingface", "groq", "together", "perplexity")
    val connectionError = validateConnections(connections)
    val error = when {
        runtimeUrlError != null -> runtimeUrlError
        model.isBlank() -> "Enter a model name."
        (steps.toIntOrNull() ?: 0) < 1 -> "Choose at least one step."
        provider in setOf("openai", "anthropic", "google", "mistral", "bedrock") && secret.isBlank() -> "Enter your provider key."
        provider == "bedrock" && access.isBlank() -> "Enter an AWS access ID."
        connectionError != null -> connectionError
        endpoint && (url.isNotBlank() || provider != "huggingface") -> endpointError(url.trim(), secret.isNotBlank())
        else -> null
    }
    val enabled = !s.busy && !copying && modelMiB == null && (s.ready || s.status == "Stopped")
    fun submit(test: Boolean) {
        focus.clearFocus()
        save(json("provider" to provider, "model" to model.trim(), "key" to secret.trim(),
            "url" to url.trim(), "runtimeUrl" to runtimeUrl.trim(), "steps" to steps.toInt(),
            "access" to access.trim(), "region" to region.trim(), "connections" to JSONObject(connections.filterValues { it.isNotBlank() })),
            test, archive.takeUnless { runtimeInstalled })
    }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(vertical = 16.dp), verticalArrangement = gap) {
        if (profile == null) {
            Text("Set up SHS Code", style = MaterialTheme.typography.headlineMedium)
            Text("Install the ARM64 Linux runtime once. Allow 5 GB of free space, plus room for projects and models. If a download stops, retry to resume. Cloud models receive your prompts and selected files.", color = subtle)
        }
        Section("1   Workspace", "Start with private storage or import a trusted folder. Edits stay in the app until you export a copy. Export before uninstalling.")
        Row(full.horizontalScroll(rememberScrollState()), horizontalArrangement = gap) {
            OutlinedButton(onImport, enabled = enabled) { Text("Import folder") }
            OutlinedButton(onExport, enabled = enabled) { Text("Export copy") }
        }
        // Android controls the runtime prompt for apps targeting API 32 or lower.
        TextButton({
            runCatching { context.startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)) }
                .onFailure { showError("Use Android Settings → Apps → SHS Code → Notifications.") }
        }) {
            val enabledNow = context.getSystemService(NotificationManager::class.java).areNotificationsEnabled()
            Text(if (enabledNow) "Run notification settings" else "Enable run notifications")
        }
        Section("2   Linux runtime", if (runtimeInstalled) "Installed. No download needed." else
            "One-time setup: ${runtimeMeta?.optJSONObject("linux.shs")?.optLong("size")?.div(1_048_576)} MiB. The app checks the file before installing it.")
        if (!runtimeInstalled) {
        OutlinedTextField(runtimeUrl, { runtimeUrl = it }, full, enabled = enabled && archive == null, label = { Text("Linux runtime download URL") },
            placeholder = { Text("https://host/path/linux.shs") }, singleLine = true,
            supportingText = {
                Text(when {
                    runtimeUrlError != null -> runtimeUrlError
                    archive != null -> "Using the selected file for this installation."
                    runtimeUrl.isNotBlank() -> "Use HTTPS. The SHA-256 is checked before installation; byte-range support enables resume."
                    bundledRuntimeUrl.isNotBlank() -> "Using the runtime URL configured in this APK."
                    else -> "Required for first install. The server should support byte-range requests for resume."
                }, color = if (runtimeUrlError != null) MaterialTheme.colorScheme.error else subtle)
            })
        OutlinedButton({ if (archive == null) picker.launch(arrayOf("*/*")) else archive = null }, enabled = enabled) {
            Text(if (archive == null) "Choose linux.shs from device" else "Remove selected file")
        }
        }
        Section("3   Model connection", "Choose universal for an OpenAI-compatible service. You can also type a model ID.")
        if (s.selectedModel.isNotBlank()) {
            Text("Commands selected ${s.selectedProvider} / ${s.selectedModel}. Saving here replaces that selection with the connection below.", color = mint)
        }
        if (modelMiB == null) Choice(provider, presets.keys.toList()) {
            provider = it; model = presets.getValue(it).first(); secret = ""; access = ""
            url = when (it) {
                "ollama" -> "http://127.0.0.1:11434"
                "lmstudio" -> "http://127.0.0.1:1234/v1"
                "openrouter" -> "https://openrouter.ai/api/v1"
                "universal" -> "https://integrate.api.nvidia.com/v1"
                "groq" -> "https://api.groq.com/openai/v1"
                "together" -> "https://api.together.xyz/v1"
                "perplexity" -> "https://api.perplexity.ai"
                else -> ""
            }
        }
        if (provider == "universal") {
            Choice("Use a provider template", compatibleTemplates.keys.toList()) { name ->
                val (base, defaultModel) = compatibleTemplates.getValue(name)
                url = base; model = defaultModel; secret = ""
            }
            Text("Check the endpoint and model with your provider before entering a key.", color = subtle)
        }
        if (endpoint) OutlinedTextField(url, { url = it; secret = "" }, full, label = { Text("Base URL") }, singleLine = true)
        if (provider == "bedrock") {
            OutlinedTextField(access, { access = it }, full, label = { Text("AWS access ID") }, singleLine = true)
            OutlinedTextField(region, { region = it }, full, label = { Text("AWS region") }, singleLine = true)
        }
        if (provider == "mock") Text("Built-in diagnostic only. It cannot answer real questions.", color = MaterialTheme.colorScheme.error)
        if (provider == "gguf") {
            Text("Copy a trusted GGUF model that fits your device's RAM, or enter a path already under /workspace. Keep this screen open while copying. The model is included in workspace exports.", color = subtle)
            OutlinedButton({ models.launch(arrayOf("*/*")) }, enabled = enabled) {
                Text(modelMiB?.let { "Copying model • $it MiB" } ?: "Choose GGUF file")
            }
            if (modelMiB != null) LinearProgressIndicator(full)
        }
        if (provider !in setOf("gguf", "mock")) OutlinedTextField(secret, { secret = it }, full,
            label = { Text(if (provider == "bedrock") "AWS secret" else "API key") }, singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password), visualTransformation = PasswordVisualTransformation())
        OutlinedTextField(model, { model = it }, full, label = { Text(if (provider == "gguf") "Imported model path" else "Model") }, singleLine = true)
        if (presets.getValue(provider).size > 1) Choice("Select a model", presets.getValue(provider)) { model = it }
        OutlinedTextField(steps, { steps = it }, full, label = { Text("Maximum agent steps") }, singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
        Connections(connections)
        Section("4   Check your setup", "The key is encrypted with Android Keystore. Only import trusted projects: their configuration, tools and shell commands can access credentials while running. Saving restarts Linux and stops active shells and jobs.")
        if (error != null) Text(error, color = subtle)
        Button({ submit(true) }, full, enabled && error == null) { Text("Save & send test message") }
        if (s.test.isNotBlank()) {
            Text("Last reply • ${profile?.optString("model")}\n${s.test}", color = mint)
            Button(onChat, full) { Text("Go to chat") }
        }
        OutlinedButton({ submit(false) }, full, enabled && error == null) { Text("Save & start without testing") }
        if (s.ready) TextButton({ context.stopService(Intent(context, EngineService::class.java)) }) { Text("Stop local engine") }
    }
}

internal fun validateConnections(values: Map<String, String>): String? {
    val mcpUrl = values["SHSCODE_MCP_URL"].orEmpty().trim()
    val mcpKey = values["SHSCODE_MCP_API_KEY"].orEmpty()
    if (mcpKey.isNotBlank() && endpointError(mcpUrl, true) != null)
        return "Set an HTTPS or loopback base URL under Connections → MCP client."
    for ((name, value) in values) {
        if (value.isBlank()) continue
        val valid = when {
            name.endsWith("_PORT") -> (value.toIntOrNull() ?: 0) in 1..65535
            name == "EMAIL_POLL_INTERVAL" -> (value.toIntOrNull() ?: 0) > 0
            name == "DISCORD_INTENTS" -> (value.toIntOrNull() ?: -1) >= 0
            else -> '\u0000' !in value
        }
        if (!valid) return "Check $name under Connections."
    }
    return null
}

@Composable
private fun Connections(values: MutableMap<String, String>) {
    val context = LocalContext.current
    val groups = remember { JSONObject(context.assets.open("connections.json").bufferedReader().use { it.readText() }) }
    val names = groups.keys().asSequence().sorted().toList()
    var selected by remember { mutableStateOf("") }
    Section("Connections (optional)", "Configure a channel or tool, then save below. Keys are encrypted with your model settings. Clear a field to remove its saved value. Start trusted channels from History → Channels.")
    Choice(selected.ifBlank { "Choose connection" }, names) { selected = it }
    if (selected.isEmpty()) return
    if (selected == "MCP client") Text("For an authenticated HTTP server, pair its base URL with its X-API-Key. After saving, use Commands → /mcp add name sse <base URL>. Changing the URL clears the key.", color = subtle)
    val fields = groups.getJSONArray(selected)
    for (i in 0 until fields.length()) {
        val name = fields.getString(i)
        val secret = listOf("TOKEN", "PASS", "KEY", "_WS").any { it in name }
        OutlinedTextField(values[name].orEmpty(), {
            if (name == "SHSCODE_MCP_URL" && values[name] != it) values.remove("SHSCODE_MCP_API_KEY")
            values[name] = it
        }, full, singleLine = true,
            label = { Text(name) }, visualTransformation = if (secret) PasswordVisualTransformation() else VisualTransformation.None,
            keyboardOptions = KeyboardOptions(autoCorrectEnabled = false, keyboardType = if (secret) KeyboardType.Password else KeyboardType.Text))
    }
    TextButton({ selected = "" }) { Text("Hide connection") }
}
