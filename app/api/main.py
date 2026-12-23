"""FastAPI application entry point: `uvicorn app.api.main:app --reload`."""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routers import assistant, auth, forecast, orders, shop, voice, wa_sim
from app.config import get_settings
from app.db import close_pool, get_pool
from app.obs import RequestIdMiddleware, configure_logging

MIGRATIONS = Path(__file__).resolve().parents[2] / "db" / "migrations"

WEB = Path(__file__).resolve().parents[2] / "web"


@asynccontextmanager
async def lifespan(_: FastAPI):
    s = get_settings()
    configure_logging(s.log_format, s.log_level)
    if s.preload_stt:
        import threading

        from app.voice.stt import get_stt
        threading.Thread(target=get_stt, name="preload-stt", daemon=True).start()
    if s.app_env == "production" and (s.jwt_secret.startswith("dev-only") or len(s.jwt_secret) < 32):
        raise RuntimeError("Set a random JWT_SECRET of 32+ characters in production")
    yield
    close_pool()


app = FastAPI(title="Janki Dairy Sahayak", version="0.3.0", lifespan=lifespan,
              description="Grandma's trusted taste, now just a voice away. "
                          "Voice ordering for Janki Ghee Bhandar, Patna.")
for r in (auth.router, orders.router, assistant.router, shop.router, forecast.router, voice.router, wa_sim.router):
    app.include_router(r)
app.add_middleware(RequestIdMiddleware)


@app.get("/healthz", tags=["ops"])
@app.get("/health/live", tags=["ops"])
def healthz() -> dict:
    """Liveness: the process is up. Never touches the database, so a DB outage does not restart pods."""
    return {"ok": True}


@app.get("/health/ready", tags=["ops"])
@app.get("/readyz", tags=["ops"])
def ready() -> JSONResponse:
    """Readiness: send traffic here only if the database answers, the text-to-SQL role exists, and every
    migration in the image has been applied."""
    checks: dict[str, object] = {}
    try:
        with get_pool().connection(timeout=2) as conn:
            conn.execute("select 1")
            checks["database"] = True
            checks["nl2sql_reader_role"] = conn.execute(
                "select exists (select 1 from pg_roles where rolname = 'nl2sql_reader') as ok").fetchone()["ok"]
            applied = {r["version"] for r in conn.execute("select version from schema_migrations")}
            missing = sorted(p.stem for p in MIGRATIONS.glob("*.sql") if p.stem not in applied)
            checks["migrations_pending"] = missing
            conn.rollback()
    except Exception as e:  # any failure means "not ready"
        checks["database"] = False
        checks["error"] = type(e).__name__
    ok = checks.get("database") is True and checks.get("nl2sql_reader_role") is True \
        and not checks.get("migrations_pending")
    s = get_settings()
    info = {"version": app.version, "llm": s.llm_provider, "stt": s.stt_provider}   # which engines run; no secrets
    return JSONResponse({"ready": ok, "checks": checks, "info": info}, status_code=200 if ok else 503)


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
