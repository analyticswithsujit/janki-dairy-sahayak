import psycopg
from fastapi import APIRouter, Depends

from app.api.deps import db, llm
from app.api.schemas import AskIn, ChatIn, ChatOut
from app.db import get_pool
from app.domain.agent import handle_turn
from app.llm import text_to_sql
from app.llm.client import LLM
from app.security.auth import Principal
from app.security.ratelimit import per_user
from app.sheets.export import request_sync

router = APIRouter(tags=["assistant"])


@router.post("/chat", response_model=ChatOut)
def chat(body: ChatIn, p: Principal = Depends(per_user("turn")), conn: psycopg.Connection = Depends(db),
         model: LLM = Depends(llm)) -> ChatOut:
    r = handle_turn(conn, model, p, body.text, language=body.language, channel="chat")
    if r.intent in ("order_confirmed", "cancel_order"):
        request_sync()
    return ChatOut(intent=r.intent, reply=r.reply, reply_source=r.reply_source, grounded=r.grounded, data=r.data)


@router.post("/ask")
def ask(body: AskIn, p: Principal = Depends(per_user("ask")), conn: psycopg.Connection = Depends(db),
        model: LLM = Depends(llm)) -> dict:
    """Raw text-to-SQL endpoint (returns the checked SQL and rows). Useful for evals and the dashboard."""
    with get_pool().connection() as c2:
        r = text_to_sql.answer(c2, conn, model, p, body.question)
    return {"ok": r.ok, "sql": r.sql, "rows": r.rows, "reason": r.reason, "source": r.source}
