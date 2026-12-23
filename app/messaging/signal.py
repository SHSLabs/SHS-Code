from __future__ import annotations
"""Signal adapter — functional if SIGNAL_CLI_REST_URL is reachable, stub otherwise.

Uses signal-cli-rest-api in normal or native (HTTP polling) mode.
"""
import os
import base64
import asyncio
import aiohttp
from app.messaging.base import BaseMessagingAdapter, IncomingMessage
from app.logger import logger


class SignalAdapter(BaseMessagingAdapter):
    """signal-cli REST API adapter.

    Environment variables:
        SIGNAL_CLI_REST_URL — base URL of the signal-cli REST service
                              (default: ``http://localhost:8080``)
        SIGNAL_CLI_NUMBER   — phone number registered with signal-cli
    """

    platform_name = "signal"
    _DEFAULT_URL = "http://localhost:8080"
    _POLL_INTERVAL = 5  # seconds

    def __init__(self) -> None:
        self._rest_url = os.getenv("SIGNAL_CLI_REST_URL", self._DEFAULT_URL).rstrip("/")
        self._number = os.getenv("SIGNAL_CLI_NUMBER", "")
        super().__init__(token=self._number)

    async def connect(self) -> None:
        if not self.is_configured():
            logger.info("[Signal] Not configured (SIGNAL_CLI_NUMBER not set)")
            return
        logger.info(f"[Signal] Connecting to signal-cli at {self._rest_url}...")
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(f"{self._rest_url}/v1/about") as resp:
                    if resp.status == 200:
                        logger.info("[Signal] signal-cli REST API is reachable")
                    else:
                        logger.warning(f"[Signal] signal-cli returned {resp.status}")
        except Exception as e:
            logger.warning(f"[Signal] Cannot reach signal-cli: {e}")

    async def start(self, on_message) -> None:
        if not self.is_configured():
            logger.info("[Signal] Stub mode — not configured")
            return
        logger.info("[Signal] Starting polling loop")
        self._running = True

        async with aiohttp.ClientSession() as session:
            while self._running:
                try:
                    async with session.get(f"{self._rest_url}/v1/receive/{self._number}") as resp:
                        if resp.status != 200:
                            logger.error(f"[Signal] Receive error {resp.status}")
                            await asyncio.sleep(self._POLL_INTERVAL)
                            continue

                        data = await resp.json()
                        for item in data if isinstance(data, list) else []:
                            envelope = item.get('envelope') or item
                            source = envelope.get('sourceNumber') or envelope.get('source')
                            envelope_type = envelope.get("type", "")
                            if not source or source == self._number or envelope_type == "UNDELIVERABLE":
                                continue
                            msg_data = envelope.get("dataMessage") or {}
                            text = msg_data.get("message", "")
                            if not text:
                                continue
                            group = (msg_data.get('groupInfo') or {}).get('groupId')
                            channel_id = group or source
                            if group and not group.startswith('group.'):
                                # REST recipients use the encoded signal-cli group ID.
                                channel_id = 'group.' + base64.b64encode(group.encode()).decode()
                            msg = IncomingMessage(
                                platform="signal",
                                user_id=source,
                                channel_id=channel_id,
                                text=text,
                                message_id=str(envelope.get('timestamp', '')),
                            )
                            await on_message(msg)
                except Exception as e:
                    logger.error(f"[Signal] Polling error: {e}")
                    await asyncio.sleep(self._POLL_INTERVAL)

                await asyncio.sleep(self._POLL_INTERVAL)

    async def send(self, channel_id: str, text: str) -> None:
        if not self.is_configured():
            logger.info(f"[Signal:stub] Would send to {channel_id}: {text[:80]}")
            return
        try:
            url = f"{self._rest_url}/v2/send"
            await self._post_chunks(url, text, 2000, lambda part: {
                'number': self.token, 'recipients': [channel_id], 'message': part,
            }, success=(201,))
        except Exception as e:
            logger.warning(f"[Signal] Send failed: {e}")

    async def disconnect(self) -> None:
        self._running = False
        logger.info("[Signal] Disconnected")
