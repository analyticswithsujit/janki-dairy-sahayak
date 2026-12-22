"""Ordering over WhatsApp: the same agent as the app, reached through Meta's webhook.

Text and voice notes are supported. A voice note is downloaded, decoded with ffmpeg, transcribed with
the same faster-whisper engine as the live mic, and the reply starts with what was heard, so a
misheard quantity is caught before the customer says "haan".
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

import psycopg

from app.config import get_settings
from app.domain.agent import _pending_quote, handle_turn
from app.domain.noshow import NO, YES, awaiting_reminder_reply, customer_reply
from app.llm.client import LLM, get_llm
from app.notify import get_notifier
from app.notify.base import Notifier, session_text
from app.security.auth import Principal, Role
from app.security.ratelimit import hit, limits
from app.voice.stt import STTEngine, get_stt
from app.whatsapp.media import CloudMedia, MediaSource, SimMedia, decode_to_pcm16k

log = logging.getLogger(__name__)


@dataclass
class WaDeps:
    notifier: Notifier
    llm: LLM
    stt: Callable[[], STTEngine]   # lazy: Whisper loads only when the first voice note arrives
    media: MediaSource


_SIM_MEDIA = SimMedia()


@lru_cache
def get_wa_deps() -> WaDeps:
    s = get_settings()
    media: MediaSource = CloudMedia(s.whatsapp_token, s.whatsapp_api_version) if s.whatsapp_token else _SIM_MEDIA
    return WaDeps(get_notifier(), get_llm(), get_stt, media)


def sim_media() -> SimMedia:
    return _SIM_MEDIA


def find_or_register(conn: psycopg.Connection, phone: str, profile_name: str | None) -> dict:
    c = conn.execute("select id, name, language from customers where phone = %s", (phone,)).fetchone()
    if c:
        return c
    return conn.execute(
        "insert into customers (name, phone, segment, locality, language, profile_done_at) "
        "values (%s, %s, 'home', 'WhatsApp', 'hinglish', null) returning id, name, language",
        ((profile_name or "WhatsApp customer")[:80], phone)).fetchone()   # details are asked before the first order


RATE_LIMITED_REPLY = "Bahut saare message aa gaye ji. Ek minute ruk kar phir likhiye, hum yahin hain. 🙏"

REMINDER_REPLIES = {
    "confirmed": "Dhanyavaad ji! Order number {id} pakka. Aapka taaza maal samay par taiyaar rahega.",
    "cancelled": "Theek hai ji, order number {id} cancel kar diya. Phir kabhi seva ka mauka dijiye.",
}


def process_message(conn: psycopg.Connection, deps: WaDeps, m: dict, profile_name: str | None = None) -> str | None:
    """Handle one inbound WhatsApp message. Returns the reply sent, or None for a duplicate delivery."""
    phone = "+" + str(m["from"]).lstrip("+")
    kind = {"text": "text", "audio": "audio"}.get(m.get("type"), "other")
    fresh = conn.execute("insert into wa_inbound (message_id, from_phone, kind) values (%s, %s, %s) "
                         "on conflict (message_id) do nothing", (m["id"], phone, kind)).rowcount
    if not fresh:
        return None   # Meta retries webhooks; never process (or order) twice

    # Before any work (voice notes cost a Whisper run; turns may call the LLM).
    v = hit(limits()["turn"], f"wa:{phone}")
    if not v.allowed:
        conn.execute("update wa_inbound set reply = 'rate_limited' where message_id = %s", (m["id"],))
        if v.count != limits()["turn"].limit + 1:
            return None          # answer only the first message over the limit, then stay quiet
        deps.notifier.send(session_text(phone, RATE_LIMITED_REPLY))
        return RATE_LIMITED_REPLY

    heard_ms, t0 = None, time.perf_counter()
    if kind == "text":
        body = m["text"]["body"][:500]
    elif kind == "audio":
        try:
            audio = decode_to_pcm16k(deps.media.fetch(m["audio"]["id"]))
            tr = deps.stt().transcribe(audio, partial=False)
            body, heard_ms = tr.text.strip(), int(tr.compute_ms)
        except Exception:   # a broken voice note must not break the webhook
            log.exception("voice note failed")
            body = ""
    else:
        body = ""

    if not body:
        reply = ("Maaf kijiye ji, yeh samajh nahi paaye. Text likhiye ya voice note mein boliye, "
                 "jaise 'kal ke liye 2 kilo ghee'.")
    else:
        try:
            with conn.transaction():   # savepoint: a rejected number must not abort the whole webhook
                cust = find_or_register(conn, phone, profile_name)
        except psycopg.errors.CheckViolation:
            reply = "Maaf kijiye ji, abhi sirf Bharat ke WhatsApp numbers se order le paate hain."
            cust = None
        if cust is not None:
            p = Principal(0, f"wa:{phone}", Role.CUSTOMER, customer_id=cust["id"])
            reply = None
            asked = awaiting_reminder_reply(conn, phone, m["id"])
            if (asked is not None and _pending_quote(conn, cust["id"]) is None
                    and (YES.search(body) or NO.search(body))):
                outcome, oid = customer_reply(conn, phone, body, order_id=asked)   # answer to that reminder
                if outcome in REMINDER_REPLIES:
                    reply = REMINDER_REPLIES[outcome].format(id=oid)
            if reply is None:
                t_agent = time.perf_counter()
                r = handle_turn(conn, deps.llm, p, body, language=cust["language"], channel="whatsapp")
                reply, intent = r.reply, r.intent
                log.info("wa_turn", extra={"wa_kind": kind, "intent": intent, "stt_ms": heard_ms,
                                           "agent_ms": round((time.perf_counter() - t_agent) * 1000),
                                           "total_ms": round((time.perf_counter() - t0) * 1000)})
        if kind == "audio":
            reply = f'🎙️ Suna: "{body}"\n\n{reply}'

    deps.notifier.send(session_text(phone, reply))
    conn.execute("update wa_inbound set body = %s, reply = %s, stt_ms = %s where message_id = %s",
                 (body, reply, heard_ms, m["id"]))
    return reply


def iter_messages(payload: dict):
    """Yield (message, profile_name) from a Meta webhook payload."""
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            names = {c.get("wa_id"): c.get("profile", {}).get("name") for c in value.get("contacts", [])}
            for m in value.get("messages", []):
                yield m, names.get(m.get("from"))
