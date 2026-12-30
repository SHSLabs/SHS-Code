package org.shslab.shscode

import android.app.*
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.util.Base64
import androidx.compose.ui.text.AnnotatedString
import kotlinx.coroutines.*
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONArray
import org.json.JSONObject
import java.security.SecureRandom
import java.util.concurrent.TimeUnit

internal fun json(vararg pairs: Pair<String, Any?>) = JSONObject().apply { pairs.forEach { put(it.first, it.second) } }
internal fun JSONArray.rows() = List(length()) { getJSONObject(it) }
internal data class Line(val role: String, val text: String)
internal data class EngineState(
    val status: String = "Stopped", val ready: Boolean = false, val busy: Boolean = false,
    val progress: Float? = null, val error: String? = null, val session: String = "",
    val lines: List<Line> = emptyList(), val delta: String = "", val prompts: List<JSONObject> = emptyList(),
    val sessions: List<JSONObject> = emptyList(), val terminal: AnnotatedString = AnnotatedString(""), val test: String = "",
    val program: String = "", val programOutput: AnnotatedString = AnnotatedString(""), val programRunning: Boolean = false,
    val programs: List<String> = emptyList(), val providers: List<String> = emptyList(),
    val selectedModel: String = "", val selectedProvider: String = "", val thinkingLevel: String = "default",
    val activity: List<String> = emptyList(),
    val commands: List<String> = emptyList(), val console: List<Line> = emptyList(), val consoleExit: Int = 0,
    val panel: String = "", val report: String = "", val step: Int = 0,
) {
    fun event(msg: JSONObject): EngineState {
        val text = msg.optString("text")
        val event = msg.getString("event")
        fun add(role: String, body: String) = copy(lines = lines + Line(role, body))
        fun activityLabel(): String = when (event) {
            "browser_provider" -> "Browser • ${msg.optString("selected", msg.optString("requested"))}"
            "browser_navigation" -> "Browser • opened ${msg.optString("url")}"
            "browser_screenshot" -> "Browser • screenshot captured"
            "browser_error" -> "Browser • ${msg.optString("error", "error")}"
            "browser_end" -> "Browser • finished"
            "llm_start" -> "Thinking • ${msg.optString("model")}"
            "llm_end" -> "Thinking • response received"
            "rate_limit_wait" -> "Provider • waiting for rate limit"
            else -> "${event.replace('_', ' ')}${msg.optString("tool").takeIf { it.isNotBlank() }?.let { " • $it" } ?: ""}"
        }
        return when (event) {
            "ready" -> copy(ready = true, status = "Ready", progress = null,
                commands = msg.getJSONArray("commands").let { list -> List(list.length()) { list.getString(it) } },
                selectedModel = msg.optJSONObject("selection")?.optString("model").orEmpty(),
                selectedProvider = msg.optJSONObject("selection")?.optString("provider").orEmpty(),
                thinkingLevel = msg.optJSONObject("selection")?.optString("thinking", "default") ?: "default",
                providers = msg.optJSONArray("providers")?.let { list -> List(list.length()) { list.getString(it) } } ?: emptyList(),
                programs = msg.getJSONArray("programs").let { list -> List(list.length()) { list.getString(it) } })
            "selection" -> copy(selectedModel = msg.getJSONObject("selection").getString("model"),
                selectedProvider = msg.getJSONObject("selection").getString("provider"),
                thinkingLevel = msg.getJSONObject("selection").optString("thinking", thinkingLevel))
            "error" -> copy(error = text)
            "tested" -> copy(test = text)
            "idle" -> copy(busy = false, prompts = emptyList(), delta = "", step = 0)
            "session" -> copy(session = msg.getString("id"))
            "user_prompt" -> add("You", text).copy(busy = true)
            "sessions" -> copy(sessions = msg.getJSONArray("sessions").rows())
            "history" -> {
                val history = msg.getJSONArray("messages").rows() + msg.getJSONArray("calls").rows()
                copy(busy = false, session = msg.getString("session_id"), lines = history.sortedBy { it.optDouble("ts", 0.0) }.mapNotNull {
                    if (it.has("tool_name")) Line("Tool • ${it.getString("tool_name")}",
                        (it.optString("args") + "\n" + it.optString(if (it.optBoolean("success") || it.optInt("success") == 1 || it.isNull("error")) "output" else "error")).trim().take(8000))
                    else when (it.optString("role")) {
                        "user" -> Line("You", it.optString("content"))
                        "assistant" -> Line("SHS Code", it.optString("content"))
                        else -> null
                    }
                })
            }
            "prompt" -> copy(prompts = prompts + msg)
            "dismiss" -> copy(prompts = prompts.filterNot { it.optString("id") == msg.optString("id") })
            "llm_delta" -> copy(delta = delta + text)
            "browser_provider", "browser_action", "browser_navigation", "browser_click", "browser_type",
            "browser_screenshot", "browser_error", "browser_end", "llm_start", "llm_end",
            "rate_limit_wait", "rate_limit_resume" -> copy(activity = (activity + activityLabel()).takeLast(24))
            "step_start" -> copy(step = msg.getInt("step"))
            "tool_start" -> copy(lines = lines + listOfNotNull(delta.takeIf { it.isNotBlank() }?.let { Line("SHS Code", it) },
                Line("Tool • ${msg.optString("tool")}", msg.optString("args_preview"))), delta = "")
            "tool_end", "tool_error" -> add(if (msg.optBoolean("success")) "Output" else "Tool error",
                msg.optString("preview", msg.optString("error")))
            "result" -> add("SHS Code • ${msg.optString("status")}", text).copy(delta = "")
            "detached" -> add("Detached", "Run ${msg.getString("run")} • see Runs for status.").copy(session = msg.getString("session"))
            "cancelled" -> add("Stopped", "Run interrupted")
            "terminal" -> copy(terminal = terminalText(text, msg.optJSONArray("styles")))
            "terminal_closed" -> copy(terminal = terminal + AnnotatedString("\nShell closed. Press Enter to start a new shell."))
            "program_started" -> copy(program = msg.getString("name"), programRunning = true, programOutput = AnnotatedString(""))
            "program" -> copy(programOutput = terminalText(text, msg.optJSONArray("styles")))
            "program_closed" -> copy(programRunning = false, programOutput = programOutput + AnnotatedString("\nProgram exited."))
            "panel" -> {
                val data = msg.getJSONObject("data")
                if (msg.getString("name") != "cli") copy(panel = msg.getString("name"), report = data.toString(2))
                else {
                    val list = data.getJSONArray("commands")
                    val output = data.optString("output")
                    val action = data.optString("action")
                    copy(commands = List(list.length()) { list.getString(it) },
                        consoleExit = consoleExit + if (action == "exit") 1 else 0,
                        console = when {
                            action in listOf("exit", "clear") -> emptyList()
                            output.isEmpty() -> console
                            else -> (console + Line(data.optString("verb"), output)).takeLast(40)
                        })
                }
            }
            else -> this
        }
    }
}

