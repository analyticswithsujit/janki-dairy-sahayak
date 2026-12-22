"""WhatsApp ordering through the real webhook code: text, voice note, reminder replies, dedupe."""
import shutil
import subprocess
from datetime import timedelta
from decimal import Decimal

import numpy as np
import pytest

from app.llm.client import RulesLLM
from app.notify.base import ConsoleNotifier
from app.timeutil import shop_today
from app.voice.stt import Transcript
from app.whatsapp.inbound import WaDeps, iter_messages, process_message
from app.whatsapp.media import SimMedia, decode_to_pcm16k

pytestmark = pytest.mark.db
PHONE = "919812300001"


class HeardSTT:
    def __init__(self, text):
        self.text, self.seen = text, []

    def transcribe(self, audio, partial=False):
        self.seen.append(len(audio))
        return Transcript(self.text, "hi", -0.3, len(audio) / 16, 12.0)


def deps(stt_text="kal ke liye 2 kilo paneer"):
    stt = HeardSTT(stt_text)
    return WaDeps(ConsoleNotifier(), RulesLLM(), lambda: stt, SimMedia()), stt


def text_msg(body, mid, frm=PHONE):
    return {"from": frm, "id": mid, "type": "text", "text": {"body": body}}


def ogg_bytes(seconds=1.0) -> bytes:
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    pcm = (0.2 * np.sin(2 * np.pi * 220 * np.arange(int(16000 * seconds)) / 16000) * 32767).astype("<i2").tobytes()
    return subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "s16le", "-ar", "16000", "-ac", "1", "-i", "pipe:0",
                           "-c:a", "libopus", "-f", "ogg", "pipe:1"], input=pcm, capture_output=True, check=True).stdout


def known_customer(conn, phone=PHONE, segment="home", locality="Boring Road"):
    """A customer whose details the shop already has, so messages go straight to ordering."""
    return conn.execute("insert into customers (name, phone, segment, locality, address) values "
                        "('Known Customer', %s, %s, %s, '7, Shivpuri') returning id",
                        ("+" + phone.lstrip("+"), segment, locality)).fetchone()["id"]


def test_known_customer_gets_a_readback_then_haan_orders(app_conn):
    d, _ = deps()
    cid = known_customer(app_conn)
    r1 = process_message(app_conn, d, text_msg("kal ke liye dhai kilo paneer", "wamid.1"), "Sita Devi")
    assert "Known Customer ji" in r1 and "2.5 kg Fresh paneer" in r1 and "pakka karein" in r1
    r2 = process_message(app_conn, d, text_msg("haan", "wamid.2"))
    assert "pakka ho gaya" in r2
    o = app_conn.execute("select channel, status from orders where customer_id=%s", (cid,)).fetchone()
    assert o == {"channel": "whatsapp", "status": "placed"}
    assert [m.to_phone for m in d.notifier.sent] == ["+" + PHONE] * 2
    assert all(m.template is None for m in d.notifier.sent)       # free-text session replies


def test_new_number_is_registered_and_asked_for_details_first(app_conn):
    d, _ = deps()
    r = process_message(app_conn, d, text_msg("kal ke liye dhai kilo paneer", "wamid.n1"), "Sita Devi")
    assert "swagat" in r and "'Sita Devi'" in r and "pakka karein" not in r
    c = app_conn.execute("select segment, onboarding, pending_text, profile_done_at from customers where phone = %s",
                         ("+" + PHONE,)).fetchone()
    assert c == {"segment": "home", "onboarding": "name", "pending_text": "kal ke liye dhai kilo paneer",
                 "profile_done_at": None}


def test_duplicate_webhook_delivery_is_ignored(app_conn):
    d, _ = deps()
    known_customer(app_conn)
    process_message(app_conn, d, text_msg("1 kilo ghee", "wamid.dup"))
    assert process_message(app_conn, d, text_msg("1 kilo ghee", "wamid.dup")) is None
    assert len(d.notifier.sent) == 1


def test_voice_note_is_transcribed_and_echoed(app_conn):
    d, stt = deps("कल के लिए दो किलो पनीर")
    known_customer(app_conn)
    mid = d.media.put(ogg_bytes(1.5))
    r = process_message(app_conn, d, {"from": PHONE, "id": "wamid.v1", "type": "audio",
                                      "audio": {"id": mid, "mime_type": "audio/ogg; codecs=opus"}})
    assert r.startswith('🎙️ Suna: "कल के लिए दो किलो पनीर"') and "2 kg Fresh paneer" in r
    assert 20000 < stt.seen[0] < 28000            # ~1.5 s decoded at 16 kHz
    row = app_conn.execute("select kind, body, stt_ms from wa_inbound where message_id='wamid.v1'").fetchone()
    assert row == {"kind": "audio", "body": "कल के लिए दो किलो पनीर", "stt_ms": 12}


def test_broken_voice_note_gets_a_polite_reply(app_conn):
    d, _ = deps()
    mid = d.media.put(b"not audio")
    r = process_message(app_conn, d, {"from": PHONE, "id": "wamid.bad", "type": "audio", "audio": {"id": mid}})
    assert "samajh nahi" in r


