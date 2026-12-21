"""Observability: JSON logs with a request id, and per-stage timings.

Every log line is one JSON object, so a log tool (Loki, CloudWatch, `jq`) can filter by request_id or
turn_id and chart stt_ms / agent_ms / tts_ms. The request id comes from an incoming X-Request-ID header
(a proxy or Meta may set one) or is generated, and is returned in the response header.
"""
from __future__ import annotations

import contextvars
import json
import logging
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

_STD = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime", "taskName"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
               "level": record.levelname, "logger": record.name, "msg": record.getMessage(),
               "request_id": request_id.get()}
        out.update({k: v for k, v in vars(record).items() if k not in _STD and not k.startswith("_")})
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False, default=str)


def configure_logging(fmt: str = "json", level: str = "INFO") -> None:
    root = logging.getLogger()
    if any(getattr(h, "_janki", False) for h in root.handlers):
        return
    h = logging.StreamHandler()
    h._janki = True
    h.setFormatter(JsonFormatter() if fmt == "json" else
                   logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root.addHandler(h)
    root.setLevel(level)


def new_id() -> str:
    return uuid.uuid4().hex[:16]


class RequestIdMiddleware:
    """Pure ASGI (works for HTTP and WebSocket): sets request_id, echoes it, logs one line per request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.log = logging.getLogger("app.request")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        incoming = dict(scope.get("headers") or []).get(b"x-request-id", b"").decode()[:64]
        rid = incoming if incoming.replace("-", "").isalnum() else new_id()
        token = request_id.set(rid)
        t0, status = time.perf_counter(), {"code": None}

        async def send_with_id(msg: Message) -> None:
            if msg["type"] == "http.response.start":
                status["code"] = msg["status"]
                msg.setdefault("headers", [])
                msg["headers"] = [*msg["headers"], (b"x-request-id", rid.encode())]
            await send(msg)
        try:
            await self.app(scope, receive, send_with_id)
        finally:
            if scope["type"] == "http" and not scope["path"].startswith(("/static", "/health")):
                self.log.info("request", extra={"method": scope["method"], "path": scope["path"],
                                                "status": status["code"],
                                                "ms": round((time.perf_counter() - t0) * 1000, 1)})
            request_id.reset(token)
