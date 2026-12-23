from __future__ import annotations
"""Base adapter contract for all messaging platform adapters."""
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import Optional
from app.logger import logger


@dataclass
class IncomingMessage:
    platform: str
    user_id: str
    channel_id: str
    text: str
    message_id: Optional[str] = None
    service_url: Optional[str] = None  # Teams activity reply region

    @property
    def session_key(self) -> str:
        return f"{self.platform}:{self.user_id}:{self.channel_id}"


class BaseMessagingAdapter(ABC):
    platform_name: str = "base"

    def __init__(self, token: str = "") -> None:
        self.token = token
        self._running = False

    @abstractmethod
    async def connect(self) -> None: ...

    @abstractmethod
    async def start(self, on_message) -> None: ...

    @abstractmethod
    async def send(self, channel_id: str, text: str) -> None: ...

    @abstractmethod
    async def disconnect(self) -> None: ...

    def is_configured(self) -> bool:
        return bool(self.token)

    async def _post_chunks(self, url: str, text: str, limit: int,
                           payload: Callable[[str], dict], *, headers=None,
                           success=(200,)) -> dict:
        """Send in order on one connection. Stop at the first rejected part."""
        import aiohttp
        async with aiohttp.ClientSession() as session:
            for start in range(0, len(text), limit):
                part = text[start:start + limit]
                async with session.post(url, json=payload(part), headers=headers) as resp:
                    if resp.status not in success:
                        logger.warning(f'[{self.platform_name}] Send failed: HTTP {resp.status}')
                        return {'sent': False, 'status': resp.status}
        return {'sent': bool(text)}
