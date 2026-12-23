"""Process lifetime shared by the shell, Python and Node tools."""
import asyncio
import os
import signal


async def start_process(*argv: str, stdin=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.PIPE) -> asyncio.subprocess.Process:
    # A private process group lets cancellation reach commands launched by
    # the interpreter without signalling the agent or another tool call.
    return await asyncio.create_subprocess_exec(
        *argv, stdin=stdin, stdout=asyncio.subprocess.PIPE, stderr=stderr,
        start_new_session=os.name == 'posix',
    )


async def stop_process(proc: asyncio.subprocess.Process, *, interrupt: bool = True) -> None:
    try:
        if interrupt and os.name == 'posix':
            # The parent may already have exited while a child holds a pipe.
            os.killpg(proc.pid, signal.SIGKILL)
        elif proc.returncode is None:
            proc.kill()
    except ProcessLookupError:
        pass
    # asyncio has no public close for the process's read transports. Close
    # them before waiting, even if a detached job inherited a write end.
    transport = getattr(proc, '_transport', None)
    if transport is not None:
        transport.close()
    await proc.wait()


async def run_process(*argv: str, timeout: float | None, data: bytes | None = None):
    proc = await start_process(
        *argv, stdin=asyncio.subprocess.PIPE if data is not None else asyncio.subprocess.DEVNULL)
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(data), timeout)
    except BaseException:
        await stop_process(proc)
        raise
    return proc.returncode, stdout.decode(errors='replace'), stderr.decode(errors='replace')