class EngineService : Service() {
    companion object {
        internal val state = MutableStateFlow(EngineState())
        private val lock = Mutex()
        @Volatile internal var serverKey: String = ""
            private set
        @Volatile private var outbox: Channel<String>? = null
        internal fun send(op: String, vararg pairs: Pair<String, Any?>) {
            val msg = json(*pairs).put("op", op)
            val wasBusy = state.value.busy
            if (op == "history" || (op == "cli" && msg.optString("command").isNotBlank()))
                state.update { it.copy(busy = true) }
            if (outbox?.trySend(msg.toString())?.isSuccess != true) {
                state.update { it.copy(error = "Could not send request. Retry or restart in Settings.",
                    busy = when (op) {
                        "cli" -> wasBusy
                        "history", "test", "qa", "run", "multi", "team" -> false
                        else -> it.busy
                    }) }
            }
        }
        internal fun start(context: Context, test: Boolean = false, archive: android.net.Uri? = null) {
            state.update { it.copy(status = "Starting…", ready = false, error = null, test = "") }
            context.startForegroundService(Intent(context, EngineService::class.java).setData(archive).putExtra("test", test))
        }
    }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var job: Job? = null
    private val runtime by lazy { Runtime(this) }
    private val networks by lazy { getSystemService(ConnectivityManager::class.java) }
    private val callback = object : ConnectivityManager.NetworkCallback() {
        override fun onLinkPropertiesChanged(network: Network, linkProperties: LinkProperties) {
            if (state.value.ready) scope.launch { runCatching { runtime.dns() } }
        }
    }
    override fun onBind(intent: Intent?) = null
    override fun onCreate() {
        super.onCreate()
        getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel("engine", "Local engine", NotificationManager.IMPORTANCE_LOW))
        networks.registerDefaultNetworkCallback(callback)
    }
    private fun notification(text: String): Notification {
        val flags = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        val show = PendingIntent.getActivity(this, 1, Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP), flags)
        val stop = PendingIntent.getService(this, 2, Intent(this, EngineService::class.java).setAction("stop"), flags)
        return Notification.Builder(this, "engine").setContentTitle("SHS Code").setContentText(text)
            .setSmallIcon(R.drawable.mark).setOngoing(true).setOnlyAlertOnce(true).setContentIntent(show)
            .addAction(Notification.Action.Builder(null, "Stop engine", stop).build()).build()
    }
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == "stop") {
            stopSelf()
            return START_NOT_STICKY
        }
        startForeground(1, notification("Preparing your local environment"))
        job?.cancel()
        job = scope.launch {
            try {
                lock.withLock {
                    val profile = checkNotNull(Vault(this@EngineService).load()) { "Select a provider first" }
                    runtime.install(profile.optString("runtimeUrl"), intent?.data) { status, fraction ->
                        state.update { it.copy(status = status, progress = fraction) }
                    }
                    state.update { it.copy(status = "Starting Python…", progress = null, terminal = AnnotatedString(""), busy = false,
                        program = "", programRunning = false, programOutput = AnnotatedString(""), console = emptyList()) }
                    serve(profile, intent?.getBooleanExtra("test", false) == true)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                state.update { it.copy(status = "Stopped", ready = false, progress = null, busy = false,
                    prompts = emptyList(), error = e.message ?: e.javaClass.simpleName) }
                stopSelf(startId)
            }
        }
        return START_NOT_STICKY
    }

    private suspend fun serve(profile: JSONObject, test: Boolean): Unit = coroutineScope {
        val process = runtime.start()
        val channel = Channel<String>(128)
        val diagnostic = StringBuffer()
        // The local API key is per engine, separate from the saved provider profile.
        serverKey = Base64.encodeToString(ByteArray(32).also(SecureRandom()::nextBytes),
            Base64.NO_WRAP or Base64.URL_SAFE or Base64.NO_PADDING)
        val writer = launch {
            process.outputStream.bufferedWriter().use { output ->
                output.write(JSONObject(profile.toString()).put("serverKey", serverKey).toString() + "\n")
                output.flush()
                for (line in channel) {
                    output.write(line + "\n")
                    output.flush()
                }
            }
        }
        launch {
            process.errorStream.bufferedReader().useLines { lines ->
                lines.forEach { line ->
                    diagnostic.appendLine(line.take(1000))
                    if (diagnostic.length > 3000) diagnostic.delete(0, diagnostic.length - 2000)
                }
            }
        }
        val reader = launch {
            process.inputStream.bufferedReader().useLines { lines ->
                lines.forEach { line ->
                    ensureActive()
                    val frame = JSONObject(line)
                    when (frame.getString("event")) {
                        "ready" -> {
                            outbox = channel
                            if (test) {
                                state.update { it.copy(busy = true) }
                                send("test")
                            }
                            startForeground(1, notification("Linux and SHS Code are running locally"))
                        }
                        "prompt" -> startForeground(1, notification("Waiting for your response"))
                        "selection" -> {
                            profile.put("selection", frame.getJSONObject("selection"))
                            runCatching { Vault(this@EngineService).save(profile) }.onFailure {
                                state.update { it.copy(error = "Model changed for this run. Android could not save the selection.") }
                            }
                        }
                        "idle" -> startForeground(1, notification("Local engine ready"))
                    }
                    state.update { it.event(frame) }
                }
            }
        }
        try {
            reader.join()
            val detail = diagnostic.toString().takeLast(1000)
            val connections = profile.optJSONObject("connections") ?: JSONObject()
            val values = connections.keys().asSequence().map { connections.optString(it) }.toList()
            val safe = (listOf("key", "fernet").map { profile.optString(it) } + values + serverKey).filter { it.isNotEmpty() }
                .fold(detail) { text, key -> text.replace(key, "[redacted]") }
            error("Engine exited. $safe")
        } finally {
            outbox = null
            serverKey = ""
            channel.close()
            writer.cancel()
            runCatching { process.outputStream.close() }
            if (!process.waitFor(3, TimeUnit.SECONDS)) process.destroy()
            if (!process.waitFor(2, TimeUnit.SECONDS)) process.destroyForcibly()
        }
    }

    override fun onDestroy() {
        networks.unregisterNetworkCallback(callback)
        scope.cancel()
        state.update { it.copy(ready = false, busy = false, status = "Stopped", prompts = emptyList(), progress = null) }
        super.onDestroy()
    }
}
