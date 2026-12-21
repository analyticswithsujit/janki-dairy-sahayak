"""Local WhatsApp simulator (development only; returns 404 when APP_ENV=production).

It builds the exact payloads Meta sends to /webhooks/whatsapp and runs them through the same
processing code, so you can order by text or voice note without a Meta account. Replies are read
from the console notifier's outbox. Open http://localhost:8000/whatsapp-demo
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.config import get_settings
from app.db import transaction
from app.domain.noshow import run_due
from app.llm.client import get_llm
from app.notify import get_notifier
from app.sheets.export import request_sync
from app.whatsapp.inbound import sim_media

router = APIRouter(prefix="/sim", tags=["simulator (dev only)"])
MAX_VOICE_BYTES = 2_000_000


def dev_only() -> None:
    if get_settings().app_env == "production":
        raise HTTPException(404)


class SimText(BaseModel):
    phone: str = Field(pattern=r"^\+?\d{10,13}$")
    name: str = Field(default="Demo customer", max_length=80)
    text: str = Field(min_length=1, max_length=500)


class SimTick(BaseModel):
    at: datetime


def _payload(phone: str, name: str, message: dict) -> dict:
    wa_id = phone.lstrip("+")
    message = {"from": wa_id, "id": f"wamid.SIM{uuid.uuid4().hex}", "timestamp": str(int(time.time())), **message}
    return {"object": "whatsapp_business_account", "entry": [{"id": "SIM", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp", "metadata": {"display_phone_number": "919000000000", "phone_number_id": "SIM"},
        "contacts": [{"profile": {"name": name}, "wa_id": wa_id}], "messages": [message]}}]}]}


def _deliver(payload: dict) -> list[str | None]:
    # Same path as the real webhook, minus the HTTP signature check.
    from app.api.routers.shop import _app_state
    from app.whatsapp.inbound import get_wa_deps, iter_messages, process_message
    deps = _app_state.wa_deps or get_wa_deps()
    out = []
    for m, name in iter_messages(payload):
        with transaction() as conn:
            out.append(process_message(conn, deps, m, name))
    request_sync()
    return out


@router.post("/whatsapp/text", dependencies=[Depends(dev_only)])
def sim_text(body: SimText) -> dict:
    p = _payload(body.phone, body.name, {"type": "text", "text": {"body": body.text}})
    return {"payload": p, "replies": _deliver(p)}


@router.post("/whatsapp/voice", dependencies=[Depends(dev_only)])
async def sim_voice(phone: str = Form(...), name: str = Form("Demo customer"), file: UploadFile = File(...)) -> dict:
    data = await file.read()
    if len(data) > MAX_VOICE_BYTES:
        raise HTTPException(413, "voice note too large")
    mid = sim_media().put(data)
    p = _payload(phone, name, {"type": "audio", "audio": {"id": mid, "mime_type": file.content_type or "audio/ogg"}})
    return {"payload": p, "replies": _deliver(p)}


@router.get("/whatsapp/outbox", dependencies=[Depends(dev_only)])
def sim_outbox(phone: str, after: int = 0) -> dict:
    """Messages the shop sent to this phone (replies, reminders), from the console notifier."""
    sent = getattr(get_notifier(), "sent", [])
    want = "+" + phone.lstrip("+")
    msgs = [{"i": i, "text": m.text, "template": m.template} for i, m in enumerate(sent) if m.to_phone == want and i >= after]
    return {"messages": msgs, "next": len(sent)}


@router.get("/whatsapp/customers", dependencies=[Depends(dev_only)])
def sim_customers() -> list[dict]:
    with transaction() as conn:
        rows = conn.execute(
            "(select c.name, c.phone, 'has an order needing confirmation' as note from customers c "
            " join orders o on o.customer_id = c.id where o.status = 'placed' and o.customer_confirmed_at is null "
            " and (o.is_bulk or o.is_event) and o.due_date > current_date order by o.due_date limit 4) "
            "union all (select name, phone, segment from customers order by id limit 4)").fetchall()
    return rows


@router.post("/jobs/tick", dependencies=[Depends(dev_only)])
def sim_tick(body: SimTick) -> dict:
    """Time travel: run the reminder job as if the clock were `at` (shop time)."""
    at = body.at if body.at.tzinfo else body.at.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
    with transaction() as conn:
        counts = run_due(conn, get_notifier(), get_llm(), now=at)
    request_sync()
    return counts
