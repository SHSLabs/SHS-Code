import asyncio
import os
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.tool.browser_use_tool import BrowserUseTool
from tests import test_gui_slice8 as fixtures

client = fixtures.client
gui = fixtures.gui
page = fixtures.page


@pytest.fixture
def runtime(monkeypatch):
    pw = pytest.importorskip('playwright.async_api')
    browser = AsyncMock()
    driver = AsyncMock()
    driver.chromium.launch.return_value = browser
    driver.chromium.connect.return_value = browser
    driver.chromium.connect_over_cdp.return_value = browser
    monkeypatch.setattr(pw, 'async_playwright', lambda: SimpleNamespace(start=AsyncMock(return_value=driver)))
    for name in ('OBSCURA_WS', 'OBSCURA_CDP', 'OBSCURA_EXECUTABLE', 'PLAYWRIGHT_WS'):
        monkeypatch.delenv('SHSCODE_' + name, raising=False)
    monkeypatch.setenv('SHSCODE_BROWSER_PROVIDER', 'obscura')
    monkeypatch.setenv('SHSCODE_BROWSER_FALLBACK', 'none')
    tool = BrowserUseTool()
    tool._settings = dict
    tool._emit = Mock()
    return tool, driver


@pytest.mark.parametrize('protocol', ['WS', 'CDP'])
async def test_obscura_endpoint_selection_and_redaction(runtime, monkeypatch, protocol):
    tool, driver = runtime
    connect = driver.chromium.connect if protocol == 'WS' else driver.chromium.connect_over_cdp
    endpoint = 'wss://browser.invalid/?token=fixture'
    monkeypatch.setenv('SHSCODE_OBSCURA_' + protocol, endpoint)
    await tool._ensure_browser()
    connect.assert_awaited_once_with(endpoint, timeout=60000)
    assert tool._provider == 'obscura'
    assert tool._emit.call_args.kwargs['transport'] == ('cdp' if protocol == 'CDP' else 'playwright-ws')
    await tool.cleanup()
    connect.side_effect = RuntimeError(endpoint)
    assert 'fixture' not in (await tool.execute('get_text')).error
    assert 'fixture' not in str(tool._emit.call_args_list)
    assert driver.stop.await_count == 2
    driver.chromium.launch.assert_not_called()


async def test_obscura_discovery_skips_workspace(runtime, monkeypatch, tmp_path):
    tool, driver = runtime
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    binary = workspace / ('obscura-browser.exe' if os.name == 'nt' else 'obscura-browser')
    binary.touch(mode=0o755)
    monkeypatch.setenv('PATH', f'.{os.pathsep}{workspace}')
    assert 'not found' in (await tool.execute('get_text')).error
    driver.chromium.launch.assert_not_called()
    installed = tmp_path / 'bin'
    installed.mkdir()
    binary = binary.rename(installed / binary.name)
    monkeypatch.setenv('PATH', str(installed))
    await tool._ensure_browser()
    assert driver.chromium.launch.call_args.kwargs['executable_path'] == str(binary)
    assert not tool._emit.call_args.kwargs['fallback']
    await tool.cleanup()


async def test_obscura_invalid_endpoint_and_failed_page_start(runtime, monkeypatch):
    tool, driver = runtime
    monkeypatch.setenv('SHSCODE_OBSCURA_CDP', 'ws://outside.invalid')
    assert 'Invalid' in (await tool.execute('get_text')).error
    driver.chromium.connect_over_cdp.assert_not_called()
    monkeypatch.setenv('SHSCODE_OBSCURA_CDP', 'ws://localhost:8000')
    monkeypatch.setenv('SHSCODE_BROWSER_FALLBACK', 'playwright')
    failed = AsyncMock()
    failed.new_page.side_effect = RuntimeError('unsupported browser context')
    driver.chromium.connect_over_cdp.return_value = failed
    await tool._ensure_browser()
    failed.close.assert_awaited_once()
    assert tool._provider == 'playwright'
    assert tool._emit.call_args.kwargs['reason'] == 'startup failed'
    await tool.cleanup()


async def test_latest_frame_only_ack_and_detach():
    pw = pytest.importorskip('playwright.async_api')
    session = SimpleNamespace(on=Mock(), remove_listener=Mock(), send=AsyncMock(), detach=AsyncMock())
    create = AsyncMock(return_value=session)
    tool = BrowserUseTool()
    tool._page = SimpleNamespace(context=SimpleNamespace(new_cdp_session=create), url='about:blank',
                                 is_closed=lambda: False, screenshot=AsyncMock(return_value=b'image'))
    frames = tool.live_frames()
    assert await anext(frames) is None
    receive = session.on.call_args.args[1]
    for index, data in enumerate(['one', 'two', 'three', 'x' * 400000]):
        await receive({'data': data, 'sessionId': index})
    assert (await anext(frames))['image'] == 'three'
    assert session.send.await_count == 5
    await frames.aclose()
    session.send.assert_awaited_with('Page.stopScreencast')
    session.detach.assert_awaited_once()
    create.side_effect = pw.Error('CDP not supported')
    frames = tool.live_frames()
    assert (await anext(frames))['stream'] == 'snapshot'
    await frames.aclose()


