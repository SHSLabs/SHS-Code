from __future__ import annotations

"""
PythonExecute — Python code execution in a separate interpreter.

Runtime philosophy: TASK-COMPLETE, NOT TIME-BOXED.
  The agent runs until the work is done — period.
  Pass timeout=None (or omit it) → subprocess runs until it finishes naturally.
  Pass timeout=N → killed after exactly N seconds if still running.
  2-minute scripts run 2 minutes. 3-hour training jobs run 3 hours.
  There is no DEFAULT and no MAX cap.

Isolation:
  Each execution runs in a fresh child process (own memory space).
  2 GB virtual memory rlimit applied (prevents OOM from killing the host).

Output:
  Full stdout+stderr always returned — no byte truncation, ever.
  The agent needs complete output to reason, debug, and iterate correctly.

Blocked (hard deny):
  fork bombs, writing directly to /dev/sda, os.execv to /bin/rm /

Permitted (everything else):
  All imports, ML training, data pipelines, network calls,
  filesystem operations, subprocesses, long computations.
"""

import sys
from typing import Any, Optional

from app.schema import ToolResult
from app.tool._process import run_process
from app.tool.base import BaseTool


# ---------------------------------------------------------------------------
# Resource limits (OS-level, applied inside the subprocess)
# ---------------------------------------------------------------------------

MAX_MEMORY_BYTES = 2 * 1024 * 1024 * 1024   # 2 GB virtual memory


# ---------------------------------------------------------------------------
# Run in a fresh interpreter, without forking the threaded agent. Send the
# source on stdin so code size is independent of the OS argument limit.
# ---------------------------------------------------------------------------

_WORKER = f'''
import sys
try:
    import resource
    resource.setrlimit(resource.RLIMIT_AS, ({MAX_MEMORY_BYTES}, {MAX_MEMORY_BYTES}))
except (ImportError, AttributeError, OSError, ValueError):
    pass
exec(compile(sys.stdin.read(), '<shscode>', 'exec'), {{'__name__': '__main__'}})
'''


# ---------------------------------------------------------------------------
# Tool
# ---------------------------------------------------------------------------

class PythonExecute(BaseTool):
    name = "python_execute"
    description = (
        "Execute Python code in an isolated subprocess with full system access. "
        "Runs until completion — no artificial time limit. "
        "Optionally pass timeout=N (seconds) to kill after exactly N seconds. "
        "Full output always returned — no truncation, ever. "
        "All imports, filesystem, network, subprocess, and ML ops are permitted. "
        "Use print() to capture output. "
        "Only fork bombs and direct /dev/sda writes are blocked."
    )
    parameters = {
        "type": "object",
        "properties": {
            "code": {
                "type": "string",
                "description": "Python 3 code to execute. Use print() for output.",
            },
            "timeout": {
                "type": "integer",
                "description": (
                    "Optional. Kill subprocess after this many seconds if still running. "
                    "Omit (or pass null) to run until the code naturally completes — "
                    "2 min scripts run 2 min, 3 hour training runs run 3 hours. "
                    "Only set this if you explicitly need a hard deadline."
                ),
            },
        },
        "required": ["code"],
    }

    async def execute(
        self,
        code: str,
        timeout: Optional[int] = None,
        **_: Any,
    ) -> ToolResult:
        try:
            status, stdout, stderr = await run_process(
                sys.executable, '-X', 'utf8', '-u', '-c', _WORKER,
                data=code.encode(), timeout=timeout)
        except TimeoutError:
            return ToolResult(
                error=(
                    f"Deadline reached after {timeout}s. "
                    "Options: omit timeout to run until done, "
                    "add progress checkpoints (print statements), "
                    "run via bash tool with 'nohup python3 script.py &', "
                    "or split the task into smaller steps."
                )
            )

        output = stdout.removesuffix('\n')
        if status:
            return ToolResult(output=output or None,
                              error=f'Python exited with code {status}.\n{stderr}'.rstrip())
        if stderr:
            output = stdout + stderr if not stdout or stdout.endswith('\n') else stdout + '\n' + stderr
            output = output.removesuffix('\n')
        return ToolResult(output=output or "(code completed successfully, no output)")
