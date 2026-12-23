from __future__ import annotations
"""Node.js code execution tool — runs JS code in an isolated subprocess."""
import asyncio
from app.tool._process import run_process
from app.tool.base import BaseTool
from app.schema import ToolResult


class NodeExecute(BaseTool):
    name = "node_execute"
    description = "Execute Node.js / JavaScript code in an isolated subprocess."
    parameters = {
        "type": "object",
        "properties": {
            "code":    {"type": "string", "description": "JavaScript code to execute"},
            "timeout": {"type": "integer", "description": "Timeout in seconds (default 30)", "default": 30},
        },
        "required": ["code"],
    }

    async def execute(self, code: str, timeout: int = 30) -> ToolResult:
        try:
            # Use stdin like PythonExecute. Node's file lookup can miss a
            # temporary script on a PRoot bind mount under user emulation.
            status, out, err = await run_process('node', '-', data=code.encode(), timeout=timeout)
            if status != 0:
                return ToolResult(output=out, error=err or f"Exit {status}")
            return ToolResult(output=out or "(no output)")
        except asyncio.TimeoutError:
            return ToolResult(error=f"Timed out after {timeout}s")
        except FileNotFoundError:
            return ToolResult(error="Node.js not found. Install Node.js to use this tool.")
        except Exception as e:
            return ToolResult(error=str(e))
