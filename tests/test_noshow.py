"""Simulates the full no-show timeline with a frozen clock."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app.domain import noshow
from app.domain.orders import RequestedLine, confirm_order, quote_order
from app.llm.client import RulesLLM
from app.notify.base import ConsoleNotifier
from app.security.auth import Principal, Role
from app.timeutil import shop_today

pytestmark = pytest.mark.db
IST = ZoneInfo("Asia/Kolkata")
DUE = shop_today() + timedelta(days=3)


def at(d: date, hh: int, mm: int = 5) -> datetime:
    return datetime.combine(d, time(hh, mm), IST)


@pytest.fixture
def bulk_order(app_conn):
    cid = app_conn.execute("insert into customers (name, phone, segment, locality) values "
                           "('Sunita Devi', '+919811100001', 'event', 'Danapur') returning id").fetchone()["id"]
    p = Principal(999, "sunita", Role.CUSTOMER, customer_id=cid)
    q = quote_order(app_conn, p, [RequestedLine("paneer", Decimal(20)), RequestedLine("ghee", Decimal(5))], DUE)
    o = confirm_order(app_conn, p, q["quote_id"])
    return o, cid


def test_full_escalation_ends_in_auto_release(app_conn, bulk_order):
    o, cid = bulk_order
    n = ConsoleNotifier()
    run = lambda t: noshow.run_due(app_conn, n, RulesLLM(), now=t)  # noqa: E731

    assert run(at(DUE - timedelta(days=1), 9)) == {"sent": 0, "skipped": 0, "failed": 0}
    run(at(DUE - timedelta(days=1), 10))
    assert len(n.sent) == 1 and "HAAN" in n.sent[0].text and n.sent[0].to_phone == "+919811100001"
    run(at(DUE - timedelta(days=1), 18))
    assert len(n.sent) == 2

    run(at(DUE, 8))
    alert = app_conn.execute("select * from shop_alerts where order_id=%s and kind='call_to_confirm'",
                             (o["id"],)).fetchone()
    assert alert["wa_me_link"].startswith("https://wa.me/919811100001?text=")
    assert "Sunita Devi ji" in alert["call_script"] and "₹" in alert["call_script"]

    run(at(DUE, 12))
    row = app_conn.execute("select o.status, c.no_show_count from orders o join customers c on c.id=o.customer_id "
                           "where o.id=%s", (o["id"],)).fetchone()
    assert row == {"status": "released", "no_show_count": 1}


def test_haan_reply_stops_the_escalation(app_conn, bulk_order):
    o, _ = bulk_order
    n = ConsoleNotifier()
    noshow.run_due(app_conn, n, RulesLLM(), now=at(DUE - timedelta(days=1), 10))
    assert noshow.handle_customer_reply(app_conn, "+919811100001", "Haan ji, pakka") == "confirmed"
    noshow.run_due(app_conn, n, RulesLLM(), now=at(DUE, 13))
    assert len(n.sent) == 1
    assert app_conn.execute("select status from orders where id=%s", (o["id"],)).fetchone()["status"] == "confirmed"
    assert not app_conn.execute("select 1 from shop_alerts where order_id=%s", (o["id"],)).fetchall()


def test_paid_advance_is_never_auto_released(app_conn, bulk_order):
    o, _ = bulk_order
    app_conn.execute("update orders set advance_paid_paise = advance_required_paise where id=%s", (o["id"],))
    noshow.run_due(app_conn, ConsoleNotifier(), RulesLLM(), now=at(DUE, 13))
    assert app_conn.execute("select status from orders where id=%s", (o["id"],)).fetchone()["status"] == "placed"


def test_nahi_reply_cancels(app_conn, bulk_order):
    o, _ = bulk_order
    assert noshow.handle_customer_reply(app_conn, "+919811100001", "nahi") == "cancelled"


def test_whatsapp_payload_uses_template():
    from app.notify.base import Message
    from app.notify.whatsapp_cloud import WhatsAppCloudNotifier
    w = WhatsAppCloudNotifier("t", "123")
    body = w.build_payload(Message("+919811100001", "order_reminder", ["Sunita", "7", "2026-12-21"], "x"))
    assert body["to"] == "919811100001" and body["template"]["name"] == "order_reminder"
    assert [p["text"] for p in body["template"]["components"][0]["parameters"]] == ["Sunita", "7", "2026-12-21"]
