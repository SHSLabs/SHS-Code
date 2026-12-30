import asyncio
import os
import threading
from pathlib import Path

import pytest
from starlette.websockets import WebSocketDisconnect

from tests import test_gui_slice8 as fixtures

gui = fixtures.gui
client = fixtures.client
page = fixtures.page
TERMINAL = '/ws/terminal/pty'
PIPELINE = '/ws/multi-agent/run'
KEY = {'X-API-Key': 'fixture-key'}


@pytest.mark.parametrize('path', [TERMINAL, PIPELINE])
def test_socket_access(path, gui, client, monkeypatch):
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(path):
        pytest.fail('Non-loopback client without configured authentication')
    monkeypatch.setattr(gui, '_API_KEY', 'fixture-key')
    for headers in [{}, {'X-API-Key': 'wrong'}, {**KEY, 'Origin': 'null'}]:
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(path, headers=headers):
            pytest.fail('Untrusted socket accepted')
    with client.websocket_connect(path, headers=KEY) as ws:
        ws.send_json({'cwd': '../'})
        assert ws.receive_json()['type'] == 'error'


@pytest.mark.skipif(os.name != 'posix', reason='POSIX PTY')
def test_terminal_frames(client, gui, monkeypatch):
    monkeypatch.setattr(gui, '_API_KEY', 'fixture-key')
    for frame in [{'cwd': fixtures.REPORT}, {'rows': 0}, {'cols': 1001}]:
        with client.websocket_connect(TERMINAL, headers=KEY) as ws:
            ws.send_json(frame)
            assert ws.receive_json()['type'] == 'error'
    with client.websocket_connect(TERMINAL, headers=KEY) as ws:
        ws.send_json({'cwd': 'alpha'})
        assert ws.receive_json()['type'] == 'ready'
        ws.send_json({'type': 'resize', 'rows': 37, 'cols': 95})
        ws.send_json({'type': 'input', 'data': 'test -t 0 && stty size; pwd; exit 7\n'})
        output = ''
        while (frame := ws.receive_json())['type'] == 'output':
            output += frame['data']
        assert frame == {'type': 'exit', 'returncode': 7}
        assert '37 95' in output and str(Path('alpha').resolve()) in output


@pytest.mark.skipif(os.name != 'posix', reason='POSIX PTY')
def test_shell_reaped_on_disconnect(client, gui, monkeypatch):
    monkeypatch.setattr(gui, '_API_KEY', 'fixture-key')
    spawn = asyncio.create_subprocess_exec
    reaped = threading.Event()

    async def track_shell(*args, **kwargs):
        proc = await spawn(*args, **kwargs)
        wait = proc.wait

        async def wait_for_exit():
            code = await wait()
            reaped.set()
            return code

        proc.wait = wait_for_exit
        return proc

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', track_shell)
    with client.websocket_connect(TERMINAL, headers=KEY) as ws:
        ws.send_json({})
        assert ws.receive_json()['type'] == 'ready'
    assert reaped.wait(3)


@pytest.mark.skipif(os.name != 'posix', reason='POSIX PTY')
def test_persistent_shell(page):
    from playwright.sync_api import expect

    def send(line):
        page.fill('#term-input', line)
        page.press('#term-input', 'Enter')

    page.keyboard.press('Control+`')
    out = page.locator('#term-out')
    state = page.locator('#term-state')
    page.fill('#term-cwd', '../')
    page.click('#term-connect')
    expect(state).to_contain_text('workspace')
    page.fill('#term-cwd', 'alpha')
    send('cd artifacts && export LABEL=fixture')
    expect(state).to_have_text('Connected')
    page.click('[data-panel=workspace]')
    page.keyboard.press('Control+`')
    send('printf "%s:%s\\n" "$LABEL" "$PWD"; sleep 30')
    expect(out).to_contain_text(f"fixture:{Path('alpha/artifacts').resolve()}")
    page.click('#term-interrupt')
    send('echo "${LABEL}_resumed"')
    expect(out).to_contain_text('fixture_resumed')
    send('exit 8')
    expect(state).to_have_text('Shell exit 8')
    page.click('#term-connect')
    expect(state).to_have_text('Connected')
    send('echo "new:${LABEL:-empty}"')
    expect(out).to_contain_text('new:empty')
    page.click('#term-connect')
    page.select_option('#term-mode', 'exec')
    send('exit 4')
    expect(state).to_have_text('exit 4')


