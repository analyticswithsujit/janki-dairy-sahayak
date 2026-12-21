"""Rate limits, stored in Postgres so every worker shares one count.

Why: brute-force logins, and cost. Every chat or voice turn can call the LLM, and every /ask runs an
LLM plus a SQL query, so one script in a loop could run up a bill or starve the shop's real customers.

Fixed windows (count per key per window). Simple and good enough here; a burst can reach 2x the limit
across a window edge, which is acceptable for these limits. Limits are settings (RATE_* env vars).

| name        | key                  | default            | why                                  |
|-------------|----------------------|--------------------|--------------------------------------|
| login_ip    | client IP            | 20 / minute        | password spraying from one machine   |
| login_fail  | username             | 5 failures / 15 min| guessing one account's password      |
| turn        | user (or WA phone)   | 30 / minute        | chat, voice and WhatsApp turns (LLM) |
| ask         | user                 | 10 / minute        | text-to-SQL (LLM + database)         |
| voice_conn  | user                 | 10 / minute        | opening voice sockets (model load)   |
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request

from app.config import get_settings
from app.db import transaction
from app.security.auth import Principal, current_principal

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Limit:
    name: str
    limit: int
    window_s: int


def limits() -> dict[str, Limit]:
    s = get_settings()
    return {
        "login_ip": Limit("login_ip", s.rate_login_per_ip_per_min, 60),
        "login_fail": Limit("login_fail", s.rate_login_failures_per_15min, 900),
        "turn": Limit("turn", s.rate_turns_per_user_per_min, 60),
        "ask": Limit("ask", s.rate_ask_per_user_per_min, 60),
        "voice_conn": Limit("voice_conn", s.rate_voice_conn_per_user_per_min, 60),
    }


@dataclass
class Verdict:
    allowed: bool
    count: int
    retry_after_s: int


_HIT_SQL = """
insert into rate_limits (key, window_start, n)
values (%(key)s, to_timestamp(floor(extract(epoch from clock_timestamp()) / %(w)s) * %(w)s), %(cost)s)
on conflict (key, window_start) do update set n = rate_limits.n + excluded.n
returning n, extract(epoch from window_start + make_interval(secs => %(w)s) - clock_timestamp()) as left_s
"""
_PEEK_SQL = """
select coalesce(sum(n), 0) as n,
       %(w)s - extract(epoch from clock_timestamp()) %% %(w)s as left_s
from rate_limits
where key = %(key)s and window_start = to_timestamp(floor(extract(epoch from clock_timestamp()) / %(w)s) * %(w)s)
"""


def hit(lim: Limit, who: str, cost: int = 1) -> Verdict:
    """Count one event and say whether it is within the limit."""
    if not get_settings().rate_limit_enabled:
        return Verdict(True, 0, 0)
    with transaction() as conn:
        r = conn.execute(_HIT_SQL, {"key": f"{lim.name}:{who}", "w": lim.window_s, "cost": cost}).fetchone()
    ok = r["n"] <= lim.limit
    if not ok:
        log.warning("rate_limited", extra={"limit": lim.name, "who": who, "count": r["n"]})
    return Verdict(ok, r["n"], max(1, math.ceil(float(r["left_s"]))))


def peek(lim: Limit, who: str) -> Verdict:
    """Check without counting (used for login failures, which are counted only when a login fails)."""
    if not get_settings().rate_limit_enabled:
        return Verdict(True, 0, 0)
    with transaction() as conn:
        r = conn.execute(_PEEK_SQL, {"key": f"{lim.name}:{who}", "w": lim.window_s}).fetchone()
    return Verdict(r["n"] < lim.limit, r["n"], max(1, math.ceil(float(r["left_s"]))))


def too_many(v: Verdict, what: str) -> HTTPException:
    return HTTPException(429, {"error": "rate_limited", "limit": what, "retry_after_s": v.retry_after_s},
                         headers={"Retry-After": str(v.retry_after_s)})


def client_ip(request: Request) -> str:
    # Behind a proxy, run uvicorn with --proxy-headers --forwarded-allow-ips=<proxy ip> so this is the
    # real client, not the proxy. X-Forwarded-For is never read directly: anyone can forge it.
    return request.client.host if request.client else "unknown"


def per_user(name: str):
    """FastAPI dependency: authenticate, then count one `name` event for this user."""
    def dep(p: Principal = Depends(current_principal)) -> Principal:
        v = hit(limits()[name], f"user:{p.user_id}" if p.user_id else f"name:{p.username}")
        if not v.allowed:
            raise too_many(v, name)
        return p
    return dep


def cleanup(conn) -> int:
    """Drop windows older than a day (called by the 15-minute job)."""
    return conn.execute("delete from rate_limits where window_start < now() - interval '1 day'").rowcount
