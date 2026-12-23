package org.shslab.shscode

import android.content.Intent
import android.os.Build
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/** Run on an empty app install. Exercises Android's real launcher, Keystore and PTY. */
@RunWith(AndroidJUnit4::class)
class DeviceTest {
    @get:Rule val ui = createAndroidComposeRule<MainActivity>()

    @Test fun firstInstallAndTurn() {
        if (Build.VERSION.SDK_INT >= 33) {
            // On legacy targets the system otherwise prompts over the setup UI.
            InstrumentationRegistry.getInstrumentation().uiAutomation.grantRuntimePermission(
                ui.activity.packageName, android.Manifest.permission.POST_NOTIFICATIONS)
        }
        ui.waitUntil(15000) { ui.onAllNodesWithText("Set up SHS Code").fetchSemanticsNodes().isNotEmpty() }
        InstrumentationRegistry.getArguments().getString("runtimeUrl")?.let { url ->
            ui.onNodeWithText("Linux runtime download URL").performScrollTo().performTextInput(url)
        }
        ui.onNodeWithText("openai").performScrollTo().performClick()
        ui.onNodeWithText("mock").performScrollTo().performClick()
        ui.onNodeWithText("Save & send test message").performScrollTo().assertIsEnabled().performClick()
        ui.waitUntil(900000) { EngineService.state.value.let { it.error != null || it.test.isNotEmpty() } }
        val state = EngineService.state.value
        assertNull(state.error)
        assertTrue(state.test.contains("MockLLM"))
        val profile = Vault(ui.activity).load()!!
        assertEquals("mock", profile.getString("provider"))
        assertFalse(profile.has("serverKey"))
        assertTrue(EngineService.serverKey.isNotEmpty())
        assertTrue(state.commands.contains("/version") && state.programs.contains("shscode-gateway"))
        ui.onNodeWithText("Go to chat").performScrollTo().performClick()
        ui.onNode(hasSetTextAction()).performTextInput("Hello")
        ui.onNodeWithContentDescription("Send").performClick()
        ui.waitUntil(60000) { EngineService.state.value.prompts.isNotEmpty() }
        ui.onNodeWithText("Allow once").performClick()
        ui.waitUntil(60000) { !EngineService.state.value.busy }
        assertTrue(EngineService.state.value.lines.any { it.text.contains("Hello from SHS Code!") && it.role == "Output" })
        ui.waitUntil(10000) { ui.onAllNodesWithText("History").fetchSemanticsNodes().isNotEmpty() }
        ui.onNodeWithText("History").performClick()
        ui.onNodeWithText("Sessions").performClick()
        ui.onNodeWithText("Commands").performScrollTo().performClick()
        ui.onNode(hasSetTextAction()).performTextInput("/version")
        ui.onNodeWithContentDescription("Run CLI command").performClick()
        ui.waitUntil(30000) { EngineService.state.value.console.any { it.text.startsWith("SHS Code v") } }
        ui.waitUntil(10000) { ui.onAllNodesWithText("Shell").fetchSemanticsNodes().isNotEmpty() }
        ui.onNodeWithText("Shell").performClick()
        ui.onNode(hasSetTextAction()).performTextInput("uname -m")
        ui.onNodeWithContentDescription("Enter").performClick()
        ui.waitUntil(30000) { "aarch64" in EngineService.state.value.terminal }
        ui.activityRule.scenario.recreate()
        ui.waitUntil(15000) { EngineService.state.value.ready }
        assertTrue("aarch64" in EngineService.state.value.terminal)
        ui.activity.stopService(Intent(ui.activity, EngineService::class.java))
        ui.waitUntil(15000) { EngineService.state.value.status == "Stopped" }
    }
}