def test_untrusted_socket_cannot_resume(client, gui):
    with client.websocket_connect('/ws/chat/private', headers={'Origin': 'null'}) as socket:
        socket.receive_json()
        socket.send_json({'type': 'browser_frames', 'enabled': True})
        socket.send_json({'type': 'ping'})
        assert socket.receive_json()['type'] == 'pong'
        assert not gui.manager.frame_viewers('private')


def test_paused_preview_survives_reload_and_rejects_late_images(page):
    from playwright.sync_api import expect

    page.click('[data-panel=agent]')
    page.uncheck('#browser-live')
    page.reload()
    page.click('[data-panel=agent]')
    expect(page.locator('#ws-label')).to_have_text('WebSocket connected')
    expect(page.locator('#browser-live')).not_to_be_checked()
    assert 'frames=1' not in page.evaluate('ws.url')
    page.evaluate("handleEvent({type:'browser_screenshot', image:'late'})")
    expect(page.locator('#browser-image')).to_be_hidden()
    expect(page.locator('#browser-stream')).to_have_text('Paused')
    page.check('#browser-live')
    page.evaluate("handleEvent({type:'browser_frame', session_id:'previous', image:'late'})")
    expect(page.locator('#browser-image')).to_be_hidden()


@pytest.mark.parametrize('native', [False, pytest.param(True, marks=pytest.mark.skipif(
    not os.getenv('TEST_OBSCURA_EXECUTABLE'), reason='Set TEST_OBSCURA_EXECUTABLE for native CDP'))],
    ids=['chromium-fallback', 'obscura'])
def test_live_chromium_screencast_pause_resume_and_switch_tabs(page, monkeypatch, native):
    from playwright.sync_api import expect

    from app.agent.shscode import SHSCode

    switch, finish = threading.Event(), threading.Event()
    monkeypatch.setattr(BrowserUseTool, '_settings', lambda self: {})
    monkeypatch.setenv('SHSCODE_BROWSER_PROVIDER', 'obscura')
    monkeypatch.setenv('SHSCODE_BROWSER_FALLBACK', 'playwright')
    for name in ('OBSCURA_WS', 'OBSCURA_CDP', 'OBSCURA_EXECUTABLE', 'PLAYWRIGHT_WS'):
        monkeypatch.delenv('SHSCODE_' + name, raising=False)
    monkeypatch.setattr('app.tool.browser_use_tool._obscura_on_path', lambda: None)
    if native:
        monkeypatch.setenv('SHSCODE_BROWSER_FALLBACK', 'none')
        monkeypatch.setenv('SHSCODE_OBSCURA_EXECUTABLE', os.environ['TEST_OBSCURA_EXECUTABLE'])

    async def run(self, prompt):
        tool = self.tools.get('browser_use')
        try:
            await tool.execute('navigate', url='data:text/html,<body>one</body>')
            await tool._page.evaluate('''() => {
              let tick = 0;
              setInterval(() => document.body.style.background = `hsl(${tick++ * 5}, 90%, 60%)`, 50);
            }''')
            assert await asyncio.to_thread(switch.wait, 15)
            await tool.execute('new_tab', url='data:text/html,<body>second</body>')
            assert await asyncio.to_thread(finish.wait, 15)
            return 'done'
        finally:
            await self.cleanup()

    monkeypatch.setattr(SHSCode, 'run', run)
    page.click('[data-panel=agent]')
    expect(page.locator('#ws-label')).to_contain_text('WebSocket connected')
    page.evaluate('''() => {
      window.images = new Set();
      document.querySelector('#browser-image').onload = e => window.images.add(e.target.src);
    }''')
    page.fill('#chat-input', 'Local fixture')
    page.click('#agent-send-btn')
    try:
        expect(page.locator('#browser-runtime')).to_contain_text('obscura-cdp' if native else 'runtime not found')
        expect(page.locator('#browser-stream')).to_have_text('Screencast')
        page.wait_for_function('window.images.size >= 5')
        page.click('#browser-expand')
        dialog = page.get_by_role('dialog', name='Browser preview')
        expect(dialog.locator('#browser-image')).to_be_visible()
        before = page.evaluate('window.images.size')
        page.wait_for_function('size => window.images.size > size', arg=before)
        page.uncheck('#browser-live')
        expect(page.locator('#browser-stream')).to_have_text('Paused')
        expect(page.locator('#browser-state')).to_have_text('last frame')
        frozen = page.get_attribute('#browser-image', 'src')
        page.keyboard.press('Escape')
        expect(dialog).not_to_be_visible()
        expect(page.locator('#browser-expand')).to_be_focused()
        switch.set()
        expect(page.locator('#browser-url')).to_contain_text('second')
        assert page.get_attribute('#browser-image', 'src') == frozen
        page.check('#browser-live')
        expect(page.locator('#browser-stream')).to_have_text('Screencast')
        expect(page.locator('#browser-url')).to_contain_text('second')
    finally:
        switch.set()
        finish.set()
    expect(page.locator('#browser-state')).to_have_text('closed')
