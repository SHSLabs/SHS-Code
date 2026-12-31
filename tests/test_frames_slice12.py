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


@pytest.mark.parametrize('kind', ['browser_frame', 'browser_screenshot'])
async def test_visual_payloads_only_reach_subscribed_session(kind):
    from app.server.main import ConnectionManager

    manager = ConnectionManager()
    viewer, paused, other = [SimpleNamespace(state=SimpleNamespace(live_frames=enabled), send_text=AsyncMock())
                             for enabled in (True, False, True)]
    manager.active = {'one': [viewer, paused], 'two': [other]}
    await manager.send('one', {'type': kind, 'image': 'sample'})
    viewer.send_text.assert_awaited_once()
    paused.send_text.assert_not_awaited()
    other.send_text.assert_not_awaited()
    await manager.send('one', {'type': 'browser_click'})
    paused.send_text.assert_awaited_once()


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


def test_canvas_viewer_scope_and_sync(client, gui, monkeypatch):
    from starlette.websockets import WebSocketDisconnect

    from app.canvas import CanvasServer, CanvasTool, text_component

    server = CanvasServer()
    monkeypatch.setattr('app.canvas.tool._global_canvas_server', server)
    monkeypatch.setattr(gui, '_API_KEY', 'fixture')
    key = {'X-API-Key': 'fixture'}
    path = '/ws/canvas/active'
    for headers in ({}, {**key, 'Origin': 'null'}):
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(path, headers=headers):
            pytest.fail('Unexpected viewer')
    tool = CanvasTool(session_id='active')
    note = text_component('note', 'session content')
    assert asyncio.run(tool.execute(components=[note], session_id='other')).error
    assert asyncio.run(tool.execute(components=[note])).success
    with client.websocket_connect('/ws/canvas/other', headers=key) as ws:
        assert ws.receive_json()['components'] == []
    with client.websocket_connect(path, headers=key) as ws:
        assert ws.receive_json()['components'] == [note]
        ws.send_text('invalid')
        assert ws.receive_json()['message_type'] == 'error'
        ws.send_json({'message_type': 'sync'})
        assert ws.receive_json()['components'] == [note]
    assert not server._connections


def test_live_canvas_from_server_turn(page, monkeypatch):
    from playwright.sync_api import expect

    from app.canvas import CanvasServer, text_component
    from app.llm.llm import LLM
    from app.schema import Function, Message, ToolCall

    monkeypatch.setattr('app.canvas.tool._global_canvas_server', CanvasServer())
    actions = iter([
        {'action': 'render', 'components': [text_component('note', 'First draft')]},
        {'action': 'render', 'components': [text_component('note', '**Final** <b>literal</b>', markdown=True)]},
        {'action': 'clear'},
    ])

    async def reply(self, messages, tools, **kwargs):
        tool = next((m for m in reversed(messages) if m.role.value == 'tool'), None)
        if tool:
            return Message.assistant(tool.content)
        assert any(t['function']['name'] == 'canvas' for t in tools)
        call = Function(name='canvas', arguments=json.dumps(next(actions)))
        return Message.assistant(tool_calls=[ToolCall(id=f'preview-{len(messages)}', function=call)])

    monkeypatch.setattr(LLM, 'ask_tool', reply)

    base = page.url.removesuffix('/gui')

    def run(**params):
        result = page.request.post(base + '/run/sync', data={'prompt': 'Update the live canvas', **params}).json()
        assert 'Canvas' in result['output'], result
        return result['session_id']

    sid = run()
    page.goto(base + '/canvas?session=' + sid)
    expect(page.locator('#status')).to_contain_text('Live')
    note = page.locator('#comp-note .text-content')
    expect(note).to_have_text('First draft')
    run(session_id=sid)
    expect(note).to_have_text('Final <b>literal</b>')
    expect(note.locator('strong')).to_have_text('Final')
    expect(note.locator('b')).to_have_count(0)
    page.reload()
    expect(note).to_have_text('Final <b>literal</b>')
    run(session_id=sid)
    expect(page.locator('#empty-state')).to_be_visible()
    expect(note).to_have_count(0)
