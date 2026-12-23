from __future__ import annotations

r"""
Shell — persistent async shell session, cross-platform.

Platforms:
  Linux   → bash --norc --noprofile
  macOS   → bash --norc --noprofile  (or zsh if bash absent)
  Windows → PowerShell -NoProfile -NonInteractive
  Termux  → bash (no --norc needed, profile is fine)

Runtime philosophy: TASK-COMPLETE, NOT TIME-BOXED.
  No DEFAULT timeout. No MAX cap.
  Pass timeout=None (or omit) → runs until natural completion.
  Pass timeout=N   → killed after exactly N seconds.

Blocked (hard deny — OS-destroying only):
  Linux/Mac: rm -rf /  fork bombs  dd to block dev  mkfs  kill -9 -1
  Windows:   rd /s /q C:\  format C:  del /f /s /q C:\Windows\*
"""

import asyncio
import atexit
import re
import shlex
import shutil
import sys
import weakref
from typing import Any, Optional
from uuid import uuid4

from app.logger import logger
from app.schema import ToolResult
from app.tool._process import start_process, stop_process
from app.tool.base import BaseTool


# ---------------------------------------------------------------------------
# Platform detection
# ---------------------------------------------------------------------------

IS_WINDOWS = sys.platform == "win32"
IS_TERMUX  = not IS_WINDOWS and shutil.which("termux-info") is not None


def _shell_cmd() -> list[str]:
    if IS_WINDOWS:
        return ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', '-']
    bash = shutil.which("bash")
    if bash:
        return [bash, '--norc', '--noprofile']
    return [shutil.which('zsh') or 'sh']


def _wrap(command: str, sentinel: str) -> str:
    if IS_WINDOWS:
        return (
            f"{command}\n"
            f'if ($?) {{ Write-Host "{sentinel}0" }} '
            f'elseif ($LASTEXITCODE) {{ Write-Host "{sentinel}$LASTEXITCODE" }} '
            f'else {{ Write-Host "{sentinel}1" }}\n'
        )
    # Supply one complete script to the current shell, keeping cd/exports.
    # Neither a reader like cat nor an unfinished quote can consume the next
    # instruction. The final newline also keeps heredoc terminators intact.
    script = shlex.quote(command + '\n')
    # Keep stderr for the user's script, but hide tracing of the wrapper.
    return (
        '{\n'
        f'command eval {script} </dev/null 2>&1\n'
        f'command printf "\\036{sentinel}%d\\n" "$?"\n'
        '} 2>/dev/null\n'
    )


async def _read_result(proc: asyncio.subprocess.Process, sentinel: str) -> tuple[str, int]:
    assert proc.stdout is not None
    # Include a record separator on POSIX so even `set -x` tracing the
    # printf command cannot be mistaken for its output.
    marker = (b'' if IS_WINDOWS else b'\x1e') + sentinel.encode()
    data = bytearray()
    while True:
        try:
            chunk = await proc.stdout.readuntil(marker)
        except asyncio.LimitOverrunError as exc:
            # Drain only bytes known not to be part of a split marker.
            data.extend(await proc.stdout.readexactly(exc.consumed))
        except asyncio.IncompleteReadError as exc:
            # An explicit exit ends the session before it can print status.
            data.extend(exc.partial)
            status = await proc.wait()
            break
        else:
            data.extend(chunk[:-len(marker)])
            status = int(await proc.stdout.readline())
            break
    return data.decode(errors='replace').replace('\r\n', '\n').removesuffix('\n'), status


# ---------------------------------------------------------------------------
# Catastrophic patterns — the ONLY restriction, per platform
# ---------------------------------------------------------------------------

_CATASTROPHIC_UNIX = [
    r"rm\s+-[rRf]+\s+/\s*$",
    r"rm\s+-[rRf]+\s+/\*",
    r"rm\s+--no-preserve-root",
    r":\(\)\s*\{.*:\|:.*\}",                       # fork bomb
    r"dd\s+if=/dev/zero\s+of=/dev/(s|h|v|xv)d\b",
    r">\s*/dev/(s|h|v|xv)d[a-z]\b",
    r"mkfs\.",
    r"wipefs\s",
    r"kill\s+-9\s+-1\b",
    r"killall\s+-9\b",
    r"shred\s+.*/(bin|sbin|lib|usr|boot)/",
]

_CATASTROPHIC_WINDOWS = [
    r"rd\s+/[sS]\s+/[qQ]\s+[Cc]:\\?\s*$",         # rd /s /q C:\
    r"del\s+/[fF]\s+/[sS]\s+/[qQ]\s+[Cc]:\\[Ww]indows",
    r"format\s+[Cc]:",                              # format C:
    r"rmdir\s+/[sS]\s+[Cc]:\\?\s*$",
    r"Remove-Item\s+-Recurse\s+-Force\s+[Cc]:\\?\s*$",
    r"Remove-Item\s+.*-Recurse.*[Cc]:\\[Ww]indows",
]

_PATTERNS = _CATASTROPHIC_WINDOWS if IS_WINDOWS else _CATASTROPHIC_UNIX


