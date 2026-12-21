"""Rate limits on login, chat, text-to-SQL, voice sockets and WhatsApp turns."""
import pytest

from app.config import get_settings

pytestmark = pytest.mark.db


@pytest.fixture
def limits(monkeypatch, owner_conn):
    owner_conn.execute("truncate rate_limits")
    owner_conn.commit()
    s = get_settings()

    def set_(**kw):
        for k, v in kw.items():
            monkeypatch.setattr(s, k, v)
    return set_


def test_login_per_ip(client, limits):
    limits(rate_login_per_ip_per_min=3)
    for _ in range(3):
        assert client.post("/auth/login", json={"username": "customer1", "password": "customer@demo"}).status_code == 200
    r = client.post("/auth/login", json={"username": "customer1", "password": "customer@demo"})
    assert r.status_code == 429 and 1 <= int(r.headers["retry-after"]) <= 60
    assert r.json()["detail"]["limit"] == "login_ip"


def test_wrong_passwords_lock_the_account_for_a_while(client, limits):
    limits(rate_login_failures_per_15min=3)
    for _ in range(3):
        assert client.post("/auth/login", json={"username": "customer2", "password": "guess"}).status_code == 401
    # Now even the right password is refused, so guessing cannot continue...
    r = client.post("/auth/login", json={"username": "Customer2 ", "password": "customer@demo"})
    assert r.status_code == 429 and r.json()["detail"]["limit"] == "login_fail"
    # ...but other accounts are not affected, and successful logins are never counted as failures.
    for _ in range(5):
        assert client.post("/auth/login", json={"username": "customer3", "password": "customer@demo"}).status_code == 200


def test_chat_and_ask_per_user(client, limits, customer_h, shop_h):
    limits(rate_turns_per_user_per_min=2, rate_ask_per_user_per_min=1)
    assert client.post("/chat", json={"text": "namaste"}, headers=customer_h).status_code == 200
    assert client.post("/chat", json={"text": "namaste"}, headers=customer_h).status_code == 200
    r = client.post("/chat", json={"text": "namaste"}, headers=customer_h)
    assert r.status_code == 429 and r.json()["detail"]["limit"] == "turn"
    assert client.post("/chat", json={"text": "namaste"}, headers=shop_h).status_code == 200   # per user
    assert client.post("/ask", json={"question": "aaj kitne order"}, headers=shop_h).status_code == 200
    assert client.post("/ask", json={"question": "aaj kitne order"}, headers=shop_h).status_code == 429


def test_unauthenticated_requests_are_rejected_before_counting(client, limits):
    limits(rate_turns_per_user_per_min=1)
    assert client.post("/chat", json={"text": "x"}).status_code == 401


def test_voice_sockets_and_turns(client, limits, customer_h):
    from starlette.websockets import WebSocketDisconnect

    from app.api.main import app
    from app.api.routers import voice
    from app.llm.client import RulesLLM
    from app.voice.tts import SilentTTS
    from tests.test_voice import EnergyVAD, ScriptedSTT, Segmenter
    limits(rate_voice_conn_per_user_per_min=1, rate_turns_per_user_per_min=1)
    app.state.voice_deps = lambda: voice.VoiceDeps(ScriptedSTT(), lambda: Segmenter(EnergyVAD()), SilentTTS(), RulesLLM())
    token = customer_h["Authorization"].split()[1]
    try:
        with client.websocket_connect(f"/ws/voice?token={token}") as ws:
            ws.send_json({"type": "text", "text": "namaste"})
            assert ws.receive_json()["type"] == "reply"
            assert ws.receive_json()["type"] == "tts_end"
            ws.send_json({"type": "text", "text": "namaste"})
            m = ws.receive_json()
            assert m["type"] == "error" and m["error"] == "rate_limited" and m["retry_after_s"] >= 1
        with pytest.raises(WebSocketDisconnect) as e, client.websocket_connect(f"/ws/voice?token={token}") as ws:
            ws.receive_json()
        assert e.value.code == 4429
    finally:
        app.state.voice_deps = None


def test_whatsapp_flood_gets_one_polite_reply_then_silence(app_conn, limits):
    from app.llm.client import RulesLLM
    from app.notify.base import ConsoleNotifier
    from app.whatsapp.inbound import RATE_LIMITED_REPLY, WaDeps, process_message
    from app.whatsapp.media import SimMedia
    limits(rate_turns_per_user_per_min=2)
    app_conn.execute("insert into customers (name, phone, segment, locality) values ('Flood', '+919812388801', 'home', "
                     "'Kurji')")
    d = WaDeps(ConsoleNotifier(), RulesLLM(), lambda: None, SimMedia())
    out = [process_message(app_conn, d, {"from": "919812388801", "id": f"wamid.fl{i}", "type": "text",
                                         "text": {"body": "namaste"}}) for i in range(5)]
    assert out[2] == RATE_LIMITED_REPLY and out[3] is None and out[4] is None
    assert len(d.notifier.sent) == 3
