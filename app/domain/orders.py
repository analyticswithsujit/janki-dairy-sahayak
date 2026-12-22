"""Fixed order tools. The only code paths that write orders.

quote_order  -> computes everything server-side and stores an order_quotes row (nothing ordered yet)
confirm_order-> turns a quote into an order after the customer's read-back "haan" (idempotent)
cancel_order -> customer may cancel their own open order; shopkeeper any open order
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import psycopg
from psycopg.types.json import Jsonb

from app.db import audit
from app.domain import noshow
from app.domain.catalog import load_products, resolve
from app.domain.policy import Line, PolicySettings, decide_advance, trust_score
from app.security.auth import Principal, Role
from app.timeutil import shop_today

MAX_QTY_PER_LINE = Decimal("200")
OPEN_STATUSES = ("placed", "confirmed")


class OrderError(ValueError):
    """A user-facing validation error. `code` is stable for templates and tests."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


@dataclass(frozen=True)
class RequestedLine:
    product: str            # SKU or spoken alias
    qty: Decimal


def _policy_settings(conn: psycopg.Connection) -> tuple[PolicySettings, dict]:
    rows = {r["key"]: r["value"] for r in conn.execute("select key, value from settings")}
    return PolicySettings.from_rows(rows), rows


def _customer_for(conn: psycopg.Connection, p: Principal, customer_id: int | None) -> dict:
    if p.role is Role.CUSTOMER:
        if customer_id not in (None, p.customer_id):
            raise OrderError("forbidden", "customers can only order for themselves")
        customer_id = p.customer_id
    elif p.role is Role.SHOPKEEPER:
        if customer_id is None:
            raise OrderError("customer_required", "shopkeeper must name the customer")
    else:
        raise OrderError("forbidden", "delivery staff cannot place orders")
    c = conn.execute("select id, name, phone, segment, fulfilled_count, no_show_count from customers where id=%s",
                     (customer_id,)).fetchone()
    if c is None:
        raise OrderError("unknown_customer")
    return c


