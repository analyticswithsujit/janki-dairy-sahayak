"""Turn a pasted Neon connection string into the owner and app (janki_app) URLs.

Dashboards make pasting easy to get slightly wrong, so this forgives the usual slips:
surrounding whitespace or a trailing newline, a copied `psql '...'` command, and the
pooled (-pooler) host. Migrations and the app use the direct host: session settings
such as the text-to-SQL role switch must not be shared through a transaction pooler.

Usage (deploy/render/start.sh): eval "$(python -m scripts.db_urls)"
"""
from __future__ import annotations

import os
import shlex
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit


def clean_owner_url(raw: str) -> str:
    s = raw.strip()
    if s.startswith("psql"):
        s = s[4:].strip()
    s = s.strip("'\"").strip()
    u = urlsplit(s)
    if u.scheme not in ("postgresql", "postgres") or not u.hostname:
        raise ValueError("DATABASE_OWNER_URL must look like postgresql://user:password@host/dbname")
    host = u.hostname
    first, dot, rest = host.partition(".")
    if first.endswith("-pooler"):
        host = first[: -len("-pooler")] + dot + rest
    netloc = u.netloc.rsplit("@", 1)[0] + "@" + host + (f":{u.port}" if u.port else "")
    query = [(k.strip(), v.strip()) for k, v in parse_qsl(u.query, keep_blank_values=True)]
    if host not in ("localhost", "127.0.0.1") and not any(k == "sslmode" for k, _ in query):
        query.append(("sslmode", "require"))
    return urlunsplit((u.scheme, netloc, u.path, urlencode(query), ""))


def app_url(owner_url: str, app_password: str) -> str:
    u = urlsplit(owner_url)
    host = u.hostname + (f":{u.port}" if u.port else "")
    return urlunsplit((u.scheme, f"janki_app:{quote(app_password.strip(), safe='')}@{host}", u.path, u.query, ""))


def main() -> None:
    owner = clean_owner_url(os.environ["DATABASE_OWNER_URL"])
    print(f"export DATABASE_OWNER_URL={shlex.quote(owner)}")
    print(f"export DATABASE_URL={shlex.quote(app_url(owner, os.environ['JANKI_APP_DB_PASSWORD']))}")


if __name__ == "__main__":
    main()
