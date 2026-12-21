"""Shopkeeper dashboard: alerts, settings, and the WhatsApp webhook."""
import hashlib
import hmac
import json

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from psycopg.types.json import Jsonb

from app.api.deps import db
from app.api.schemas import SettingIn
from app.config import get_settings
from app.db import audit
from app.domain.catalog import load_products
from app.domain.noshow import handle_customer_reply
from app.security.auth import Principal, Role, require_roles

router = APIRouter(tags=["shop"])
shop_only = require_roles(Role.SHOPKEEPER)
EDITABLE = {"no_advance_max_kg", "advance_pct", "advance_round_to_rupees", "trust_min_no_advance",
            "trust_waive_advance", "trust_waive_min_orders", "safety_stock_z"}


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
async def wa_inbound(request: Request, conn: psycopg.Connection = Depends(db)) -> dict:
    """Customer replies HAAN / NAHI to a reminder. Signed by Meta with the app secret."""
    raw = await request.body()
    secret = get_settings().whatsapp_app_secret
    if secret:
        sig = request.headers.get("X-Hub-Signature-256", "")
        good = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, good):
            raise HTTPException(401, "bad signature")
    body = json.loads(raw or b"{}")
    results = []
    for entry in body.get("entry", []):
        for change in entry.get("changes", []):
            for m in change.get("value", {}).get("messages", []):
                if m.get("type") == "text":
                    results.append(handle_customer_reply(conn, "+" + m["from"].lstrip("+"), m["text"]["body"]))
    return {"handled": results}