def test_stream_failure_and_skips(client, gui, monkeypatch):
    from app.agent.roles.engineer import EngineerRole

    async def fail(self, goal):
        raise RuntimeError('failed check')

    monkeypatch.setattr(EngineerRole, 'run', fail)
    monkeypatch.setattr(gui, '_API_KEY', 'fixture-key')
    with client.websocket_connect(PIPELINE, headers=KEY) as ws:
        ws.send_json({'goal': 'Check', 'roles': ['engineer', 'qa'], 'mode': 'plan'})
        events = [ws.receive_json() for _ in range(4)]
        assert [e['status'] for e in events[:-1]] == ['running', 'error', 'skipped']
        assert 'failed check' in events[1]['output']
        assert events[2]['role_name'] == 'qa'
        assert events[-1]['pipeline']['verdict'] == 'error'


def test_live_pipeline_and_debug_draft(page, monkeypatch):
    from playwright.sync_api import expect

    from app.agent.roles.base_role import BaseRole

    release = threading.Event()

    async def run(self, goal):
        if self.role_name == 'qa':
            assert await asyncio.to_thread(release.wait, 12)
            return 'Missing test <b>case</b>\nVerdict: REWORK REQUIRED'
        return f'Result from {self.role_name}'

    monkeypatch.setattr(BaseRole, 'run', run)
    page.click('[data-panel=team103]')
    page.fill('#pipeline-goal', 'Test the change')
    page.click('#pipeline-run')
    try:
        expect(page.locator('#pipeline-review')).to_contain_text('running')
        expect(page.locator('#pipeline-plan')).to_contain_text('Result from architect')
        expect(page.locator('#pipeline-diagnostics')).to_contain_text('Result from engineer')
        expect(page.locator('#pipeline-run')).to_be_disabled()
    finally:
        release.set()
    expect(page.locator('#pipeline-status')).to_contain_text('rework')
    expect(page.locator('#pipeline-issues')).to_contain_text('QA requested rework')
    expect(page.locator('#pipeline-review pre')).to_contain_text('<b>case</b>')
    expect(page.locator('#pipeline-review b')).to_have_count(0)
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.locator('#content').evaluate('e => e.scrollWidth <= e.clientWidth')
    page.click('#pipeline-debug')
    expect(page.locator('#agent-mode')).to_have_value('plan')
    assert 'Missing test' in page.input_value('#chat-input')
    assert 'Result from architect' in page.input_value('#chat-input')


@pytest.mark.parametrize('disconnect', [False, True])
def test_pipeline_stop(page, monkeypatch, disconnect):
    from playwright.sync_api import expect

    from app.agent.roles.product_manager import ProductManagerRole

    stopped = threading.Event()

    async def wait(self, goal):
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(ProductManagerRole, 'run', wait)
    page.click('[data-panel=team103]')
    page.fill('#pipeline-goal', 'Cancel this run')
    page.click('#pipeline-run')
    expect(page.locator('#pipeline-plan')).to_contain_text('running')
    if disconnect:
        page.reload()
    else:
        page.click('#pipeline-stop')
        expect(page.locator('#pipeline-status')).to_have_text('Cancelled')
        expect(page.locator('#pipeline-run')).to_be_enabled()
        expect(page.locator('#pipeline-plan')).to_contain_text('interrupted')
    assert stopped.wait(3)
