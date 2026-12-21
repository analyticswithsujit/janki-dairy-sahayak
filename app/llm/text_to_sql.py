"""Text-to-SQL: question -> SQL (LLM or offline patterns) -> firewall -> least-privilege execution.

Execution (layer 3 of ADR-0001) happens on a *separate* connection in a READ ONLY transaction, as
role nl2sql_reader, with the caller identity set by the server for RLS.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

import psycopg

from app.config import get_settings
from app.db import audit
from app.domain.catalog import normalise
from app.llm.client import LLM
from app.security import sql_firewall
from app.security.auth import Principal, Role

VIEW_DOCS = {
    "v_catalog": "v_catalog(sku, item, name_en, name_hi, unit, price_rupees) -- item in ghee|makhan|butter|paneer|bread",
    "v_stock": "v_stock(sku, item, name_en, unit, stock_qty)",
    "v_orders": ("v_orders(order_id, customer_id, customer_name, segment, locality, status, fulfilment, due_date, "
                 "is_bulk, is_event, total_rupees, advance_required_rupees, advance_paid_rupees, delivery_staff_id, "
                 "created_at) -- status in placed|confirmed|out_for_delivery|fulfilled|cancelled|no_show|released"),
    "v_order_items": "v_order_items(order_id, item, product_name, qty, unit, line_total_rupees)",
    "v_customers": "v_customers(customer_id, name, segment, locality, fulfilled_count, no_show_count, trust_score)",
    "v_daily_sales": "v_daily_sales(date, item, qty) -- units sold per day: walk-in + fulfilled orders",
    "v_upcoming_events": ("v_upcoming_events(date, days_away, event_name, event_name_hi, lead_days, ghee_lift, "
                          "paneer_lift, butter_lift, makhan_lift, bread_lift, date_status) -- next 30 days"),
}

PROMPT = """Write ONE PostgreSQL SELECT for the question. Use only these views:
{schema}
Rules: SELECT only; no other tables; no functions except standard aggregates, date and string functions;
use current_date for 'today'; 'kal' means tomorrow; quantities are kg (bread in packets).
Return only SQL, no explanation.
Examples:
Q: aaj kitne order pending hain?
SQL: SELECT count(*) AS pending_orders FROM v_orders
     WHERE due_date = current_date AND status IN ('placed','confirmed')
Q: pichhle 7 din me kitna ghee bika?
SQL: SELECT sum(qty) AS ghee_kg FROM v_daily_sales
     WHERE item = 'ghee' AND date >= current_date - 7 AND date < current_date
