from __future__ import annotations
"""WhatsApp adapter — functional if WHATSAPP_ACCESS_TOKEN is set, stub otherwise.

Uses the WhatsApp Business Cloud API (graph.facebook.com) for sending messages
and webhook endpoints for receiving inbound messages.
"""
import os
from app.messaging.base import BaseMessagingAdapter, IncomingMessage
from app.logger import logger


class WhatsAppAdapter(BaseMessagingAdapter):
    """WhatsApp Business Cloud API adapter.

    Environment variables:
        WHATSAPP_BUSINESS_PHONE_ID — the phone number ID of the business account
        WHATSAPP_ACCESS_TOKEN       — bearer token for the Cloud API
    """

    platform_name = "whatsapp"
    _API_BASE = "https://graph.facebook.com/v24.0"

    def __init__(self) -> None:
        self._phone_id = os.getenv("WHATSAPP_BUSINESS_PHONE_ID", "")
        token = os.getenv("WHATSAPP_ACCESS_TOKEN", "")
        super().__init__(token=token)
        self._verify_token = os.getenv("WHATSAPP_WEBHOOK_VERIFY_TOKEN", "shscode_verify")

    def is_configured(self) -> bool:
        return bool(self.token and self._phone_id)

    async def connect(self) -> None:
        if not self.is_configured():
            logger.info("[WhatsApp] Set WHATSAPP_ACCESS_TOKEN and WHATSAPP_BUSINESS_PHONE_ID")
            return
        logger.info(f"[WhatsApp] Connecting (phone_id={self._phone_id})...")

    async def start(self, on_message) -> None:
        if not self.is_configured():
            logger.info("[WhatsApp] Stub mode — not configured")
            return
        logger.info("[WhatsApp] Webhook path: /messaging/webhooks/whatsapp")

    async def send(self, channel_id: str, text: str) -> None:
        if not self.is_configured():
            logger.info(f"[WhatsApp:stub] Would send to {channel_id}: {text[:80]}")
            return
        try:
            url = f"{self._API_BASE}/{self._phone_id}/messages"
            headers = {
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            }
            await self._post_chunks(url, text, 4096, lambda part: {
                'messaging_product': 'whatsapp', 'to': channel_id,
                'type': 'text', 'text': {'body': part},
            }, headers=headers)
        except Exception as e:
            logger.warning(f"[WhatsApp] Send failed: {e}")

    async def disconnect(self) -> None:
        self._running = False
        logger.info("[WhatsApp] Disconnected")

    # ------------------------------------------------------------------
    # Webhook helpers — called by the HTTP server route handler
    # ------------------------------------------------------------------

    async def verify_webhook(self, mode: str, token: str, challenge: str) -> str | None:
        """Verify webhook subscription (GET /messaging/webhooks/whatsapp).

        Returns the challenge string on success, or *None* on failure.
        """
        if mode == "subscribe" and token == self._verify_token:
            logger.info("[WhatsApp] Webhook verified")
            return challenge
        logger.warning("[WhatsApp] Webhook verification failed")
        return None

    async def handle_webhook_event(self, payload: dict) -> list[IncomingMessage]:
        """Process an incoming webhook payload and return parsed messages."""
        messages: list[IncomingMessage] = []
        try:
            for entry in payload.get("entry", []):
                for change in entry.get("changes", []):
                    value = change.get("value", {})
                    for msg_obj in value.get("messages", []):
                        sender = msg_obj.get('from')
                        text = (msg_obj.get('text') or {}).get('body')
                        if not sender or not isinstance(text, str) or not text.strip():
                            continue
                        msg = IncomingMessage(
                            platform="whatsapp",
                            user_id=sender,
                            channel_id=sender,
                            text=text,
                            message_id=msg_obj.get("id"),
                        )
                        messages.append(msg)
        except Exception as e:
            logger.error(f"[WhatsApp] Webhook parse error: {e}")
        return messages
