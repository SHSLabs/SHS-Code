"""Check tool results and cancellation using real child processes."""
import asyncio
import json
import os
import shlex
import shutil
import sys

import pytest

from app.tool.bash import Bash
from app.tool.node_execute import NodeExecute
from app.tool.python_execute import PythonExecute


@pytest.mark.skipif(os.name != 'posix', reason='POSIX process groups')
@pytest.mark.parametrize('cancel', [False, True], ids=['timeout', 'cancel'])
@pytest.mark.parametrize('tool_type', [Bash, PythonExecute, NodeExecute])
async def test_interrupt_stops_descendant(tool_type, cancel):
    if tool_type is NodeExecute and not shutil.which('node'):
        pytest.skip('Node.js unavailable')
    # The child's connection lets us observe its lifetime independently of
    # the tool wrapper, and release it even if the tool fails to stop it.
    connected = asyncio.Queue()
    server = await asyncio.start_server(
        lambda r, w: connected.put_nowait((r, w)), '127.0.0.1', 0)
    async with server:
        port = server.sockets[0].getsockname()[1]
        child = [sys.executable, '-c',
                 f"import socket; socket.create_connection(('127.0.0.1', {port}), 12).recv(1)"]
        if tool_type is Bash:
            command = shlex.join(child)
        elif tool_type is PythonExecute:
            command = f'import subprocess; subprocess.run({child!r})'
        else:
            command = ("require('child_process').spawn("
                       f"{json.dumps(child[0])}, {json.dumps(child[1:])}, {{stdio:'inherit'}})")
        tool = tool_type()
        task = asyncio.create_task(tool.execute(command, timeout=10 if cancel else 2))
        writer = None
        try:
            reader, writer = await asyncio.wait_for(connected.get(), 5)
            if cancel:
                task.cancel()
            done, _ = await asyncio.wait({task}, timeout=4)
            assert done, 'tool is stuck waiting on an inherited pipe'
            if cancel:
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                assert (await task).error
            assert await asyncio.wait_for(reader.read(), 1) == b''
            if tool_type is Bash:
                assert (await tool.execute('echo fresh', timeout=2)).output == 'fresh'
        finally:
            if writer:
                writer.close()
                await writer.wait_closed()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await tool.cleanup()


async def test_python_large_result():
    result = await PythonExecute().execute("print('a' * 150000)", timeout=3)
    assert not result.error
    assert result.output == 'a' * 150000


async def test_python_stderr_is_not_an_exit_status():
    tool = PythonExecute()
    result = await tool.execute("import sys; print('notice', file=sys.stderr); print(42)")
    assert not result.error
    assert '42' in result.output and 'notice' in result.output
    failed = await tool.execute("print('partial'); raise SystemExit(27)")
    assert failed.output == 'partial' and '27' in failed.error


async def test_python_captures_subprocess_output(capfd):
    result = await PythonExecute().execute(
        '''import subprocess, sys
subprocess.run([sys.executable, '-c', 'print("nested")'], check=True)''')
    assert not result.error and result.output == 'nested'
    assert 'nested' not in capfd.readouterr().out


@pytest.fixture
async def shell():
    if os.name != 'posix':
        pytest.skip('POSIX shell commands')
    tool = Bash()
    try:
        yield tool
    finally:
        await tool.cleanup()


@pytest.mark.parametrize('command, status', [
    ('printf sample', 0), ('printf sample; false', 1), ('printf sample; exit 27', 27),
])
async def test_shell_no_final_newline(shell, command, status):
    result = await shell.execute(command, timeout=3)
    if status:
        assert result.error and f'code {status}' in result.error
    else:
        assert not result.error
    assert result.output == 'sample'
    assert (await shell.execute('echo next', timeout=3)).output == 'next'


async def test_shell_literal_markers(shell):
    text = '__SHS_EXIT__:17\n__MC_DONE_9742__\nlast'
    result = await shell.execute(f'echo {shlex.quote(text)}', timeout=3)
    assert not result.error and result.output == text
    assert (await shell.execute('echo next', timeout=3)).output == 'next'


async def test_shell_large_line(shell):
    result = await shell.execute("printf '%090000d' 0", timeout=3)
    assert not result.error
    assert result.output == '0' * 90000


async def test_shell_state_across_calls(shell, tmp_path):
    path = tmp_path / "agent's workspace"
    path.mkdir()
    result = await shell.execute(f'cd {shlex.quote(str(path))} && export SHS_PROBE=hello', timeout=3)
    assert not result.error
    result = await shell.execute('pwd; echo "$SHS_PROBE"', timeout=3)
    assert result.output == f'{path}\nhello'


async def test_shell_stdin_is_separate_from_control(shell):
    result = await shell.execute('cat; echo done', timeout=2)
    assert not result.error and result.output == 'done'
    result = await shell.execute("cat <<'TEXT'\nhello 'world'\nTEXT", timeout=2)
    assert result.output == "hello 'world'"


async def test_shell_unclosed_quote_returns_error(shell):
    result = await shell.execute("echo 'missing quote", timeout=2)
    assert result.error and 'Deadline' not in result.error
    assert (await shell.execute('echo next', timeout=2)).output == 'next'


async def test_shell_trace_keeps_diagnostics_without_control_text(shell):
    result = await shell.execute('set -x; echo diagnostic >&2', timeout=2)
    assert not result.error and 'diagnostic' in result.output
    assert '__SHS_' not in result.output
