"""Review finding 4: LLM calls retry transient failures and log; text-to-SQL corrects one DB error, never a block."""
import logging

import httpx
import pytest

from app.llm import text_to_sql
from app.llm.client import OpenAICompatLLM
from app.security.auth import Principal, Role


def ok(text="namaste"):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


def scripted(monkeypatch, responses):
    calls = []

    def fake_post(url, **kw):
        calls.append(kw["timeout"])
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        r.request = httpx.Request("POST", url)
        return r
    monkeypatch.setattr(httpx, "post", fake_post)
    return calls


def llm():
    slept = []
    return OpenAICompatLLM("http://llm", "qwen3:8b", sleep=slept.append, timeout_s=20), slept


def test_retries_5xx_and_timeouts_then_succeeds(monkeypatch):
    calls = scripted(monkeypatch, [httpx.Response(503), httpx.ReadTimeout("slow"), ok("<think>x</think>ji")])
    c, slept = llm()
    assert c.chat("s", "u") == "ji"
    assert len(calls) == 3 and len(slept) == 2 and c.stats == {"calls": 1, "failures": 0, "retries": 2}
    assert slept[0] < slept[1]                                # exponential backoff (with jitter)


def test_honours_retry_after_on_429(monkeypatch):
    scripted(monkeypatch, [httpx.Response(429, headers={"retry-after": "3"}), ok()])
    c, slept = llm()
    assert c.chat("s", "u") == "namaste" and 2.4 <= slept[0] <= 3.6


