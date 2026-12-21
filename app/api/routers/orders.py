from datetime import date

import psycopg
from fastapi import APIRouter, Depends

from app.api.deps import db, order_http_error
from app.api.schemas import ConfirmIn, QuoteIn, StatusIn
from app.domain import orders as tools
from app.domain.orders import OrderError, RequestedLine
from app.security.auth import Principal, Role, current_principal, require_roles
from app.sheets.export import request_sync

router = APIRouter(prefix="/orders", tags=["orders"])


@router.post("/quote")
def quote(body: QuoteIn, p: Principal = Depends(require_roles(Role.CUSTOMER, Role.SHOPKEEPER)),
          conn: psycopg.Connection = Depends(db)) -> dict:
    try:
        return tools.quote_order(conn, p, [RequestedLine(ln.product, ln.qty) for ln in body.lines], body.due_date,
                                 body.fulfilment, body.is_event, body.customer_id)
    except OrderError as e:
        raise order_http_error(e) from e


@router.post("/confirm")
def confirm(body: ConfirmIn, p: Principal = Depends(require_roles(Role.CUSTOMER, Role.SHOPKEEPER)),
            conn: psycopg.Connection = Depends(db)) -> dict:
    try:
        out = tools.confirm_order(conn, p, body.quote_id, body.channel)
        request_sync()
        return out
    except OrderError as e:
        raise order_http_error(e) from e


@router.get("")
def list_(status: str | None = None, due_date: date | None = None, p: Principal = Depends(current_principal),
          conn: psycopg.Connection = Depends(db)) -> list[dict]:
    return tools.list_orders(conn, p, status, due_date)


@router.get("/{order_id}")
def get(order_id: int, p: Principal = Depends(current_principal), conn: psycopg.Connection = Depends(db)) -> dict:
    try:
        return tools.get_order(conn, p, order_id)
    except OrderError as e:
        raise order_http_error(e) from e


@router.post("/{order_id}/cancel")
def cancel(order_id: int, p: Principal = Depends(require_roles(Role.CUSTOMER, Role.SHOPKEEPER)),
           conn: psycopg.Connection = Depends(db)) -> dict:
    try:
        out = tools.cancel_order(conn, p, order_id)
        request_sync()
        return out
    except OrderError as e:
        raise order_http_error(e) from e


@router.post("/{order_id}/status")
def set_status(order_id: int, body: StatusIn, p: Principal = Depends(require_roles(Role.DELIVERY, Role.SHOPKEEPER)),
               conn: psycopg.Connection = Depends(db)) -> dict:
    try:
        out = tools.advance_status(conn, p, order_id, body.status)
        request_sync()
        return out
    except OrderError as e:
        raise order_http_error(e) from e
