from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from app.schema import ToolResult


class BaseTool(ABC):
    name: str = ""
    description: str = ""
    parameters: dict[str, Any] = {}

    async def __call__(self, **kwargs: Any) -> ToolResult:
        # FIX: Catch only specific exception types instead of masking ALL
        # exceptions. BaseException subclasses (KeyboardInterrupt, SystemExit)
        # should propagate. Unexpected exceptions are logged with full traceback.
        try:
            return await self.execute(**kwargs)
        except KeyboardInterrupt:
            raise
        except SystemExit:
            raise
        except Exception as e:
            import traceback
            from app.logger import logger as _logger
            _logger.warning(
                f"[Tool:{self.name}] Unhandled exception in execute(): {e}\n"
                f"{traceback.format_exc()}"
            )
            return ToolResult(error=str(e))

    @abstractmethod
    async def execute(self, **kwargs: Any) -> ToolResult:
        """Execute the tool and return a ToolResult."""

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    async def cleanup(self) -> None:
        """Release any held resources."""


class ToolCollection:
    def __init__(self, *tools: BaseTool) -> None:
        self._tools: dict[str, BaseTool] = {t.name: t for t in tools}
        self._schemas = None

    def add(self, tool: BaseTool) -> None:
        self._tools[tool.name] = tool
        self._schemas = None

    def remove(self, name: str) -> None:
        self._tools.pop(name)
        self._schemas = None

    def get(self, name: str) -> BaseTool | None:
        return self._tools.get(name)

    async def execute(self, tool_name: str, **kwargs: Any) -> ToolResult:
        """Execute a tool by name.

        The dispatcher parameter is ``tool_name`` (NOT ``name``): several
        tools — e.g. skill_manager — expose their own ``name`` argument in
        the tool schema. Calling this parameter ``name`` made every LLM
        tool call that passed a ``name`` argument collide with it
        ("got multiple values for argument 'name'") and fail all 3 retry
        attempts on a perfectly valid call.
        """
        tool = self._tools.get(tool_name)
        if tool is None:
            return ToolResult(
                error=f"Tool '{tool_name}' not found. Available: {list(self._tools)}")
        return await tool(**kwargs)

    def to_openai_schemas(self) -> list[dict[str, Any]]:
        if self._schemas is None:
            self._schemas = [t.to_openai_schema() for t in self._tools.values()]
        return self._schemas

    async def cleanup_all(self) -> None:
        for tool in self._tools.values():
            try:
                await tool.cleanup()
            except Exception:
                pass

    def __iter__(self):
        return iter(self._tools.values())

    def __len__(self):
        return len(self._tools)
