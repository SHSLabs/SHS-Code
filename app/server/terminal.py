import asyncio
import codecs
import errno
import os
import secrets
import signal
from collections import deque
from contextlib import suppress
from pathlib import Path

from anyio import CancelScope
from fastapi import WebSocket

DETACH_SECONDS = 120
MAX_SESSIONS = 8
MAX_REPLAY_CHARS = 262144


def _size(frame: dict):
    rows, cols = frame.get('rows', 24), frame.get('cols', 80)
    if not all(type(n) is int and 1 <= n <= 1000 for n in (rows, cols)):
        raise ValueError('Invalid terminal size.')
    return rows, cols


class _PosixPty:
    async def start(self, cwd, size):
        self.decoder = codecs.getincrementaldecoder('utf-8')('replace')
        self.master, slave = os.openpty()
        try:
            os.set_blocking(self.master, False)
            self.resize(size)
            # Reopen the slave after setsid to acquire a controlling terminal without preexec_fn.
            self.proc = await asyncio.create_subprocess_exec(
                '/bin/sh', '-c', 'exec /bin/sh -i < "$1"', 'sh', os.ttyname(slave),
                cwd=cwd, start_new_session=True, stdin=slave, stdout=slave, stderr=slave,
                env={**os.environ, 'TERM': 'dumb', 'PS1': '$ ', 'ENV': ''})
        except BaseException:
            os.close(self.master)
            raise
        finally:
            os.close(slave)

    def resize(self, size):
        import termios
        termios.tcsetwinsize(self.master, size)

    async def write(self, data):
        buf = data.encode()
        while buf:
            try:
                buf = buf[os.write(self.master, buf):]
            except BlockingIOError:
                raise ValueError('Terminal input buffer full.') from None

    async def output(self):
        loop = asyncio.get_running_loop()
        ready = asyncio.Event()
        loop.add_reader(self.master, ready.set)
        try:
            while True:
                await ready.wait()
                ready.clear()
                try:
                    chunk = os.read(self.master, 16384)
                except BlockingIOError:
                    continue
                except OSError as exc:
                    if exc.errno != errno.EIO:  # Linux reports slave hangup as EIO.
                        raise
                    chunk = b''
                data = self.decoder.decode(chunk, final=not chunk)
                if data:
                    yield data
                if not chunk:
                    return
        finally:
            loop.remove_reader(self.master)

    async def wait(self):
        return await self.proc.wait()

    async def close(self):
        if self.proc.returncode is None:
            with suppress(OSError):
                foreground = os.tcgetpgrp(self.master)
                if foreground > 0 and foreground != self.proc.pid:
                    os.killpg(foreground, signal.SIGHUP)
            with suppress(ProcessLookupError):
                os.killpg(self.proc.pid, signal.SIGHUP)
        os.close(self.master)
        try:
            await asyncio.wait_for(self.proc.wait(), 1)
        except TimeoutError:
            self.proc.kill()
            await self.proc.wait()


class _WindowsPty:
    async def start(self, cwd, size):
        try:
            from winpty import PtyProcess
        except ImportError:
            raise ValueError('Windows PTY needs pywinpty. Install shscode[windows-pty] or use One command.') from None
        try:
            self.proc = await asyncio.to_thread(
                PtyProcess.spawn, [os.environ.get('COMSPEC', 'cmd.exe'), '/d'], cwd=str(cwd), dimensions=size)
        except Exception as exc:
            raise ValueError(f'Windows PTY unavailable: {exc}. Use One command.') from exc

    def resize(self, size):
        self.proc.setwinsize(*size)

    async def write(self, data):
        try:
            await asyncio.to_thread(self.proc.write, data.replace('\r\n', '\r').replace('\n', '\r'))
        except EOFError:
            raise ValueError('The Windows shell has exited.') from None

    async def output(self):
        while True:
            try:
                data = await asyncio.to_thread(self.proc.read, 16384)
            except EOFError:
                return
            if data:
                yield data

    async def wait(self):
        return await asyncio.to_thread(self.proc.wait)

    async def close(self):
        await asyncio.to_thread(self.proc.close, force=True)


