"""Review finding 5: readiness, request ids, JSON logs with stage timings."""
import json
import logging

import pytest

from app.obs import JsonFormatter, request_id


@pytest.mark.db
def test_ready_checks_db_role_and_migrations(client):
    r = client.get("/health/ready")
    assert r.json()["info"]["llm"] == "rules" and "version" in r.json()["info"]
    assert r.status_code == 200 and r.json()["ready"] is True
    c = r.json()["checks"]
    assert c["database"] and c["nl2sql_reader_role"] and c["migrations_pending"] == []
    assert client.get("/health/live").json() == {"ok": True}


@pytest.mark.db
def test_not_ready_when_a_migration_is_missing(client, tmp_path, monkeypatch):
    from app.api import main
    (tmp_path / "999_future.sql").write_text("select 1;")
    monkeypatch.setattr(main, "MIGRATIONS", tmp_path)
    r = client.get("/health/ready")
    assert r.status_code == 503 and r.json()["checks"]["migrations_pending"] == ["999_future"]


@pytest.mark.db
def test_not_ready_when_the_database_is_down(client, monkeypatch):
    from app.api import main

    def down():
        raise OSError("connection refused")
    monkeypatch.setattr(main, "get_pool", down)
    r = client.get("/health/ready")
    assert r.status_code == 503 and r.json()["checks"]["database"] is False


@pytest.mark.db
def test_request_id_is_generated_or_passed_through(client):
    assert len(client.get("/catalog").headers["x-request-id"]) == 16
    assert client.get("/catalog", headers={"X-Request-ID": "abc-123"}).headers["x-request-id"] == "abc-123"
    assert client.get("/catalog", headers={"X-Request-ID": "bad id; drop"}).headers["x-request-id"] != "bad id; drop"


def test_json_log_line_carries_request_id_and_timings():
    token = request_id.set("req42")
    try:
        rec = logging.LogRecord("app.voice", logging.INFO, __file__, 1, "voice_turn", (), None)
        rec.turn_id, rec.stt_ms, rec.agent_ms, rec.tts_ms = "t1", 820, 140, 1900
        line = json.loads(JsonFormatter().format(rec))
    finally:
        request_id.reset(token)
    assert line["msg"] == "voice_turn" and line["request_id"] == "req42"
    assert (line["turn_id"], line["stt_ms"], line["agent_ms"], line["tts_ms"]) == ("t1", 820, 140, 1900)


@pytest.mark.db
def test_voice_turn_is_logged_with_stage_timings(client, customer_h, caplog):
    from app.api.main import app
    from app.api.routers import voice
    from app.llm.client import RulesLLM
    from app.voice.tts import SilentTTS
    from tests.test_voice import EnergyVAD, ScriptedSTT, Segmenter
    caplog.set_level(logging.INFO, logger="app.api.routers.voice")
    app.state.voice_deps = lambda: voice.VoiceDeps(ScriptedSTT(), lambda: Segmenter(EnergyVAD()), SilentTTS(), RulesLLM())
    token = customer_h["Authorization"].split()[1]
    try:
        with client.websocket_connect(f"/ws/voice?token={token}") as ws:
            ws.send_json({"type": "text", "text": "namaste"})
            ws.receive_json(), ws.receive_json()
    finally:
        app.state.voice_deps = None
    turns = [r for r in caplog.records if r.getMessage() == "voice_turn"]
    assert turns and turns[0].intent == "smalltalk" and turns[0].outcome == "spoken"
    assert isinstance(turns[0].agent_ms, int) and turns[0].tts_ms >= 0 and len(turns[0].turn_id) == 16


@pytest.mark.db
def test_readyz_alias(client):
    assert client.get("/readyz").json()["ready"] is True
