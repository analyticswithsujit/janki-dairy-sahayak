"""The assistant's turn handler: utterance -> intent -> fixed tool -> grounded reply (ADR-0002)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

import psycopg

from app.db import get_pool
from app.domain import onboarding
from app.domain import orders as order_tools
from app.domain.catalog import load_products
from app.domain.nlu import Parsed, llm_parse, rule_parse
from app.domain.orders import OrderError, RequestedLine
from app.llm import text_to_sql
from app.llm.client import LLM
from app.llm.writer import Reply, phrase
from app.security.auth import Principal, Role
from app.timeutil import shop_today

CHANGE_ADDRESS = re.compile(r"(pata|address|addres)\s*(badl|change|update)|naya\s+pata|पता\s*बदल", re.I)


@dataclass
class TurnResult:
    intent: str
    reply: str
    reply_source: str
    grounded: bool
    data: dict = field(default_factory=dict)


def _pending_quote(conn: psycopg.Connection, customer_id: int) -> dict | None:
    return conn.execute("select id, payload from order_quotes where customer_id = %s and used_order_id is null "
                        "and expires_at > now() order by created_at desc limit 1", (customer_id,)).fetchone()


def _reply(intent: str, r: Reply, data: dict | None = None) -> TurnResult:
    return TurnResult(intent, r.text, r.source, r.grounded, data or {})


def _error(llm: LLM, code: str, intent: str) -> TurnResult:
    return _reply(intent, phrase(llm, "error", {"code": code}), {"error": code})


def _parse(llm: LLM, text: str, products: list[dict], today: date) -> Parsed:
    """Rules first: they are fast, free and tested on everyday phrasings. The LLM (when configured)
    only handles what the rules do not understand, and a failed or empty LLM answer changes nothing."""
    rules = rule_parse(text, products, today)
    if rules.intent != "unknown":
        return rules
    got = llm_parse(llm, text, products, today)
    if got is None or got.intent == "unknown":
        return rules
    if got.intent == "place_order" and not got.lines:
        # The LLM never sees the pending read-back, so "ghar par bhej do" can look like an empty order.
        return Parsed("modify_order", due_date=got.due_date, fulfilment=got.fulfilment, source="llm")
    return got


def handle_turn(conn: psycopg.Connection, llm: LLM, p: Principal, text: str, today: date | None = None,
                language: str = "hinglish", nl2sql_conn: psycopg.Connection | None = None,
                channel: str = "voice") -> TurnResult:
    today = today or shop_today()
    if p.role is Role.CUSTOMER:
        if CHANGE_ADDRESS.search(text):
            conn.execute("update customers set onboarding = 'address', profile_done_at = null where id = %s",
                         (p.customer_id,))
            return TurnResult("onboarding", onboarding.Q_ADDRESS, "template", True)
        if onboarding.needs_details(conn, p.customer_id):
            st = onboarding.step(conn, p.customer_id, text)
            if not (st.done and st.pending_text):
                return TurnResult("onboarding", st.reply, "template", True, {"done": st.done})
            # Details are in: now handle the order they sent first, so they never repeat it.
            r = handle_turn(conn, llm, p, st.pending_text, today, language, nl2sql_conn, channel)
            if r.intent == "unknown" or r.intent == "smalltalk":
                r.reply = "Ab boliye ji, kya chahiye? Jaise 'kal ke liye 2 kilo ghee ghar bhej dena'."
            r.reply = f"{st.reply}\n\n{r.reply}"
            return r
    products = load_products(conn)
    parsed = _parse(llm, text, products, today)
    intent = parsed.intent
    if intent == "place_order" and p.role is not Role.CUSTOMER:
        # Staff never order through the assistant; "kis restaurant ne sabse zyada paneer liya?" names a
        # product but is a question about the data.
        intent = "ask_data"

    if intent in ("confirm", "deny") and p.role is Role.CUSTOMER:
        q = _pending_quote(conn, p.customer_id)
        if q is None and intent == "deny":
            return TurnResult(intent, "Theek hai ji. Jab kuch chahiye, bas boliye.", "template", True)
        if q is None:
            return _error(llm, "no_pending_quote", intent)
        if intent == "deny":
            conn.execute("update order_quotes set expires_at = now() where customer_id = %s "
                         "and used_order_id is null and expires_at > now()", (p.customer_id,))
            return _reply(intent, phrase(llm, "quote_discarded", {}, language))
        try:
            o = order_tools.confirm_order(conn, p, str(q["id"]), channel=channel)
        except OrderError as e:
            return _error(llm, e.code, intent)
        facts = {"id": o["id"], "due_date": o["due_date"].isoformat(),
                 "advance_required_paise": o["advance_required_paise"], "total_paise": o["total_paise"]}
        return _reply("order_confirmed", phrase(llm, "order_confirmed", facts, language), {"order": facts})

    if intent == "modify_order" and p.role is Role.CUSTOMER:
        # "ghar par bhej dijiye" / "parso chahiye" right after a read-back: same items, new day or fulfilment.
        q = _pending_quote(conn, p.customer_id)
        if q is None:
            return _error(llm, "no_pending_quote", intent)
        old = q["payload"]
        try:
            nq = order_tools.quote_order(
                conn, p, [RequestedLine(ln["sku"], Decimal(ln["qty"])) for ln in old["lines"]],
                parsed.due_date or date.fromisoformat(old["due_date"]), parsed.fulfilment or old["fulfilment"],
                today=today)
        except OrderError as e:
            return _error(llm, e.code, intent)
        conn.execute("update order_quotes set expires_at = now() where id = %s", (q["id"],))
        return _reply("quote_readback", phrase(llm, "quote_readback", nq, language), {"quote": nq})

    if intent == "place_order":
        if p.role is not Role.CUSTOMER:
            return _error(llm, "forbidden", intent)
        try:
            q = order_tools.quote_order(conn, p, [RequestedLine(ln.product, ln.qty) for ln in parsed.lines],
                                        parsed.due_date or today, parsed.fulfilment or "pickup", today=today)
        except OrderError as e:
            return _error(llm, e.code, intent)
        return _reply("quote_readback", phrase(llm, "quote_readback", q, language), {"quote": q})

    if intent == "order_status":
        rows = order_tools.list_orders(conn, p, limit=3)
        facts = {"orders": [{"id": r["id"], "status": r["status"], "due_date": r["due_date"].isoformat(),
                             "total_paise": r["total_paise"]} for r in rows]}
        return _reply(intent, phrase(llm, "order_status", facts, language), facts)

    if intent == "cancel_order":
        oid = parsed.order_id
        if oid is None and p.role is Role.CUSTOMER:
            open_ = [r for r in order_tools.list_orders(conn, p, limit=10) if r["status"] in ("placed", "confirmed")]
            oid = open_[0]["id"] if len(open_) == 1 else None
        if oid is None:
            return _error(llm, "not_found", intent)
        try:
            o = order_tools.cancel_order(conn, p, oid)
        except OrderError as e:
            return _error(llm, e.code, intent)
        return _reply(intent, phrase(llm, "order_cancelled", {"id": o["id"]}, language))

    if intent == "ask_data":
        if nl2sql_conn is not None:
            res = text_to_sql.answer(nl2sql_conn, conn, llm, p, text)
        else:
            with get_pool().connection() as c2:
                res = text_to_sql.answer(c2, conn, llm, p, text)
        if not res.ok:
            code = "sql_blocked" if res.reason not in ("no_sql",) else "not_understood"
            if code == "not_understood":
                return _reply(intent, phrase(llm, "not_understood", {}), {"reason": res.reason})
            return _error(llm, code, intent)
        facts = {"rows": res.rows}
        return _reply(intent, phrase(llm, "data_answer", facts, language), {"sql": res.sql, "rows": res.rows})

    if intent == "smalltalk":
        return _reply(intent, phrase(llm, "smalltalk", {}))
    return _reply("unknown", phrase(llm, "not_understood", {}))
