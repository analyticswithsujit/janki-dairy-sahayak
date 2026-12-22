"""Pasted Neon connection strings are cleaned before use."""
import pytest

from scripts.db_urls import app_url, clean_owner_url

NEON = ("postgresql://neondb_owner:pw@ep-bitter-hall-1-pooler.c-5.ap-southeast-1.aws.neon.tech/neondb"
        "?sslmode=require&channel_binding=require")
DIRECT = NEON.replace("-pooler", "")


@pytest.mark.parametrize("raw", [NEON + "\n", "  " + NEON + " \r\n", f"psql '{NEON}'\n", DIRECT])
def test_clean_owner_url(raw):
    assert clean_owner_url(raw) == DIRECT


def test_adds_sslmode_for_remote_hosts_only():
    assert clean_owner_url("postgresql://u:p@db.example.com/x").endswith("?sslmode=require")
    assert clean_owner_url("postgresql://u:p@localhost:5432/x") == "postgresql://u:p@localhost:5432/x"


def test_rejects_non_postgres():
    with pytest.raises(ValueError):
        clean_owner_url("https://neon.tech")


def test_app_url_uses_janki_app_and_escapes_password():
    u = app_url(DIRECT, "p@ss/w:rd#1\n")
    assert u.startswith("postgresql://janki_app:p%40ss%2Fw%3Ard%231@ep-bitter-hall-1.c-5.")
    assert u.endswith("/neondb?sslmode=require&channel_binding=require")


def test_settings_strip_pasted_newlines(monkeypatch):
    from app.config import Settings
    monkeypatch.setenv("STT_API_KEY", "gsk_abc\n")
    assert Settings().stt_api_key == "gsk_abc"