def quote_order(conn: psycopg.Connection, p: Principal, lines: list[RequestedLine], due_date: date,
                fulfilment: str = "pickup", is_event: bool | None = None,
                customer_id: int | None = None, today: date | None = None) -> dict:
    today = today or shop_today()
    if not lines:
        raise OrderError("empty_order")
    if due_date < today:
        raise OrderError("past_date", str(due_date))
    if fulfilment not in ("pickup", "delivery"):
        raise OrderError("bad_fulfilment", fulfilment)
    cust = _customer_for(conn, p, customer_id)
    products = load_products(conn)
    merged: dict[str, tuple[dict, Decimal]] = {}
    for rl in lines:
        prod = resolve(rl.product, products)
        if prod is None:
            raise OrderError("unknown_product", rl.product)
        step = Decimal(prod["qty_step"])
        qty = (Decimal(rl.qty) / step).quantize(Decimal(1), rounding=ROUND_HALF_UP) * step
        if qty < Decimal(prod["min_qty"]) or qty <= 0:
            raise OrderError("qty_too_small", f"{prod['sku']} min {prod['min_qty']}")
        prev = merged.get(prod["sku"], (prod, Decimal(0)))[1]
        merged[prod["sku"]] = (prod, prev + qty)

    out_lines, total, plines = [], 0, []
    for sku, (prod, qty) in merged.items():
        if qty > MAX_QTY_PER_LINE:
            raise OrderError("qty_too_large", f"{sku} {qty}")
        if due_date == today and qty > Decimal(prod["stock_qty"]):
            raise OrderError("out_of_stock", f"{sku} has {prod['stock_qty']}")
        line_total = int((Decimal(prod["price_paise"]) * qty).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        total += line_total
        out_lines.append({"sku": sku, "product_id": prod["id"], "item": prod["item"], "name_en": prod["name_en"],
                          "name_hi": prod["name_hi"], "qty": str(qty.normalize()), "unit": prod["unit"],
                          "unit_price_paise": prod["price_paise"], "line_total_paise": line_total})
        nam = prod["no_advance_max_qty"]
        plines.append(Line(sku, qty, Decimal(nam) if nam is not None else None))

    # Delivery goes to the saved address, and only inside the delivery radius; otherwise pickup.
    prof = conn.execute("select address, landmark, locality, distance_km, delivers_here from customer_profile "
                        "where id = %s", (cust["id"],)).fetchone()
    delivery_note, address = None, None
    if fulfilment == "delivery":
        if prof["delivers_here"]:
            address = prof["address"] + (f" (landmark: {prof['landmark']})" if prof["landmark"] else "")
        else:
            fulfilment = "pickup"
            delivery_note = {"locality": prof["locality"],
                             "distance_km": str(prof["distance_km"]) if prof["distance_km"] is not None else None,
                             "radius_km": str(conn.execute("select value #>> '{}' as v from settings "
                                                           "where key = 'delivery_radius_km'").fetchone()["v"])}

    event = cust["segment"] == "event" if is_event is None else is_event
    ps, _ = _policy_settings(conn)
    adv = decide_advance(plines, total, event, cust["fulfilled_count"], cust["no_show_count"], ps)
    payload = {
        "customer_id": cust["id"], "customer_name": cust["name"], "due_date": due_date.isoformat(),
        "fulfilment": fulfilment, "delivery_address": address, "delivery_note": delivery_note,
        "is_event": event, "is_bulk": adv.is_bulk, "lines": out_lines,
        "total_paise": total, "advance_required_paise": adv.required_paise, "advance_reasons": adv.reasons,
        "trust_score": trust_score(cust["fulfilled_count"], cust["no_show_count"]),
        "no_advance_max_kg": str(ps.no_advance_max_kg), "advance_pct": str(ps.advance_pct),
    }
    # Only the newest read-back can be accepted: a "haan" must never confirm an older quote.
    conn.execute("update order_quotes set expires_at = now() where customer_id = %s and used_order_id is null "
                 "and expires_at > now()", (cust["id"],))
    qid = conn.execute("insert into order_quotes (customer_id, payload) values (%s, %s) returning id",
                       (cust["id"], Jsonb(payload))).fetchone()["id"]
    audit(conn, p.username, p.role, "quote_order", {"quote_id": str(qid), "total_paise": total})
    return {"quote_id": str(qid), **payload}


def confirm_order(conn: psycopg.Connection, p: Principal, quote_id: str, channel: str = "voice") -> dict:
    q = conn.execute("select * from order_quotes where id = %s for update", (quote_id,)).fetchone()
    if q is None:
        raise OrderError("unknown_quote")
    if p.role is Role.CUSTOMER and q["customer_id"] != p.customer_id:
        raise OrderError("forbidden")
    if p.role is Role.DELIVERY:
        raise OrderError("forbidden")
    if q["used_order_id"] is not None:          # idempotent: a repeated "haan" returns the same order
        return get_order(conn, p, q["used_order_id"])
    if conn.execute("select now() > %s as expired", (q["expires_at"],)).fetchone()["expired"]:
        raise OrderError("quote_expired")
    pl = q["payload"]
    due = date.fromisoformat(pl["due_date"])
    # Re-check stock atomically for same-day orders.
    reserved = due == shop_today()
    if reserved:
        for ln in pl["lines"]:
            ok = conn.execute("update products set stock_qty = stock_qty - %s where id = %s and stock_qty >= %s "
                              "returning id", (ln["qty"], ln["product_id"], ln["qty"])).fetchone()
            if ok is None:
                raise OrderError("out_of_stock", ln["sku"])
    oid = conn.execute(
        """insert into orders (customer_id, status, channel, fulfilment, delivery_address, due_date, is_bulk, is_event,
             total_paise, advance_required_paise, stock_reserved) values (%s,'placed',%s,%s,%s,%s,%s,%s,%s,%s,%s)
           returning id""",
        (pl["customer_id"], channel, pl["fulfilment"], pl.get("delivery_address"), due, pl["is_bulk"], pl["is_event"],
         pl["total_paise"], pl["advance_required_paise"], reserved)).fetchone()["id"]
    with conn.cursor() as cur:
        cur.executemany("insert into order_items (order_id, product_id, qty, unit_price_paise, line_total_paise) "
                        "values (%s,%s,%s,%s,%s)",
                        [(oid, ln["product_id"], ln["qty"], ln["unit_price_paise"], ln["line_total_paise"])
                         for ln in pl["lines"]])
    conn.execute("update order_quotes set used_order_id = %s where id = %s", (oid, quote_id))
    noshow.schedule_for_order(conn, oid)
    audit(conn, p.username, p.role, "confirm_order", {"order_id": oid, "quote_id": quote_id})
    return get_order(conn, p, oid)


def get_order(conn: psycopg.Connection, p: Principal, order_id: int) -> dict:
    o = conn.execute("select o.*, c.name as customer_name from orders o join customers c on c.id=o.customer_id "
                     "where o.id = %s", (order_id,)).fetchone()
    if o is None or not _can_see(p, o):
        raise OrderError("not_found")
    o["lines"] = conn.execute(
        "select p.sku, p.item, p.name_en, p.name_hi, oi.qty, p.unit, oi.unit_price_paise, oi.line_total_paise "
        "from order_items oi join products p on p.id = oi.product_id where oi.order_id = %s order by oi.id",
        (order_id,)).fetchall()
    return o


def list_orders(conn: psycopg.Connection, p: Principal, status: str | None = None, due_date: date | None = None,
                limit: int = 50) -> list[dict]:
    where, args = ["true"], []
    if p.role is Role.CUSTOMER:
        where.append("o.customer_id = %s")
        args.append(p.customer_id)
    elif p.role is Role.DELIVERY:
        where.append("o.delivery_staff_id = %s and o.fulfilment = 'delivery'")
        args.append(p.staff_id)
    if status:
        where.append("o.status = %s")
        args.append(status)
    if due_date:
        where.append("o.due_date = %s")
        args.append(due_date)
    cols = ("o.id, o.status, o.due_date, o.fulfilment, o.total_paise, o.advance_required_paise, "
            "o.advance_paid_paise, c.name as customer_name, c.locality")
    if p.role is not Role.CUSTOMER:
        cols += ", c.phone, coalesce(o.delivery_address, c.address) as address, c.landmark"
    return conn.execute(f"select {cols} from orders o join customers c on c.id = o.customer_id "
                        f"where {' and '.join(where)} order by o.due_date desc, o.id desc limit %s",
                        (*args, min(limit, 200))).fetchall()


def cancel_order(conn: psycopg.Connection, p: Principal, order_id: int) -> dict:
    o = get_order(conn, p, order_id)
    if p.role is Role.DELIVERY:
        raise OrderError("forbidden")
    if o["status"] not in OPEN_STATUSES:
        raise OrderError("not_cancellable", o["status"])
    conn.execute("update orders set status='cancelled', updated_at=now() where id=%s", (order_id,))
    conn.execute("update reminders set status='skipped' where order_id=%s and status='pending'", (order_id,))
    audit(conn, p.username, p.role, "cancel_order", {"order_id": order_id})
    return get_order(conn, p, order_id)


DELIVERY_TRANSITIONS = {"confirmed": "out_for_delivery", "placed": "out_for_delivery",
                        "out_for_delivery": "fulfilled"}


def advance_status(conn: psycopg.Connection, p: Principal, order_id: int, new_status: str) -> dict:
    """Delivery boy: placed/confirmed -> out_for_delivery -> fulfilled. Shopkeeper: any open transition."""
    o = get_order(conn, p, order_id)
    if p.role is Role.CUSTOMER:
        raise OrderError("forbidden")
    if p.role is Role.DELIVERY and DELIVERY_TRANSITIONS.get(o["status"]) != new_status:
        raise OrderError("bad_transition", f"{o['status']} -> {new_status}")
    if p.role is Role.SHOPKEEPER and o["status"] not in (*OPEN_STATUSES, "out_for_delivery"):
        raise OrderError("bad_transition", f"{o['status']} -> {new_status}")
    conn.execute("update orders set status=%s, updated_at=now() where id=%s", (new_status, order_id))
    if new_status == "fulfilled":
        conn.execute("update customers set fulfilled_count = fulfilled_count + 1 where id=%s", (o["customer_id"],))
    elif new_status == "no_show":
        conn.execute("update customers set no_show_count = no_show_count + 1 where id=%s", (o["customer_id"],))
    if new_status not in OPEN_STATUSES:
        conn.execute("update reminders set status='skipped' where order_id=%s and status='pending'", (order_id,))
    audit(conn, p.username, p.role, "order_status", {"order_id": order_id, "to": new_status})
    return get_order(conn, p, order_id)


def _can_see(p: Principal, o: dict) -> bool:
    if p.role is Role.SHOPKEEPER:
        return True
    if p.role is Role.CUSTOMER:
        return o["customer_id"] == p.customer_id
    return o["delivery_staff_id"] == p.staff_id
