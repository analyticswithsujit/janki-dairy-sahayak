"""Shopkeeper dashboard: alerts, settings, and the WhatsApp webhook."""
import hashlib
import hmac
import io
import json

import psycopg
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from psycopg.types.json import Jsonb

from app.api.deps import db
from app.api.schemas import SettingIn
from app.config import get_settings
from app.db import audit, transaction
from app.domain.catalog import load_products
from app.security.auth import Principal, Role, require_roles
from app.sheets.export import build_workbook, request_sync
from app.whatsapp.inbound import get_wa_deps, iter_messages, process_message

router = APIRouter(tags=["shop"])
shop_only = require_roles(Role.SHOPKEEPER)
EDITABLE = {"no_advance_max_kg", "advance_pct", "advance_round_to_rupees", "trust_min_no_advance",
            "trust_waive_advance", "trust_waive_min_orders", "safety_stock_z", "delivery_radius_km",
            "regular_min_orders", "regular_min_trust"}


@router.get("/catalog")
def catalog(conn: psycopg.Connection = Depends(db)) -> list[dict]:
    """Public catalog for the PWA and the WhatsApp bio link."""
    return [{k: p[k] for k in ("sku", "item", "name_en", "name_hi", "unit", "price_paise", "min_qty", "qty_step")}
            for p in load_products(conn)]


@router.get("/shop/alerts")
def alerts(p: Principal = Depends(shop_only), conn: psycopg.Connection = Depends(db)) -> list[dict]:
    return conn.execute("select a.*, o.due_date, o.total_paise from shop_alerts a join orders o on o.id = a.order_id "
                        "where a.resolved_at is null order by a.created_at desc limit 50").fetchall()


@router.post("/shop/alerts/{alert_id}/resolve")
def resolve_alert(alert_id: int, p: Principal = Depends(shop_only), conn: psycopg.Connection = Depends(db)) -> dict:
    row = conn.execute("update shop_alerts set resolved_at = now() where id = %s returning id", (alert_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    return {"resolved": alert_id}


@router.get("/shop/customers")
def customers(p: Principal = Depends(shop_only), conn: psycopg.Connection = Depends(db)) -> dict:
    """Customer counts by tier, and the newest customers with their address and delivery reach."""
    tiers = conn.execute("select case when profile_done_at is null then 'jaankari_baaki' else tier end as tier, "
                         "count(*) as n from customer_profile group by 1 order by 1").fetchall()
    newest = conn.execute(
        "select id, name, phone, segment, locality, address, landmark, distance_km, delivers_here, tier, "
        "profile_done_at is not null as details_done, created_at from customer_profile "
        "order by created_at desc, id desc limit 10").fetchall()
    return {"tiers": {r["tier"]: r["n"] for r in tiers}, "newest": newest}


@router.get("/shop/settings")
def get_settings_(p: Principal = Depends(shop_only), conn: psycopg.Connection = Depends(db)) -> list[dict]:
    return conn.execute("select key, value, description from settings order by key").fetchall()


@router.put("/shop/settings/{key}")
def put_setting(key: str, body: SettingIn, p: Principal = Depends(shop_only),
                conn: psycopg.Connection = Depends(db)) -> dict:
    if key not in EDITABLE:
        raise HTTPException(400, f"{key} is not editable here")
    if not isinstance(body.value, int | float) or body.value < 0:
        raise HTTPException(422, "value must be a non-negative number")
    conn.execute("update settings set value = %s, updated_at = now() where key = %s", (Jsonb(body.value), key))
    audit(conn, p.username, p.role, "setting", {"key": key, "value": body.value})
    return {"key": key, "value": body.value}


@router.get("/webhooks/whatsapp")
def wa_verify(mode: str = Query(alias="hub.mode"), token: str = Query(alias="hub.verify_token"),
              challenge: str = Query(alias="hub.challenge")) -> int:
    """Meta webhook verification handshake."""
    expected = get_settings().whatsapp_verify_token
    if mode == "subscribe" and expected and hmac.compare_digest(token, expected):
        return int(challenge)
    raise HTTPException(403)


@router.post("/webhooks/whatsapp")
async def wa_inbound(request: Request, background: BackgroundTasks) -> dict:
    """Inbound WhatsApp messages (orders, voice notes, HAAN/NAHI). Signed by Meta with the app secret.
    Answers 200 at once and processes in the background, because Meta retries slow webhooks."""
    raw = await request.body()
    secret = get_settings().whatsapp_app_secret
    if secret:
        sig = request.headers.get("X-Hub-Signature-256", "")
        good = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, good):
            raise HTTPException(401, "bad signature")
    payload = json.loads(raw or b"{}")
    n = 0
    for m, name in iter_messages(payload):
        background.add_task(_process_one, m, name)
        n += 1
    return {"queued": n}


def _process_one(m: dict, name: str | None) -> None:
    deps = getattr(_app_state, "wa_deps", None) or get_wa_deps()
    with transaction() as conn:
        process_message(conn, deps, m, name)
    request_sync()


class _AppState:
    wa_deps = None


_app_state = _AppState()   # tests and the simulator may swap the WhatsApp dependencies


@router.get("/shop/export.xlsx")
def export_xlsx(p: Principal = Depends(shop_only), conn: psycopg.Connection = Depends(db)) -> Response:
    """Download the shopkeeper's workbook, freshly built from the database."""
    buf = io.BytesIO()
    build_workbook(conn).save(buf)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="janki_orders.xlsx"'})
