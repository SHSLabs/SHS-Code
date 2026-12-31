from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest


class FakePage:
    url = "https://example.test/"

    async def goto(self, url, **kwargs):
        self.url = url

    async def title(self):
        return "Example"

    async def click(self, selector):
        self.clicked = selector

    async def fill(self, selector, text):
        self.typed = (selector, text)

    async def screenshot(self, **kwargs):
        return b"jpeg-bytes"

    async def evaluate(self, script, *args):
        return "page text"

    async def go_back(self):
        return None

    async def go_forward(self):
        return None

    async def close(self):
        return None


@pytest.mark.asyncio
async def test_browser_actions_emit_session_scoped_visual_events(monkeypatch):
    from app.activity import ActivityBus
    from app.tool.browser_use_tool import BrowserUseTool

    page = FakePage()
    tool = BrowserUseTool(session_id="visual-session")

    async def ensure_browser():
        tool._page = page
        tool._provider = "playwright"

    monkeypatch.setattr(tool, "_ensure_browser", ensure_browser)
    events = []
    ActivityBus.subscribe(lambda kind, data: events.append((kind, data)))
    try:
        await tool.execute("navigate", url="https://example.test/form")
        await tool.execute("click", selector="#submit")
        await tool.execute("type", selector="#name", text="private text")
        screenshot = await tool.execute("screenshot")
    finally:
        ActivityBus.unsubscribe_all()

    kinds = [kind for kind, _ in events]
    assert "browser_navigation" in kinds
    assert "browser_click" in kinds
    assert "browser_type" in kinds
    assert "browser_screenshot" in kinds
    typed = next(data for kind, data in events if kind == "browser_type")
    assert typed["session_id"] == "visual-session"
    assert typed["text_length"] == len("private text")
    assert "private text" not in str(typed)
    assert screenshot.base64_image


@pytest.mark.asyncio
async def test_obscura_is_attempted_before_playwright_fallback(monkeypatch):
    from app.activity import ActivityBus
    from app.tool.browser_use_tool import BrowserUseTool

    class FakeBrowser:
        async def new_page(self):
            return FakePage()

    class FakeChromium:
        def __init__(self):
            self.launches = []

        async def launch(self, **kwargs):
            self.launches.append(kwargs)
            if not kwargs.get("executable_path"):
                return FakeBrowser()
            raise AssertionError("Obscura executable should not be used in this fixture")

    class FakePlaywright:
        def __init__(self, chromium):
            self.chromium = chromium

        async def stop(self):
            return None

    chromium = FakeChromium()
    starts = []

    class FakePlaywrightStarter:
        async def start(self):
            starts.append(True)
            return FakePlaywright(chromium)

    fake_package = SimpleNamespace()
    fake_api = SimpleNamespace(async_playwright=lambda: FakePlaywrightStarter())
    monkeypatch.setitem(sys.modules, "playwright", fake_package)
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake_api)
    monkeypatch.setenv("SHSCODE_BROWSER_PROVIDER", "obscura")
    monkeypatch.setenv("SHSCODE_BROWSER_FALLBACK", "playwright")
    monkeypatch.delenv("SHSCODE_OBSCURA_WS", raising=False)
    monkeypatch.delenv("SHSCODE_OBSCURA_EXECUTABLE", raising=False)
    monkeypatch.delenv("SHSCODE_PLAYWRIGHT_WS", raising=False)

    events = []
    ActivityBus.subscribe(lambda kind, data: events.append((kind, data)))
    try:
        tool = BrowserUseTool(session_id="fallback-session")
        await tool._ensure_browser()
    finally:
        ActivityBus.unsubscribe_all()

    assert tool._provider == "playwright"
    provider_events = [data for kind, data in events if kind == "browser_provider"]
    assert provider_events[-1]["requested"] == "obscura"
    assert provider_events[-1]["selected"] == "playwright"
    assert provider_events[-1]["fallback"] is True
    assert len(starts) == 1
    assert len(chromium.launches) == 1
    await tool.cleanup()
    assert tool._playwright is None


async def test_default_fallback_can_use_real_chromium(monkeypatch):
    pw = pytest.importorskip('playwright.async_api')
    from app.tool.browser_use_tool import BrowserUseTool

    tool = BrowserUseTool()
    monkeypatch.setattr(tool, '_settings', lambda: {})
    for key in ('BROWSER_PROVIDER', 'BROWSER_FALLBACK', 'OBSCURA_WS', 'OBSCURA_EXECUTABLE', 'PLAYWRIGHT_WS'):
        monkeypatch.delenv('SHSCODE_' + key, raising=False)
    try:
        try:
            await tool._ensure_browser()
        except pw.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip('Chromium not installed')
            raise
        assert tool._provider == 'playwright'
        await tool._page.set_content('<title>Local</title><input id="field">')
        await tool.execute('type', selector='#field', text='fixture')
        assert await tool._page.input_value('#field') == 'fixture'
        assert (await tool.execute('screenshot')).base64_image
    finally:
        await tool.cleanup()
    assert tool._browser is tool._playwright is tool._page is None


def test_gui_has_live_browser_character_and_fallback_contract():
    from pathlib import Path

    gui = (Path(__file__).parents[1] / "app/server/static/gui.html").read_text()
    assert 'id="browser-viewport"' in gui
    assert 'id="browser-image"' in gui
    assert 'id="character-avatar"' in gui
    assert "browser_screenshot" in gui
    assert "browser_frame" in gui
    assert "character-pulse" in gui
    assert 'src="/static/shs-agent-profile.jpg"' in gui
    assert 'data-avatar-src="/static/shs-agent-profile.jpg"' in gui
    assert 'id="character-enabled"' in gui
    assert "shs-agent-placeholder.svg" in gui


def test_browser_defaults_to_obscura_with_playwright_fallback():
    from app.config import BrowserConfig

    browser = BrowserConfig()
    assert browser.provider == "obscura"
    assert browser.fallback_provider == "playwright"
