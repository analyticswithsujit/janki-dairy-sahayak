"""Test fixtures. DB tests run against a throwaway database created from TEST_DATABASE_ADMIN_URL.

Locally: docker compose up -d db (or any Postgres 15+), then `pytest`. Without a database the DB tests
are skipped and the pure unit tests still run.
"""
from __future__ import annotations

import os
from datetime import date

import psycopg
import pytest

from app.timeutil import shop_today

# Tests never use the network; drop proxy settings so the in-process WebSocket test client is not proxied.
for _k in [k for k in os.environ if k.lower() in ("http_proxy", "https_proxy", "all_proxy")]:
    del os.environ[_k]

ADMIN_URL = os.environ.get("TEST_DATABASE_ADMIN_URL", "postgresql://postgres:postgres@localhost:5432/postgres")
TEST_DB = "janki_test"
APP_PW = "janki_app_test"


def _url(base: str, dbname: str, user: str | None = None, pw: str | None = None) -> str:
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    d = conninfo_to_dict(base)
    d["dbname"] = dbname
    if user:
        d["user"], d["password"] = user, pw
    return make_conninfo(**d)


def _db_available() -> bool:
    try:
        psycopg.connect(ADMIN_URL, connect_timeout=2).close()
        return True
    except psycopg.OperationalError:
        return False


DB_AVAILABLE = _db_available()
OWNER_URL = _url(ADMIN_URL, TEST_DB)
APP_URL = _url(ADMIN_URL, TEST_DB, "janki_app", APP_PW)
os.environ.update(DATABASE_URL=APP_URL, DATABASE_OWNER_URL=OWNER_URL, JANKI_APP_DB_PASSWORD=APP_PW,
                  LLM_PROVIDER="rules", NOTIFIER="console", SHEET_SYNC="false",
                  JWT_SECRET="test-secret-0123456789abcdef0123456789",
                  # Limits stay on (the code path runs in every test) but high; test_ratelimit lowers them.
                  RATE_LOGIN_PER_IP_PER_MIN="100000", RATE_LOGIN_FAILURES_PER_15MIN="100000",
                  RATE_TURNS_PER_USER_PER_MIN="100000", RATE_ASK_PER_USER_PER_MIN="100000",
                  RATE_VOICE_CONN_PER_USER_PER_MIN="100000")


def pytest_collection_modifyitems(config, items):
    if DB_AVAILABLE:
        return
    skip = pytest.mark.skip(reason="no Postgres at TEST_DATABASE_ADMIN_URL")
    for it in items:
        if "db" in it.keywords:
            it.add_marker(skip)


@pytest.fixture(scope="session")
def database():
    from scripts.load_calendar import load_calendar
    from scripts.migrate import migrate
    from scripts.seed_synthetic import seed

    with psycopg.connect(ADMIN_URL, autocommit=True) as c:
        c.execute(f"drop database if exists {TEST_DB} with (force)")
        c.execute(f"create database {TEST_DB}")
    migrate(OWNER_URL, APP_PW)
    with psycopg.connect(OWNER_URL) as c:
        load_calendar(c)
        seed(c, date(2025, 1, 1), shop_today())
    yield OWNER_URL
    from app.db import close_pool
    close_pool()


@pytest.fixture
def owner_conn(database):
    from psycopg.rows import dict_row
    with psycopg.connect(database, row_factory=dict_row) as c:
        yield c


@pytest.fixture
def app_conn(database):
    """A connection as the runtime role; everything is rolled back after the test."""
    from psycopg.rows import dict_row
    with psycopg.connect(APP_URL, row_factory=dict_row) as c:
        yield c
        c.rollback()


@pytest.fixture
def client(database):
    from fastapi.testclient import TestClient

    from app.api.main import app
    with TestClient(app) as tc:
        yield tc


@pytest.fixture
def login(client):
    def _login(username: str, password: str) -> dict:
        r = client.post("/auth/login", json={"username": username, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    return _login


@pytest.fixture
def customer_h(login):
    return login("customer1", "customer@demo")


@pytest.fixture
def customer2_h(login):
    return login("customer2", "customer@demo")


@pytest.fixture
def shop_h(login):
    return login("shopkeeper", "janki@demo")


@pytest.fixture
def delivery_h(login):
    return login("delivery1", "delivery@demo")


@pytest.fixture
def new_customer_h(owner_conn, login):
    """A brand-new home customer (trust 0.8, no history) with a login."""
    import uuid

    from app.security.auth import hash_password
    tag = uuid.uuid4().hex[:8]
    phone = "+9196" + str(uuid.uuid4().int)[:8]
    cid = owner_conn.execute("insert into customers (name, phone, segment, locality) values (%s,%s,'home','Kankarbagh') "
                             "returning id", (f"Test {tag}", phone)).fetchone()["id"]
    owner_conn.execute("insert into app_users (username, password_hash, role, customer_id, display_name) "
                       "values (%s,%s,'customer',%s,%s)", (f"t_{tag}", hash_password("pw-test"), cid, f"Test {tag}"))
    owner_conn.commit()
    h = login(f"t_{tag}", "pw-test")
    h["X-Customer-Id"] = str(cid)
    h["X-Phone"] = phone
    return h
