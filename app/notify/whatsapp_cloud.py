"""Meta WhatsApp Cloud API notifier (works with the free test number).

Outside the 24-hour customer-service window WhatsApp only allows pre-approved *template* messages,
so reminders are sent as the template `order_reminder` with body parameters. Inside the window a
plain text message is sent instead.
"""
from __future__ import annotations

from dataclasses import dataclass

import httpx

from app.notify.base import Message, SendResult


@dataclass
class WhatsAppCloudNotifier:
    token: str
    phone_number_id: str
    api_version: str = "v26.0"
    use_templates: bool = True
    timeout_s: float = 10.0
    name: str = "whatsapp_cloud"

    @property
    def url(self) -> str:
        return f"https://graph.facebook.com/{self.api_version}/{self.phone_number_id}/messages"

    def build_payload(self, msg: Message) -> dict:
        to = msg.to_phone.lstrip("+")
        if not self.use_templates or msg.template is None:
            return {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": msg.text}}
        return {
            "messaging_product": "whatsapp", "to": to, "type": "template",
            "template": {
                "name": msg.template, "language": {"code": msg.language},
                "components": [{"type": "body", "parameters": [{"type": "text", "text": p} for p in msg.params]}],
            },
        }

    def send(self, msg: Message) -> SendResult:
        try:
            r = httpx.post(self.url, json=self.build_payload(msg), timeout=self.timeout_s,
                           headers={"Authorization": f"Bearer {self.token}"})
        except httpx.HTTPError as e:
            return SendResult(ok=False, error=f"network: {e}")
        if r.status_code >= 400:
            return SendResult(ok=False, error=f"http {r.status_code}: {r.text[:300]}")
        ids = r.json().get("messages", [{}])
        return SendResult(ok=True, provider_id=ids[0].get("id") if ids else None)