"""


@dataclass
class NLResult:
    ok: bool
    sql: str | None
    rows: list[dict] = field(default_factory=list)
    reason: str = "ok"
    source: str = "rules"


# Offline patterns so the demo works with no LLM. (regex over normalised text, sql, roles)
_PATTERNS: list[tuple[str, str, set[Role]]] = [
    (r"(aaj|today|आज).*(pending|baaki|बाकी)|(pending|baaki).*(aaj|today)",
     "SELECT count(*) AS pending_orders_today FROM v_orders WHERE due_date = current_date "
     "AND status IN ('placed','confirmed')", {Role.SHOPKEEPER, Role.DELIVERY}),
    (r"(kal|tomorrow|कल).*(order|ऑर्डर)",
     "SELECT count(*) AS orders_tomorrow, coalesce(sum(total_rupees), 0) AS value_rupees FROM v_orders "
     "WHERE due_date = current_date + 1 AND status IN ('placed','confirmed')", {Role.SHOPKEEPER}),
    (r"(\w+).*(bika|biki|sold|बिका)",
     "SELECT item, sum(qty) AS qty_last_7_days FROM v_daily_sales WHERE date >= current_date - 7 "
     "AND date < current_date GROUP BY item ORDER BY item", {Role.SHOPKEEPER}),
    (r"(no.?show|nahi aaye|bharosa|trust)",
     "SELECT name, segment, no_show_count, trust_score FROM v_customers WHERE no_show_count > 0 "
     "ORDER BY trust_score ASC LIMIT 5", {Role.SHOPKEEPER}),
    (r"(stock|maal|माल)",
     "SELECT name_en, stock_qty, unit FROM v_stock ORDER BY item", {Role.SHOPKEEPER}),
    (r"(tyohar|tyohaar|festival|shaadi|lagan|त्योहार)",
     "SELECT date, event_name, ghee_lift, paneer_lift FROM v_upcoming_events ORDER BY date LIMIT 5",
     {Role.SHOPKEEPER, Role.CUSTOMER}),
    (r"(price|rate|daam|kitne ka|kitne ki|भाव|दाम)",
     "SELECT name_en, price_rupees, unit FROM v_catalog ORDER BY item, price_rupees", set(Role)),
    (r"(total|kul|kharcha|spent|kitna).*(order|kharid)|(mere|my).*(kitne|how many).*order",
     "SELECT count(*) AS my_orders, coalesce(sum(total_rupees), 0) AS total_rupees FROM v_orders "
     "WHERE status = 'fulfilled'", {Role.CUSTOMER}),
    (r"(delivery|deliveries|aaj ke order)",
     "SELECT order_id, customer_name, locality, status FROM v_orders WHERE due_date = current_date "
     "AND fulfilment = 'delivery' ORDER BY order_id", {Role.DELIVERY, Role.SHOPKEEPER}),
]


def schema_for(role: Role) -> str:
    return "\n".join(VIEW_DOCS[v] for v in sorted(sql_firewall.ROLE_VIEWS[role]))


FIX_PROMPT = """{prompt}
Your previous SQL failed in PostgreSQL.
SQL: {sql}
Error: {error}
Return a corrected single SELECT. Only SQL."""


def generate_sql(llm: LLM, question: str, role: Role, failed: tuple[str, str] | None = None) -> tuple[str | None, str]:
    prompt = PROMPT.format(schema=schema_for(role))
    if failed is not None:
        prompt = FIX_PROMPT.format(prompt=prompt, sql=failed[0], error=failed[1])
    out = llm.chat(prompt, question, temperature=0.0)
    if failed is not None:   # a correction comes only from the LLM, never from the rules fallback
        if not out:
            return None, "llm"
        m = re.search(r"```(?:sql)?\s*(.*?)```", out, flags=re.S)
        return (m.group(1) if m else out).strip().rstrip(";"), "llm"
    if out:
        m = re.search(r"```(?:sql)?\s*(.*?)```", out, flags=re.S)
        return (m.group(1) if m else out).strip().rstrip(";"), "llm"
    t = normalise(question)
    for pattern, sql, roles in _PATTERNS:
        if role in roles and re.search(pattern, t):
            return sql, "rules"
    return None, "rules"


def _jsonable(v):
    if isinstance(v, Decimal):
        return float(v) if v != v.to_integral() else int(v)
    if isinstance(v, date | datetime):
        return v.isoformat()
    return v


def execute_readonly(conn: psycopg.Connection, p: Principal, sql: str) -> list[dict]:
    """Run firewall-approved SQL as nl2sql_reader under RLS. `conn` must be idle; nothing is committed."""
    s = get_settings()
    with conn.transaction(force_rollback=True):
        conn.execute("insert into nl2sql_context (xid, role, customer_id, staff_id) "
                     "values (txid_current(), %s, %s, %s)", (p.role.value, p.customer_id, p.staff_id))
        conn.execute("set transaction_read_only = on")
        conn.execute(f"set local statement_timeout = {int(s.nl2sql_timeout_ms)}")
        conn.execute("select set_config('timezone', %s, true)", (s.shop_timezone,))   # current_date = shop's date
        conn.execute("set local role nl2sql_reader")
        rows = conn.execute(sql).fetchall()
    return [{k: _jsonable(v) for k, v in r.items()} for r in rows]


def correctable(e: psycopg.Error) -> bool:
    """Mistakes the model can fix: syntax, unknown column, bad grouping, type errors (SQLSTATE 42xxx, 22xxx).
    Never a permission error (42501: that is a security boundary, not a typo) and never a timeout."""
    code = e.sqlstate or ""
    return (code.startswith("42") and code != "42501") or code.startswith("22")


def answer(conn: psycopg.Connection, audit_conn: psycopg.Connection, llm: LLM, p: Principal,
           question: str, max_fixes: int = 1) -> NLResult:
    sql, source = generate_sql(llm, question, p.role)
    fixes = 0
    while True:
        if sql is None:
            return NLResult(False, None, reason="no_sql", source=source)
        # Every attempt, the first and any correction, goes through the firewall. A block is final.
        v = sql_firewall.check(sql, p.role, get_settings().nl2sql_max_rows)
        if not v.allowed:
            audit(audit_conn, p.username, p.role, "nl2sql", {"q": question, "sql": sql, "reason": v.reason}, "blocked")
            return NLResult(False, sql, reason=v.reason, source=source)
        try:
            rows = execute_readonly(conn, p, v.sql)
        except psycopg.Error as e:
            msg = (e.diag.message_primary or str(e))[:200]
            audit(audit_conn, p.username, p.role, "nl2sql",
                  {"q": question, "sql": v.sql, "error": msg, "sqlstate": e.sqlstate, "fix": fixes}, "error")
            if source != "llm" or fixes >= max_fixes or not correctable(e):
                return NLResult(False, v.sql, reason="db_error", source=source)
            fixes += 1
            sql, source = generate_sql(llm, question, p.role, failed=(v.sql, msg))
            continue
        audit(audit_conn, p.username, p.role, "nl2sql", {"q": question, "sql": v.sql, "rows": len(rows), "fix": fixes})
        return NLResult(True, v.sql, rows, source=source)