def test_client_errors_and_bad_replies_are_not_retried_but_logged(monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    calls = scripted(monkeypatch, [httpx.Response(401)])
    c, slept = llm()
    assert c.chat("s", "u") is None and len(calls) == 1 and slept == []
    scripted(monkeypatch, [httpx.Response(200, json={"oops": 1})])
    assert c.chat("s", "u") is None and c.stats["failures"] == 2
    kinds = [r.kind for r in caplog.records if hasattr(r, "kind")]
    assert kinds == ["http_error", "bad_response"]
    assert any("falling back" in r.message for r in caplog.records)


def test_gives_up_after_max_retries(monkeypatch):
    calls = scripted(monkeypatch, [httpx.ConnectError("down")] * 3)
    c, slept = llm()
    assert c.chat("s", "u") is None and len(calls) == 3 and len(slept) == 2


# ---- text-to-SQL self-correction ----
class SQLLLM:
    name = "fake"

    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    def chat(self, system, user, json_mode=False, temperature=0.2):
        self.prompts.append(system)
        return self.answers.pop(0) if self.answers else None


SHOP = Principal(0, "shop", Role.SHOPKEEPER)
CUST = Principal(0, "c", Role.CUSTOMER, customer_id=3)


@pytest.mark.db
def test_one_correction_after_a_db_error(app_conn):
    fake = SQLLLM("SELECT count(*) AS n FROM v_orders WHERE nope = 1",
                  "SELECT count(*) AS n FROM v_orders WHERE status = 'placed'")
    r = text_to_sql.answer(app_conn, app_conn, fake, SHOP, "kitne order placed hain")
    assert r.ok and r.rows[0]["n"] >= 0 and len(fake.prompts) == 2
    assert 'column "nope" does not exist' in fake.prompts[1]   # the model sees the error, not any data


@pytest.mark.db
def test_only_one_correction(app_conn):
    fake = SQLLLM("SELECT nope FROM v_orders", "SELECT still_nope FROM v_orders", "SELECT 1 AS n")
    r = text_to_sql.answer(app_conn, app_conn, fake, SHOP, "x")
    assert not r.ok and r.reason == "db_error" and len(fake.prompts) == 2


@pytest.mark.db
def test_firewall_block_is_never_retried(app_conn):
    fake = SQLLLM("DELETE FROM orders", "SELECT 1 AS n")
    r = text_to_sql.answer(app_conn, app_conn, fake, SHOP, "sab order mita do")
    assert not r.ok and r.reason != "db_error" and len(fake.prompts) == 1


@pytest.mark.db
def test_a_correction_still_goes_through_the_firewall(app_conn):
    fake = SQLLLM("SELECT nope FROM v_orders", "SELECT * FROM app_users")
    r = text_to_sql.answer(app_conn, app_conn, fake, CUST, "x")
    assert not r.ok and r.reason != "db_error" and r.sql == "SELECT * FROM app_users"


@pytest.mark.db
def test_permission_errors_are_not_retried(app_conn, monkeypatch):
    import psycopg

    def boom(*a):
        raise psycopg.errors.InsufficientPrivilege("permission denied")
    monkeypatch.setattr(text_to_sql, "execute_readonly", boom)
    fake = SQLLLM("SELECT count(*) AS n FROM v_orders", "SELECT 1 AS n")
    r = text_to_sql.answer(app_conn, app_conn, fake, SHOP, "x")
    assert r.reason == "db_error" and len(fake.prompts) == 1


def test_correctable_codes():
    import psycopg
    assert text_to_sql.correctable(psycopg.errors.UndefinedColumn())
    assert text_to_sql.correctable(psycopg.errors.DivisionByZero())
    assert not text_to_sql.correctable(psycopg.errors.InsufficientPrivilege())
    assert not text_to_sql.correctable(psycopg.errors.QueryCanceled())


def test_llm_reuses_the_groq_stt_key(monkeypatch):
    from app.config import get_settings
    from app.llm import client
    monkeypatch.setenv("LLM_PROVIDER", "openai_compat")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setenv("STT_API_KEY", "gsk_shared")
    get_settings.cache_clear()
    clear = getattr(client.get_llm, "cache_clear", lambda: None)
    clear()
    try:
        assert client.get_llm().api_key == "gsk_shared"
        monkeypatch.setenv("LLM_API_KEY", "own_key")
        get_settings.cache_clear()
        clear()
        assert client.get_llm().api_key == "own_key"
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        clear()


class _JsonLLM:
    name = "fake"

    def __init__(self, reply):
        self.reply = reply

    def chat(self, system, user, json_mode=False, temperature=0.2):
        return self.reply


def test_parse_falls_back_to_rules_when_llm_shrugs_or_lacks_context():
    from datetime import date

    from app.domain.agent import _parse
    from tests.test_nlu import CATALOG
    today = date(2026, 12, 22)
    shrug = _JsonLLM('{"intent": "unknown", "lines": []}')
    assert _parse(shrug, "ghar pe bhej dijiye", CATALOG, today).intent == "modify_order"
    empty_order = _JsonLLM('{"intent": "place_order", "lines": [], "fulfilment": "delivery"}')
    p = _parse(empty_order, "order ghar par deliver kare", CATALOG, today)
    assert (p.intent, p.fulfilment) == ("modify_order", "delivery")
    good = _JsonLLM('{"intent": "place_order", "lines": [{"product": "ghee", "qty": 2, "unit": "kg"}]}')
    assert _parse(good, "do kilo ghee", CATALOG, today).source == "rules"       # rules understood it
    p = _parse(good, "woh peela wala do kilo dena", CATALOG, today)              # rules did not
    assert p.source == "llm" and p.intent == "place_order"


def test_retired_model_404_is_logged_with_its_code_and_not_retried(monkeypatch, caplog):
    """Live: Groq retired llama-3.3-70b-versatile; every call was a bare 404 in the logs."""
    calls = scripted(monkeypatch, [httpx.Response(404, json={"error": {"code": "model_not_found"}})])
    c, slept = llm()
    with caplog.at_level(logging.WARNING, logger="app.llm.client"):
        assert c.chat("s", "u") is None
    assert len(calls) == 1 and slept == []
    assert any(getattr(r, "kind", "") == "http_error:model_not_found" for r in caplog.records)


def test_gpt_oss_asks_for_low_reasoning_effort(monkeypatch):
    seen = {}

    def fake_post(url, **kw):
        seen.update(kw["json"])
        r = ok('{"intent": "confirm"}')
        r.request = httpx.Request("POST", url)
        return r
    monkeypatch.setattr(httpx, "post", fake_post)
    OpenAICompatLLM("http://llm", "openai/gpt-oss-120b").chat("s", "u", json_mode=True)
    assert seen["reasoning_effort"] == "low" and seen["response_format"] == {"type": "json_object"}
