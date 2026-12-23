package org.shslab.shscode

import android.Manifest
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts.RequestPermission
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.Lifecycle
import kotlinx.coroutines.delay

internal fun afterWake(text: String): String? {
    val phrase = Regex("""\bhey[ ,]+s[ .]*h[ .]*s[ .]*code\b[ ,.:!?-]*""", RegexOption.IGNORE_CASE)
    return phrase.find(text)?.let { text.substring(it.range.last + 1).trim() }
}

/** Android mediates the microphone; a PRoot guest has no Android audio input. */
@Composable
internal fun WakeControl(append: (String) -> Unit) {
    val context = LocalContext.current
    var explain by remember { mutableStateOf(false) }
    var listening by remember { mutableStateOf(false) }
    var awake by remember { mutableStateOf(false) }
    val onSpeech by rememberUpdatedState(append)
    val permission = rememberLauncherForActivityResult(RequestPermission()) {
        listening = it
        if (!it) showError("Microphone access is required for wake phrases. You can still type messages.")
    }
    TextButton({ if (listening) listening = false else explain = true }) {
        Text(when { awake && listening -> "Speak now • Stop"; listening -> "Listening • Stop"; else -> "Wake phrase" })
    }
    if (explain) AlertDialog(onDismissRequest = { explain = false }, title = { Text("Listen for ‘Hey SHS Code’?") },
        text = { Text("Say the phrase followed by your message. You'll review it before sending. Android's speech service may process audio online. Listening stops after one message, after a minute or when you leave chat.") },
        dismissButton = { TextButton({ explain = false }) { Text("Cancel") } },
        confirmButton = { TextButton({
            explain = false
            awake = false
            if (SpeechRecognizer.isRecognitionAvailable(context)) permission.launch(Manifest.permission.RECORD_AUDIO)
            else showError("Install an Android speech recognition service first.")
        }) { Text("Listen") } })
    if (!listening) return
    LifecycleEventEffect(Lifecycle.Event.ON_PAUSE) { listening = false }
    LaunchedEffect(Unit) { delay(60_000); listening = false }
    DisposableEffect(context) {
        val handler = Handler(Looper.getMainLooper())
        var active = true
        val recognizer = runCatching { SpeechRecognizer.createSpeechRecognizer(context) }.getOrNull()
        val request = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
        fun listen() {
            if (active && listening) runCatching { checkNotNull(recognizer).startListening(request) }
                .onFailure { listening = false; showError("Could not start Android speech recognition.") }
        }
        recognizer?.setRecognitionListener(object : RecognitionListener {
            override fun onResults(results: Bundle?) {
                if (!active || !listening) return
                val text = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull().orEmpty()
                val message = if (awake) text else afterWake(text)
                if (!message.isNullOrBlank()) {
                    listening = false
                    onSpeech(message)
                } else {
                    awake = message != null
                    handler.postDelayed({ listen() }, 300)
                }
            }
            override fun onError(error: Int) {
                if (!active || !listening) return
                if (error == SpeechRecognizer.ERROR_NO_MATCH || error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT)
                    handler.postDelayed({ listen() }, 500)
                else { listening = false; showError("Speech service stopped (Android error $error). Try dictation instead.") }
            }
            override fun onReadyForSpeech(params: Bundle?) = Unit
            override fun onBeginningOfSpeech() = Unit
            override fun onRmsChanged(rmsdB: Float) = Unit
            override fun onBufferReceived(buffer: ByteArray?) = Unit
            override fun onEndOfSpeech() = Unit
            override fun onPartialResults(partialResults: Bundle?) = Unit
            override fun onEvent(eventType: Int, params: Bundle?) = Unit
        })
        listen()
        onDispose {
            active = false
            handler.removeCallbacksAndMessages(null)
            recognizer?.cancel()
            recognizer?.destroy()
        }
    }
}
