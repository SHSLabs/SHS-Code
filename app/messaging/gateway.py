from __future__ import annotations
"""MessagingGateway — manages all platform adapters and agent instance cache.

Updated to use AgentRouter for per-channel multi-agent routing.
Backward compatible — falls back to direct SHSCode creation when
AgentRouter is not configured.
"""
import asyncio
from weakref import WeakValueDictionary
from typing import Callable, Optional
from app.agent.router import AgentRegistry, AgentRouter
from app.messaging.base import BaseMessagingAdapter, IncomingMessage
from app.messaging.telegram import TelegramAdapter
from app.messaging.discord import DiscordAdapter
from app.messaging.slack import SlackAdapter
from app.messaging.whatsapp import WhatsAppAdapter
from app.messaging.signal import SignalAdapter
from app.messaging.teams import TeamsAdapter
from app.messaging.matrix import MatrixAdapter
from app.messaging.irc import IRCAdapter
from app.messaging.google_chat import GoogleChatAdapter
from app.messaging.webchat import WebChatAdapter
from app.messaging.email import EmailAdapter
from app.messaging.twitch import TwitchAdapter
from app.logger import logger

_CACHE_SIZE = 128
_IDLE_TTL = 300  # seconds


class MessagingGateway:
    """
    Central gateway that routes messages from any platform to an agent instance.
    Caches up to 128 active agent instances with idle TTL eviction.
    """

    def __init__(self, use_router: bool = True) -> None:
        self._adapters: list[BaseMessagingAdapter] = [
            TelegramAdapter(),
            DiscordAdapter(),
            SlackAdapter(),
            WhatsAppAdapter(),
            SignalAdapter(),
            TeamsAdapter(),
            MatrixAdapter(),
            IRCAdapter(),
            GoogleChatAdapter(),
            WebChatAdapter(),
            EmailAdapter(),
            TwitchAdapter(),
        ]
        self._direct = AgentRegistry(_CACHE_SIZE, _IDLE_TTL)
        self._tasks: set[asyncio.Task] = set()
        self._turn_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._approval_pending: dict[str, dict] = {}
        # AgentRouter for per-channel multi-agent routing
        self._router: Optional["AgentRouter"] = None
        self._use_router = use_router
        if use_router:
            try:
                self._router = AgentRouter()
                logger.info("[Gateway] AgentRouter initialized for multi-agent routing")
            except Exception as e:
                logger.warning(f"[Gateway] AgentRouter init failed, using legacy mode: {e}")
                self._use_router = False

    async def start_all(self, on_message: Optional[Callable] = None) -> None:
        handler = on_message or self._default_handler
        for adapter in self._adapters:
            await adapter.connect()
            task = asyncio.create_task(adapter.start(handler), name=adapter.platform_name)
            self._tasks.add(task)
            task.add_done_callback(self._adapter_done)
        logger.info(f"[Gateway] Started {len(self._adapters)} platform adapters")

    def _adapter_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error(f"[Gateway] {task.get_name()} stopped: {task.exception()}")

    async def send(self, platform: str, channel_id: str, text: str, *, service_url=None) -> None:
        for adapter in self._adapters:
            if adapter.platform_name == platform:
                if isinstance(adapter, TeamsAdapter) and service_url:
                    await adapter.send(channel_id, text, service_url=service_url)
                else:
                    await adapter.send(channel_id, text)
                return
        logger.warning(f"[Gateway] No adapter for platform: {platform}")

    async def _default_handler(self, msg: IncomingMessage) -> None:
        # Keep messages in order per conversation; other channels can run
        # concurrently. Waiters retain the lock until the last turn exits.
        async with self._turn_locks.setdefault(msg.session_key, asyncio.Lock()):
            await self._handle_turn(msg)

    async def _handle_turn(self, msg: IncomingMessage) -> None:
        logger.info(f"[Gateway] Message from {msg.platform}/{msg.user_id}: {msg.text[:80]}")
        route = {'service_url': msg.service_url} if msg.service_url else {}
        try:
            if self._use_router and self._router:
                registry = self._router._registry
                agent = self._router.get_agent(msg.platform, msg.user_id, msg.channel_id)
            else:
                registry = self._direct
                agent = self._get_or_create_agent(msg.session_key)
        except Exception as e:
            logger.error(f"[Gateway] Agent setup failed: {e}")
            await self.send(msg.platform, msg.channel_id,
                            "Error: Could not start the agent. Check the provider and "
                            "agent configuration, then try again.", **route)
            return
        registry.begin_turn(agent)
        try:
            result = await agent.run(msg.text)
            # Each transport handles its own per-message limits.
            await self.send(msg.platform, msg.channel_id, result, **route)
        except Exception as e:
            logger.error(f"[Gateway] Agent error: {e}")
            await self.send(msg.platform, msg.channel_id, f"Error: {e}", **route)
        finally:
            # SHS Code FIX (cached-agent lockout): BaseAgent.run raises
            # "Agent not idle" unless state == IDLE, and nothing reset it
            # after the first run — every follow-up message in a cached
            # session replied "Error: Agent not idle". The CLI resets state
            # after each prompt; the gateway now does the same.
            try:
                from app.schema import AgentState
                agent.state = AgentState.IDLE
                agent._step_count = 0
            except Exception:
                pass
            registry.end_turn(agent)

    def _get_or_create_agent(self, session_key: str):
        from app.agent.shscode import SHSCode
        agent = self._direct.get(session_key)
        if agent is None:
            agent = SHSCode()
            self._direct.put(session_key, agent)
        return agent

    async def stop_all(self) -> None:
        tasks = self._tasks - {asyncio.current_task()}
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for adapter in self._adapters:
            await adapter.disconnect()
        await self._direct.cleanup_all()
        if self._router:
            await self._router.shutdown()
