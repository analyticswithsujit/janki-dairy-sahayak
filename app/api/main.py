"""FastAPI application entry point: `uvicorn app.api.main:app --reload`."""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routers import assistant, auth, forecast, orders, shop, voice, wa_sim
from app.config import get_settings
from app.db import close_pool

WEB = Path(__file__).resolve().parents[2] / "web"


@asynccontextmanager
async def lifespan(_: FastAPI):
    s = get_settings()
    if s.app_env == "production" and (s.jwt_secret.startswith("dev-only") or len(s.jwt_secret) < 32):
        raise RuntimeError("Set a random JWT_SECRET of 32+ characters in production")
    yield
    close_pool()


app = FastAPI(title="Janki Dairy Sahayak", version="0.1.0", lifespan=lifespan,
              description="Grandma's trusted taste, now just a voice away. "
                          "Voice ordering for Janki Ghee Bhandar, Patna.")
for r in (auth.router, orders.router, assistant.router, shop.router, forecast.router, voice.router, wa_sim.router):
    app.include_router(r)


@app.get("/healthz", tags=["ops"])
def healthz() -> dict:
    return {"ok": True}


if WEB.exists():
    app.mount("/static", StaticFiles(directory=WEB), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(WEB / "index.html")

    @app.get("/whatsapp-demo", include_in_schema=False)
    def whatsapp_demo() -> FileResponse:
        return FileResponse(WEB / "whatsapp.html")

    @app.get("/sw.js", include_in_schema=False)
    def sw() -> FileResponse:   # service worker must be served from the root scope
        return FileResponse(WEB / "sw.js", media_type="application/javascript")