async def _input(ws, pty):
    while True:
        frame = await ws.receive_json()
        if not isinstance(frame, dict):
            raise TypeError('Expected a terminal event.')
        kind = frame.get('type')
        if kind == 'close':
            return
        if kind == 'resize':
            pty.resize(_size(frame))
            continue
        data = frame.get('data')
        if kind != 'input' or not isinstance(data, str) or len(data) > 16384:
            raise ValueError('Expected up to 16384 characters of terminal input.')
        await pty.write(data)


class _Session:
    def __init__(self, pty):
        self.pty = pty
        self.expiry = None
        self.history = deque()
        self.chars = self.seq = 0
        self.changed = asyncio.Event()
        self.reader = asyncio.create_task(self._capture())

    async def _capture(self):
        try:
            async for data in self.pty.output():
                self.seq += 1
                self.history.append((self.seq, data))
                self.chars += len(data)
                while len(self.history) > 512 or self.chars > MAX_REPLAY_CHARS:
                    self.chars -= len(self.history.popleft()[1])
                self.changed.set()
            return await self.pty.wait()
        finally:
            self.changed.set()

    async def send(self, ws, cursor):
        while True:
            self.changed.clear()
            if self.seq > cursor:
                chunks = [data for seq, data in self.history if seq > cursor]
                frame = {'type': 'output', 'data': ''.join(chunks), 'seq': self.seq,
                         'truncated': len(chunks) < self.seq - cursor}
                cursor = self.seq
                await ws.send_json(frame)
                continue
            if self.reader.done():
                return self.reader.result()
            await self.changed.wait()

    async def close(self):
        if self.expiry:
            self.expiry.cancel()
        self.reader.cancel()
        await asyncio.gather(self.reader, return_exceptions=True)
        await self.pty.close()


async def shutdown_terminals(sessions):
    for session in sessions.values():
        if session.expiry:
            session.expiry.cancel()
    await asyncio.gather(*(session.close() for session in sessions.values()), return_exceptions=True)
    sessions.clear()


async def _stream(ws, pty):
    async for data in pty.output():
        await ws.send_json({'type': 'output', 'data': data})
    return await pty.wait()


async def run_terminal(ws: WebSocket, cwd: Path, frame: dict):
    size = _size(frame)
    token = frame.get('resume')
    cursor = frame.get('after', 0)
    sessions = ws.app.state.terminals
    session = None
    if 'resume' in frame:
        if not isinstance(token, str) or token not in sessions:
            raise ValueError('Shell expired or not found. Start a new shell.')
        session = sessions[token]
        if not session.expiry:
            await ws.send_json({'type': 'busy', 'message': 'Shell is already connected.'})
            return
        if type(cursor) is not int or not 0 <= cursor <= session.seq:
            raise ValueError('Invalid terminal cursor.')
        pty = session.pty
        if not session.reader.done():
            pty.resize(size)
        session.expiry.cancel()
        session.expiry = None
    else:
        persist = frame.get('persist') is True
        if persist and len(sessions) >= MAX_SESSIONS:
            raise ValueError('Shell limit reached. Close an existing shell or disable reconnect.')
        if os.name == 'nt':
            pty = _WindowsPty()
        elif os.name == 'posix' and hasattr(os, 'openpty'):
            pty = _PosixPty()
        else:
            raise ValueError('PTY unavailable on this server. Use One command.')
        await pty.start(cwd, size)
        if persist:
            if len(sessions) >= MAX_SESSIONS:
                await pty.close()
                raise ValueError('Shell limit reached.')
            cursor = 0
            token = secrets.token_urlsafe(32)
            session = sessions[token] = _Session(pty)

    tasks = set()
    detach = False
    try:
        ready = {'type': 'ready'}
        if session:
            ready.update(resume=token, ttl=DETACH_SECONDS)
        await ws.send_json(ready)
        detach = bool(session)
        output = asyncio.create_task(session.send(ws, cursor) if session else _stream(ws, pty))
        incoming = asyncio.create_task(_input(ws, pty))
        tasks = {output, incoming}
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if incoming in done:
            incoming.result()
        else:
            await ws.send_json({'type': 'exit', 'returncode': output.result()})
        detach = False
    except (TypeError, ValueError, OSError):
        detach = False
        raise
    finally:
        with CancelScope(shield=True):
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if detach:
                def expire():
                    asyncio.create_task(sessions.pop(token).close())
                session.expiry = asyncio.get_running_loop().call_later(DETACH_SECONDS, expire)
            elif session:
                await sessions.pop(token).close()
            else:
                await pty.close()
