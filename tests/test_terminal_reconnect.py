import os
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from starlette.websockets import WebSocketDisconnect

from app.server import terminal
from tests import test_gui_slice9 as fixtures

gui = fixtures.gui
client = fixtures.client
page = fixtures.page
TERMINAL = fixtures.TERMINAL
KEY = fixtures.KEY
posix = pytest.mark.skipif(os.name != 'posix', reason='POSIX PTY')


async def test_winpty_adapter(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, 'winpty', None)
    pty = terminal._WindowsPty()
    with pytest.raises(ValueError, match='windows-pty'):
        await pty.start(tmp_path, (24, 80))
    proc = Mock()
    proc.read.side_effect = ['', 'hello λ', EOFError()]
    proc.wait.return_value = 9
    spawn = Mock(return_value=proc)
    monkeypatch.setitem(sys.modules, 'winpty', SimpleNamespace(PtyProcess=SimpleNamespace(spawn=spawn)))
    monkeypatch.setenv('COMSPEC', 'cmd.exe')
    await pty.start(tmp_path, (24, 80))
    spawn.assert_called_once_with(['cmd.exe', '/d'], cwd=str(tmp_path), dimensions=(24, 80))
    pty.resize((37, 95))
    proc.setwinsize.assert_called_once_with(37, 95)
    await pty.write('echo hi\n')
    proc.write.assert_called_once_with('echo hi\r')
    await pty.write('\x03')
    proc.write.assert_called_with('\x03')
    assert [data async for data in pty.output()] == ['hello λ']
    assert await pty.wait() == 9
    await pty.close()
    proc.close.assert_called_once_with(force=True)


@posix
def test_resume_authorization_cursor_and_exit(client, gui, monkeypatch):
    monkeypatch.setattr(gui, '_API_KEY', 'fixture-key')
    with client.websocket_connect(TERMINAL, headers=KEY) as ws:
        ws.send_json({'persist': True, 'cwd': 'alpha'})
        token = ws.receive_json()['resume']
        with client.websocket_connect(TERMINAL, headers=KEY) as other:
            other.send_json({'resume': token})
            assert other.receive_json()['type'] == 'busy'
        ws.send_json({'type': 'input', 'data': 'export VALUE=original; echo "before-$VALUE"\n'})
        output = ''
        while 'before-original' not in output:
            frame = ws.receive_json()
            output += frame['data']
        cursor = frame['seq']
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(TERMINAL):
        pytest.fail('Unauthorized resume accepted')
    for request in [{'resume': 'bad'}, {'resume': token, 'after': -1}]:
        with client.websocket_connect(TERMINAL, headers=KEY) as ws:
            ws.send_json(request)
            assert ws.receive_json()['type'] == 'error'
    with client.websocket_connect(TERMINAL, headers=KEY) as ws:
        ws.send_json({'resume': token, 'after': cursor, 'rows': 40, 'cols': 85})
        assert ws.receive_json()['resume'] == token
        ws.send_json({'type': 'input', 'data': 'echo "after-$VALUE"; stty size; exit 3\n'})
        output = ''
        while (frame := ws.receive_json())['type'] == 'output':
            assert frame['seq'] > cursor
            cursor = frame['seq']
            output += frame['data']
        assert frame == {'type': 'exit', 'returncode': 3}
        assert 'before-original' not in output and 'after-original' in output and '40 85' in output
    assert not gui.app.state.terminals


@posix
@pytest.mark.parametrize('explicit', [True, False])
def test_remove_shell_on_close_or_expiry(client, gui, monkeypatch, explicit):
    monkeypatch.setattr(gui, '_API_KEY', 'fixture-key')
    monkeypatch.setattr(terminal, 'DETACH_SECONDS', 120 if explicit else 0.1)
    reaped = threading.Event()
    close = terminal._PosixPty.close

    async def tracked(pty):
        await close(pty)
        reaped.set()

    monkeypatch.setattr(terminal._PosixPty, 'close', tracked)
    with client.websocket_connect(TERMINAL, headers=KEY) as ws:
        ws.send_json({'persist': True})
        token = ws.receive_json()['resume']
        if explicit:
            ws.send_json({'type': 'close'})
            with pytest.raises(WebSocketDisconnect):
                while True:
                    assert ws.receive_json()['type'] == 'output'
    assert reaped.wait(3)
    with client.websocket_connect(TERMINAL, headers=KEY) as ws:
        ws.send_json({'resume': token})
        assert ws.receive_json()['type'] == 'error'


async def test_bounded_replay(monkeypatch):
    from unittest.mock import AsyncMock

    async def output():
        for data in ('abc', 'def', 'ghi'):
            yield data

    monkeypatch.setattr(terminal, 'MAX_REPLAY_CHARS', 6)
    pty = SimpleNamespace(output=output, wait=AsyncMock(return_value=5), close=AsyncMock())
    session = terminal._Session(pty)
    await session.reader
    ws = AsyncMock()
    assert await session.send(ws, 0) == 5
    ws.send_json.assert_awaited_once_with({'type': 'output', 'data': 'defghi', 'seq': 3, 'truncated': True})
    await session.close()
    pty.close.assert_awaited_once()


@posix
def test_capacity_and_shutdown(client, gui, monkeypatch):
    monkeypatch.setattr(gui, '_API_KEY', 'fixture-key')
    monkeypatch.setattr(terminal, 'MAX_SESSIONS', 1)
    with client.websocket_connect(TERMINAL, headers=KEY) as ws:
        ws.send_json({'persist': True})
        token = ws.receive_json()['resume']
    with client.websocket_connect(TERMINAL, headers=KEY) as ws:
        ws.send_json({'persist': True})
        assert 'limit' in ws.receive_json()['message']
    sessions = gui.app.state.terminals
    process = sessions[token].pty.proc
    client.portal.call(terminal.shutdown_terminals, sessions)
    assert not sessions and process.returncode is not None


@posix
def test_browser_reconnect_reload_and_close(page):
    from playwright.sync_api import expect

    page.keyboard.press('Control+`')
    page.check('#term-persist')
    page.fill('#term-cwd', 'alpha')
    page.fill('#term-input', 'export LABEL=one; echo "start-$LABEL"')
    page.press('#term-input', 'Enter')
    out = page.locator('#term-out')
    state = page.locator('#term-state')
    expect(out).to_contain_text('start-one')
    page.evaluate('window.firstShell = shell; shell.close()')
    page.wait_for_function('shell !== window.firstShell && shell?.ready')
    page.fill('#term-input', 'echo "next-$LABEL"')
    page.press('#term-input', 'Enter')
    expect(out).to_contain_text('next-one')
    assert out.text_content().count('start-one') == 1
    page.reload()
    page.keyboard.press('Control+`')
    expect(state).to_have_text('Connected')
    expect(out).to_contain_text('next-one')
    expect(page.locator('#term-cwd')).to_have_value('alpha')
    page.fill('#term-input', 'echo "last-$LABEL"')
    page.press('#term-input', 'Enter')
    expect(out).to_contain_text('last-one')
    page.click('#term-connect')
    expect(state).to_have_text('Closed')
    assert page.evaluate('sessionStorage.getItem(shellKey)') is None
