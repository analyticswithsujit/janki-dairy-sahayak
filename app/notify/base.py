"""Notifier interface. Business code depends on this, never on a concrete channel."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import quote


@dataclass
class Message:
    to_phone: str                 # E.164, e.g. +919812345678
    template: str | None          # approved template name, e.g. "order_reminder"; None = free-text session reply
    params: list[str]             # template body parameters, in order
    text: str                     # full rendered text (used for session messages, wa.me and logs)
    language: str = "hi"


def session_text(to_phone: str, text: str) -> Message:
    """A free-text reply, allowed by WhatsApp within 24 h of the customer's last message."""
    return Message(to_phone, None, [], text)


@dataclass
class SendResult:
    ok: bool
    provider_id: str | None = None
    error: str | None = None


class Notifier(Protocol):
    name: str

    def send(self, msg: Message) -> SendResult: ...


@dataclass
class ConsoleNotifier:
    """Development and tests: records messages instead of sending them."""
    name: str = "console"
    sent: list[Message] = field(default_factory=list)

    def send(self, msg: Message) -> SendResult:
        self.sent.append(msg)
        print(f"[notify:{self.name}] -> {msg.to_phone}: {msg.text}")
        return SendResult(ok=True, provider_id=f"console-{len(self.sent)}")


def wa_me_link(phone: str, text: str) -> str:
    """Free fallback: a one-tap link the shopkeeper opens on his own WhatsApp."""
    digits = "".join(ch for ch in phone if ch.isdigit())
    return f"https://wa.me/{digits}?text={quote(text)}"
