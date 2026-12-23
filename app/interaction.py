"""Optional, task-local interactive client for embedded agent runs."""
from collections.abc import Awaitable, Callable
from contextvars import ContextVar

Prompt = Callable[[str, str, int], Awaitable[str | None]]
prompt_client: ContextVar[Prompt | None] = ContextVar('prompt_client', default=None)
