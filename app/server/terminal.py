import asyncio
import codecs
import errno
import os
import signal
from contextlib import suppress
from pathlib import Path

from anyio import CancelScope
from fastapi import WebSocket


async def _readable(fd: int):
    loop = asyncio.get_running_loop()
    ready = asyncio.Event()
    loop.add_reader(fd, ready.set)
    try:
        await ready.wait()
    finally:
        loop.remove_reader(fd)


async def _output(ws: WebSocket, master: int):
    decoder = codecs.getincrementaldecoder('utf-8')('replace')
    while True:
        await _readable(master)
        try:
            chunk = os.read(master, 16384)
        except OSError as exc:
            if exc.errno != errno.EIO:  # Linux reports slave hangup as EIO.
                raise
            chunk = b''
        data = decoder.decode(chunk, final=not chunk)
        if data:
            await ws.send_json({'type': 'output', 'data': data})
        if not chunk:
            return


def _resize(fd: int, frame: dict):
    import termios
    rows, cols = frame.get('rows', 24), frame.get('cols', 80)
    if not all(type(n) is int and 1 <= n <= 1000 for n in (rows, cols)):
        raise ValueError('Invalid terminal size.')
    termios.tcsetwinsize(fd, (rows, cols))


async def _input(ws: WebSocket, master: int):
    while True:
        frame = await ws.receive_json()
        if not isinstance(frame, dict):
            raise TypeError('Expected a terminal event.')
        kind = frame.get('type')
        if kind == 'close':
            return
        if kind == 'resize':
            _resize(master, frame)
            continue
        data = frame.get('data')
        if kind != 'input' or not isinstance(data, str) or len(data) > 16384:
            raise ValueError('Expected up to 16384 characters of terminal input.')
        buf = data.encode()
        while buf:
            try:
                buf = buf[os.write(master, buf):]
            except BlockingIOError:
                raise ValueError('Terminal input buffer full.') from None


async def run_terminal(ws: WebSocket, cwd: Path, frame: dict):
    if os.name != 'posix' or not hasattr(os, 'openpty'):
        raise ValueError('PTY unavailable on this server. Use One command.')
    master, slave = os.openpty()
    try:
        try:
            os.set_blocking(master, False)
            _resize(master, frame)
            # Reopen the slave after setsid to acquire a controlling terminal without preexec_fn.
            proc = await asyncio.create_subprocess_exec(
                '/bin/sh', '-c', 'exec /bin/sh -i < "$1"', 'sh', os.ttyname(slave),
                cwd=cwd, start_new_session=True, stdin=slave, stdout=slave, stderr=slave,
                env={**os.environ, 'TERM': 'dumb', 'PS1': '$ ', 'ENV': ''})
        finally:
            os.close(slave)
    except BaseException:
        os.close(master)
        raise

    tasks = set()
    try:
        await ws.send_json({'type': 'ready'})
        output = asyncio.create_task(_output(ws, master))
        tasks = {output, asyncio.create_task(_input(ws, master))}
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
        if output in done:
            await ws.send_json({'type': 'exit', 'returncode': await proc.wait()})
    finally:
        # ASGI can cancel the connection while we are still reaping its shell.
        with CancelScope(shield=True):
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if proc.returncode is None:
                with suppress(OSError):
                    foreground = os.tcgetpgrp(master)
                    if foreground > 0 and foreground != proc.pid:
                        os.killpg(foreground, signal.SIGHUP)
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGHUP)
            os.close(master)
            try:
                await asyncio.wait_for(proc.wait(), 1)
            except TimeoutError:
                proc.kill()
                await proc.wait()
