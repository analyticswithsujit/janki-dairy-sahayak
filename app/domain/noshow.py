"""No-show engine: reminder schedule, customer replies, call-to-confirm alerts and auto-release.

Timeline (times are settings, shop timezone):
  D-1 reminder_1 -> D-1 reminder_2 (if no reply) -> D-0 call_alert (script + wa.me) -> D-0 auto_release
Reminders live in an outbox table and are processed by `run_due()`, so a crash never double-sends.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import psycopg

from app.llm.client import LLM
from app.llm.writer import phrase, template
from app.notify.base import Message, Notifier, wa_me_link
from app.timeutil import shop_today

KINDS = ("reminder_1", "reminder_2", "call_alert", "auto_release")
_TIME_KEYS = {"reminder_1": ("reminder_1_time", -1), "reminder_2": ("reminder_2_time", -1),
              "call_alert": ("call_alert_time", 0), "auto_release": ("auto_release_time", 0)}

YES = re.compile(r"^\s*(haan|han|ha|haa|yes|y|ok|okay|confirm|pakka|हाँ|हां|हा|जी)\b", re.I)
NO = re.compile(r"^\s*(nahi|nahin|no|n|cancel|नहीं|नही|ना)\b", re.I)


def needs_follow_up(order: dict) -> bool:
    return bool(order["is_bulk"] or order["is_event"] or order["advance_required_paise"] > 0)


def _settings(conn: psycopg.Connection) -> dict:
    return {r["key"]: r["value"] for r in conn.execute("select key, value from settings")}


def schedule_for_order(conn: psycopg.Connection, order_id: int, now: datetime | None = None) -> int:
    """Create outbox rows for an order that needs follow-up. Returns how many were scheduled."""
    o = conn.execute("select * from orders where id = %s", (order_id,)).fetchone()
    if o is None or not needs_follow_up(o) or o["status"] not in ("placed", "confirmed"):
        return 0
    st = _settings(conn)
    tz = ZoneInfo(st["timezone"])
    now = now or datetime.now(tz)
    if o["due_date"] <= now.astimezone(tz).date():
        return 0  # placed for today: the customer just confirmed by voice, no reminder needed
    n = 0
    for kind in KINDS:
        key, offset = _TIME_KEYS[kind]
        hh, mm = map(int, str(st[key]).split(":"))
        due_at = datetime.combine(o["due_date"] + timedelta(days=offset), time(hh, mm), tz)
        status = "pending" if due_at > now or kind in ("call_alert", "auto_release") else "skipped"
        n += conn.execute("insert into reminders (order_id, kind, due_at, status) values (%s,%s,%s,%s) "
                          "on conflict (order_id, kind) do nothing", (order_id, kind, due_at, status)).rowcount
    return n


def order_facts(conn: psycopg.Connection, order_id: int) -> dict:
    o = conn.execute("select o.*, c.name as customer_name, c.phone, c.language from orders o "
                     "join customers c on c.id = o.customer_id where o.id = %s", (order_id,)).fetchone()
    lines = conn.execute("select p.name_en, p.name_hi, oi.qty, p.unit, oi.line_total_paise from order_items oi "
                         "join products p on p.id = oi.product_id where oi.order_id = %s order by oi.id",
                         (order_id,)).fetchall()
    return {"order_id": o["id"], "customer_name": o["customer_name"], "phone": o["phone"],
            "language": o["language"], "due_date": o["due_date"].isoformat(), "status": o["status"],
            "total_paise": o["total_paise"], "advance_required_paise": o["advance_required_paise"],
            "advance_paid_paise": o["advance_paid_paise"],
            "confirmed": o["customer_confirmed_at"] is not None,
            "lines": [{"name_en": ln["name_en"], "name_hi": ln["name_hi"], "qty": str(ln["qty"].normalize()),
                       "unit": ln["unit"], "line_total_paise": ln["line_total_paise"]} for ln in lines]}


def run_due(conn: psycopg.Connection, notifier: Notifier, llm: LLM, now: datetime | None = None,
            batch: int = 100) -> dict[str, int]:
    """Process due outbox rows. Safe to run concurrently (SKIP LOCKED) and repeatedly."""
    now = now or datetime.now(ZoneInfo("Asia/Kolkata"))
    rows = conn.execute("select * from reminders where status = 'pending' and due_at <= %s "
                        "order by due_at, id limit %s for update skip locked", (now, batch)).fetchall()
    counts = {"sent": 0, "skipped": 0, "failed": 0}
    for r in rows:
        f = order_facts(conn, r["order_id"])
        open_ = f["status"] in ("placed", "confirmed")
        if not open_ or f["confirmed"] or (r["kind"] == "auto_release" and f["advance_paid_paise"] > 0):
            _mark(conn, r["id"], "skipped")
            counts["skipped"] += 1
            continue
        if r["kind"] in ("reminder_1", "reminder_2"):
            text = template("reminder", f)
            res = notifier.send(Message(f["phone"], "order_reminder",
                                        [f["customer_name"], str(f["order_id"]), f["due_date"]], text,
                                        "en" if f["language"] == "en" else "hi"))
            if not res.ok:
                conn.execute("update reminders set attempts = attempts + 1, last_error = %s, "
                             "status = case when attempts + 1 >= 3 then 'failed' else 'pending' end where id = %s",
                             (res.error, r["id"]))
                counts["failed"] += 1
                continue
        elif r["kind"] == "call_alert":
            create_call_alert(conn, llm, f)
        elif r["kind"] == "auto_release":
            conn.execute("update orders set status = 'released', updated_at = now() where id = %s", (f["order_id"],))
            conn.execute("update customers set no_show_count = no_show_count + 1 "
                         "where id = (select customer_id from orders where id = %s)", (f["order_id"],))
            conn.execute("insert into shop_alerts (order_id, kind, title) values (%s, 'auto_released', %s) "
                         "on conflict do nothing",
                         (f["order_id"], f"Order {f['order_id']} released: no confirmation from "
                                         f"{f['customer_name']}"))
        _mark(conn, r["id"], "sent")
        counts["sent"] += 1
    return counts


def create_call_alert(conn: psycopg.Connection, llm: LLM, f: dict) -> None:
    reply = phrase(llm, "call_script", f, language="hinglish")   # warm script, numbers checked
    msg = template("reminder", f)
    conn.execute(
        "insert into shop_alerts (order_id, kind, title, call_script, wa_me_link) values (%s,'call_to_confirm',%s,%s,%s) "
        "on conflict (order_id, kind) do nothing",
        (f["order_id"], f"Call {f['customer_name']} to confirm order {f['order_id']}", reply.text,
         wa_me_link(f["phone"], msg)))


def _mark(conn: psycopg.Connection, rid: int, status: str) -> None:
    conn.execute("update reminders set status = %s, sent_at = case when %s = 'sent' then now() end where id = %s",
                 (status, status, rid))


def awaiting_reminder_reply(conn: psycopg.Connection, phone: str, current_message_id: str) -> int | None:
    """The order a bare HAAN/NAHI answers, or None.

    Only when our most recent message to this number was a reminder about that order: a reminder
    sent after the customer's previous message. Otherwise "haan" answers the chat ("Aur kuch
    chahiye?"), never an older order the customer is not looking at.
    """
    r = conn.execute(
        "select r.order_id from reminders r join orders o on o.id = r.order_id "
        "join customers c on c.id = o.customer_id "
        "where c.phone = %s and r.kind in ('reminder_1','reminder_2') and r.status = 'sent' "
        "and o.status in ('placed','confirmed') and o.customer_confirmed_at is null "
        "and r.sent_at > coalesce((select max(w.received_at) from wa_inbound w "
        "                          where w.from_phone = %s and w.message_id <> %s), '-infinity') "
        "order by r.sent_at desc limit 1", (phone, phone, current_message_id)).fetchone()
    return r["order_id"] if r else None


def customer_reply(conn: psycopg.Connection, phone: str, text: str,
                   today: date | None = None, order_id: int | None = None) -> tuple[str, int | None]:
    """WhatsApp reply HAAN/NAHI -> confirm or cancel an open order awaiting confirmation: `order_id`
    when given (the order the last reminder asked about), else the nearest one.
    Returns (outcome, order_id) with outcome in confirmed | cancelled | unclear | no_open_order."""
    today = today or shop_today()
    o = conn.execute(
        "select o.id from orders o join customers c on c.id = o.customer_id where c.phone = %s "
        "and o.status in ('placed','confirmed') and o.customer_confirmed_at is null and o.due_date >= %s "
        "and (o.is_bulk or o.is_event or o.advance_required_paise > 0) and (%s::bigint is null or o.id = %s) "
        "order by o.due_date, o.id limit 1",
        (phone, today, order_id, order_id)).fetchone()
    if o is None:
        return "no_open_order", None
    if YES.search(text):
        conn.execute("update orders set customer_confirmed_at = now(), status = 'confirmed', updated_at = now() "
                     "where id = %s", (o["id"],))
        conn.execute("update reminders set status='skipped' where order_id=%s and status='pending'", (o["id"],))
        conn.execute("update shop_alerts set resolved_at = now() where order_id=%s and resolved_at is null",
                     (o["id"],))
        return "confirmed", o["id"]
    if NO.search(text):
        conn.execute("update orders set status = 'cancelled', updated_at = now() where id = %s", (o["id"],))
        conn.execute("update reminders set status='skipped' where order_id=%s and status='pending'", (o["id"],))
        return "cancelled", o["id"]
    return "unclear", o["id"]


def handle_customer_reply(conn: psycopg.Connection, phone: str, text: str, today: date | None = None) -> str:
    return customer_reply(conn, phone, text, today)[0]