def test_haan_to_a_reminder_confirms_that_order(app_conn):
    from app.domain.orders import RequestedLine, confirm_order, quote_order
    from app.security.auth import Principal, Role
    cid = app_conn.execute("insert into customers (name, phone, segment, locality) values "
                           "('Event Family', %s, 'event', 'Kurji') returning id", ("+" + PHONE,)).fetchone()["id"]
    p = Principal(0, "x", Role.CUSTOMER, customer_id=cid)
    q = quote_order(app_conn, p, [RequestedLine("paneer", Decimal(20))], shop_today() + timedelta(days=2))
    o = confirm_order(app_conn, p, q["quote_id"])
    app_conn.execute("update reminders set status = 'sent', sent_at = now() where order_id = %s "
                     "and kind = 'reminder_1'", (o["id"],))   # our last message asked about this order
    d, _ = deps()
    r = process_message(app_conn, d, text_msg("HAAN", "wamid.r1"))
    assert f"Order number {o['id']} pakka" in r
    assert app_conn.execute("select status from orders where id=%s", (o["id"],)).fetchone()["status"] == "confirmed"


def _order_needing_confirmation(conn):
    from app.domain.orders import RequestedLine, confirm_order, quote_order
    from app.security.auth import Principal, Role
    cid = known_customer(conn, segment="event")
    p = Principal(0, "x", Role.CUSTOMER, customer_id=cid)
    q = quote_order(conn, p, [RequestedLine("paneer", Decimal(20))], shop_today() + timedelta(days=2))
    return cid, confirm_order(conn, p, q["quote_id"])["id"]


def test_na_then_haan_never_touches_an_older_order(app_conn):
    """Live bug: after "na" to a new read-back and "Aur kuch chahiye", a "haan" confirmed an old order."""
    cid, old = _order_needing_confirmation(app_conn)
    d, _ = deps()
    process_message(app_conn, d, text_msg("kal 1 kilo ghee", "wamid.x1"))
    assert "order nahi lagaya" in process_message(app_conn, d, text_msg("na", "wamid.x2"))
    r = process_message(app_conn, d, text_msg("haan", "wamid.x3"))
    assert "kya chahiye" in r and "pakka" not in r
    assert app_conn.execute("select status, customer_confirmed_at from orders where id = %s", (old,)).fetchone() \
        == {"status": "placed", "customer_confirmed_at": None}
    assert app_conn.execute("select count(*) n from orders where customer_id = %s", (cid,)).fetchone()["n"] == 1


def test_bare_na_does_not_cancel_an_order_nobody_asked_about(app_conn):
    _, old = _order_needing_confirmation(app_conn)
    d, _ = deps()
    process_message(app_conn, d, text_msg("namaste", "wamid.y1"))
    process_message(app_conn, d, text_msg("nahi", "wamid.y2"))
    assert app_conn.execute("select status from orders where id = %s", (old,)).fetchone()["status"] == "placed"


def test_reminder_answer_only_counts_before_the_customer_moves_on(app_conn):
    _, old = _order_needing_confirmation(app_conn)
    app_conn.execute("update reminders set status = 'sent', sent_at = now() - interval '1 hour' "
                     "where order_id = %s and kind = 'reminder_1'", (old,))
    d, _ = deps()
    process_message(app_conn, d, text_msg("namaste", "wamid.z1"))     # chatted after the reminder
    process_message(app_conn, d, text_msg("haan", "wamid.z2"))
    assert app_conn.execute("select status from orders where id = %s", (old,)).fetchone()["status"] == "placed"


def test_non_indian_number_is_refused_politely(app_conn):
    d, _ = deps()
    r = process_message(app_conn, d, text_msg("1 kilo ghee", "wamid.us", frm="14155550100"))
    assert "Bharat" in r


def test_iter_messages_reads_meta_payload():
    payload = {"entry": [{"changes": [{"value": {"contacts": [{"wa_id": PHONE, "profile": {"name": "Sita"}}],
                                                 "messages": [text_msg("hi", "wamid.x")]}}]}]}
    assert list(iter_messages(payload)) == [(text_msg("hi", "wamid.x"), "Sita")]


def test_decode_ogg_to_16k():
    pcm = decode_to_pcm16k(ogg_bytes(1.0))
    assert 15000 < len(pcm) < 17500 and pcm.dtype == np.float32


def test_simulator_end_to_end(client):
    phone = "+919812300777"
    r = client.post("/sim/whatsapp/text", json={"phone": phone, "name": "Sim User", "text": "namaste"})
    assert r.status_code == 200 and "swagat" in r.json()["replies"][0]     # new number: details first
    out = client.get("/sim/whatsapp/outbox", params={"phone": phone}).json()
    assert out["messages"][-1]["text"].startswith("Namaste ji")


def test_webhook_rejects_bad_signature(client, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "whatsapp_app_secret", "s3cret")
    r = client.post("/webhooks/whatsapp", content=b"{}", headers={"X-Hub-Signature-256": "sha256=bad"})
    assert r.status_code == 401