def _is_catastrophic(command: str) -> Optional[str]:
    for p in _PATTERNS:
        if re.search(p, command, re.IGNORECASE | re.DOTALL):
            return p
    return None


# ---------------------------------------------------------------------------
# Tool
# ---------------------------------------------------------------------------

class Bash(BaseTool):
    name = "bash"
    description = (
        "Execute shell commands in a persistent session. "
        f"Platform: {'Windows (PowerShell)' if IS_WINDOWS else 'Linux/macOS/Termux (bash)'}. "
        "Runs until completion — no artificial time limit. "
        "Pass timeout=N (seconds) to set an explicit deadline. "
        "Full output always returned — no truncation. "
        "Environment and working directory persist across calls. "
        "Only OS-destroying commands are blocked."
    )
    parameters = {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": (
                    "Shell command to run. "
                    f"{'PowerShell syntax on Windows.' if IS_WINDOWS else 'Bash syntax on Linux/macOS/Termux.'}"
                ),
            },
            "timeout": {
                "type": "integer",
                "description": (
                    "Optional. Kill after this many seconds. "
                    "Omit to run until natural completion — 2min tasks run 2min, "
                    "3h jobs run 3h. Only set if you need a hard deadline."
                ),
            },
        },
        "required": ["command"],
    }

    # v3.1 FIX (atexit leak): every Bash instance registered a STRONG-ref
    # atexit handler that is never unregistered — per-request agents pinned
    # their Bash objects in the atexit registry forever (unbounded memory
    # growth in server/cron processes, thousands of handlers at exit). One
    # module-level handler now tracks instances WEAKLY.
    _INSTANCES: "weakref.WeakSet[object]" = weakref.WeakSet()

    def __init__(self) -> None:
        self._process: Optional[asyncio.subprocess.Process] = None
        self._lock = asyncio.Lock()
        Bash._INSTANCES.add(self)

    @staticmethod
    def _sync_kill_all() -> None:
        """Synchronous atexit handler — kill ALL orphaned bash subprocesses
        (module-level, weakly referenced; registered exactly once)."""
        for inst in list(Bash._INSTANCES):
            proc = getattr(inst, "_process", None)
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                except Exception:
                    pass
                # v3.1: reap to avoid a zombie at exit and close transports
                try:
                    transport = getattr(proc, "_transport", None)
                    if transport is not None:
                        transport.close()
                except Exception:
                    pass

    async def execute(
        self,
        command: str,
        timeout: Optional[int] = None,
        **_: Any,
    ) -> ToolResult:
        bad = _is_catastrophic(command)
        if bad:
            return ToolResult(
                error=(
                    f"BLOCKED — catastrophic OS-destroying pattern: `{bad}`\n"
                    "This is the ONLY category of blocked commands. "
                    "All other system operations are fully permitted."
                )
            )
        async with self._lock:
            return await self._run(command, timeout)

    async def _run(self, command: str, timeout: Optional[int]) -> ToolResult:
        sentinel = f'__SHS_{uuid4().hex}__:'
        wrapped = _wrap(command, sentinel).encode()

        try:
            proc = await self._ensure_process()
            assert proc.stdin is not None and proc.stdout is not None

            async with asyncio.timeout(timeout):
                proc.stdin.write(wrapped)
                await proc.stdin.drain()
                output, exit_code = await _read_result(proc, sentinel)

            if exit_code != 0:
                return ToolResult(
                    output=output or None,
                    error=(
                        f"Command exited with code {exit_code}.\n"
                        f"Output:\n{output}\n\n"
                        "Review the error and adjust your command."
                    ),
                )
            return ToolResult(output=output or "(command completed, no output)")

        except asyncio.TimeoutError:
            logger.warning(f"[bash] Deadline reached after {timeout}s.")
            await self._reset_process()
            return ToolResult(
                error=(
                    f"Deadline reached after {timeout}s. Session reset. "
                    "Omit timeout to run until done, or use background execution."
                )
            )
        except BrokenPipeError:
            await self._reset_process()
            return ToolResult(error="Shell session died. Restarted — retry.")
        except asyncio.CancelledError:
            # v3.1 FIX: a cancelled read left the command RUNNING in the
            # persistent shell — its buffered output was then misattributed
            # to the NEXT command (output mixing) and the shell stayed
            # mid-command. Reset, then re-raise so cancellation propagates.
            await self._reset_process()
            raise
        except Exception as e:
            # v3.1 FIX: no reset here left the session broken — the next
            # call's sentinel never appeared (hang until timeout).
            await self._reset_process()
            return ToolResult(error=f"Shell error: {e}")

    async def _ensure_process(self) -> asyncio.subprocess.Process:
        if self._process is None or self._process.returncode is not None:
            self._process = await start_process(
                *_shell_cmd(),
                stdin=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        return self._process

    async def _reset_process(self) -> None:
        proc, self._process = self._process, None
        if proc is not None:
            # Interrupt the whole group only when a command is in flight.
            await stop_process(proc, interrupt=self._lock.locked())

    async def cleanup(self) -> None:
        await self._reset_process()


# v3.1: single module-level atexit handler (weak instance tracking) —
# registered exactly once when the module loads.
atexit.register(Bash._sync_kill_all)
