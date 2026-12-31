import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.tool.browser_use_tool import BrowserUseTool
from tests import test_gui_slice8 as fixtures

gui = fixtures.gui
client = fixtures.client
page = fixtures.page


async def test_skip_invalid_frames():
    tool = BrowserUseTool()
    pw = pytest.importorskip('playwright.async_api')
    capture = AsyncMock(side_effect=[pw.Error('navigation'), b'x' * 262145, b'jpeg'])
    tool._page = SimpleNamespace(screenshot=capture, is_closed=lambda: False, url='about:blank')
    assert await tool.live_frame() is None
    assert await tool.live_frame() is None
    assert (await tool.live_frame())['image'] == 'anBlZw=='
    tool._page.is_closed = lambda: True
    assert await tool.live_frame() is None
    assert capture.await_count == 3


def test_frame_subscription_requires_trusted_peer(client, gui, monkeypatch):
    path = '/ws/chat/test-frames'
    with client.websocket_connect(path + '?frames=1'):
        assert not gui.manager.frame_viewers('test-frames')
    monkeypatch.setattr(gui, '_API_KEY', 'test')
    key = {'X-API-Key': 'test'}
    with client.websocket_connect(path, headers=key), client.websocket_connect(
        path + '?frames=1', headers={**key, 'Origin': 'null'}
    ):
        assert not gui.manager.frame_viewers('test-frames')
        with client.websocket_connect(path + '?frames=1', headers=key):
            assert len(gui.manager.frame_viewers('test-frames')) == 1
        assert not gui.manager.frame_viewers('test-frames')


async def test_slow_viewer_cancellation_and_isolation(monkeypatch):
    from app.server import main
    from app.tool.base import ToolCollection

    tool = BrowserUseTool('active')
    tool.live_frame = AsyncMock(return_value={'image': 'fixture'})
    sending = asyncio.Event()
    frames = []

    async def slow(payload):
        frame = json.loads(payload)
        if frame['type'] == 'browser_frame':
            frames.append(frame)
            sending.set()
            await asyncio.Event().wait()

    async def run(prompt):
        tool._emit('browser_action', action='click')
        tool._emit('browser_action', action='scroll')
        await asyncio.Event().wait()

    def viewer(enabled, send):
        return SimpleNamespace(state=SimpleNamespace(live_frames=enabled), send_text=send)

    agent = SimpleNamespace(tools=ToolCollection(tool), step=AsyncMock(), run=run, _step_count=0)
    observer = AsyncMock()
    monkeypatch.setattr(main.manager, 'active', {
        'active': [viewer(False, observer), viewer(True, slow)], 'other': [viewer(True, observer)]})
    stream = main.StreamingSHSCode(session_id='active')
    task = asyncio.create_task(stream.run('test', agent=agent))
    try:
        await asyncio.wait_for(sending.wait(), 3)
        await asyncio.sleep(0.6)
        assert len(frames) == tool.live_frame.await_count == 1
        assert frames[0]['session_id'] == 'active'
        assert all(json.loads(call.args[0])['type'] != 'browser_frame' for call in observer.await_args_list)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert stream._frames.done()


def test_live_chromium_viewport(page, monkeypatch):
    from playwright.sync_api import expect

    from app.agent.shscode import SHSCode

    change, finish = threading.Event(), threading.Event()
    monkeypatch.setattr(BrowserUseTool, '_settings', lambda self: {})
    monkeypatch.setenv('SHSCODE_BROWSER_PROVIDER', 'playwright')
    monkeypatch.delenv('SHSCODE_PLAYWRIGHT_WS', raising=False)

    async def run(self, prompt):
        tool = self.tools.get('browser_use')
        try:
            await tool.execute('navigate', url='data:text/html,<body bgcolor=red>')
            assert await asyncio.to_thread(change.wait, 12)
            await tool._page.evaluate("document.body.style.background = 'blue'")
            assert await asyncio.to_thread(finish.wait, 12)
            return 'finished'
        finally:
            await self.cleanup()

    monkeypatch.setattr(SHSCode, 'run', run)
    page.click('[data-panel=agent]')
    expect(page.locator('#ws-label')).to_contain_text('WebSocket connected')
    page.fill('#chat-input', 'Local fixture')
    page.click('#agent-send-btn')
    try:
        for channel in (0, 2):
            page.wait_for_function('''channel => {
                const img = document.querySelector('#browser-image');
                if (!img.complete || !img.naturalWidth) return false;
                const ctx = document.createElement('canvas').getContext('2d');
                ctx.drawImage(img, 0, 0);
                const pixel = ctx.getImageData(0, 0, 1, 1).data;
                return pixel[channel] > 240 && pixel[2-channel] < 10;
            }''', arg=channel)
            change.set()
        expect(page.locator('#browser-state')).to_have_text('live')
        expect(page.locator('#activity-feed')).not_to_contain_text('screenshot updated')
    finally:
        change.set()
        finish.set()
    expect(page.locator('#browser-state')).to_have_text('closed')
