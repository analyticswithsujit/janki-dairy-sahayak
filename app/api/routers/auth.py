import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.deps import db
from app.api.schemas import LoginIn, TokenOut
from app.security.auth import Principal, Role, create_token, verify_password
from app.security.ratelimit import client_ip, hit, limits, peek, too_many

router = APIRouter(prefix="/auth", tags=["auth"])
_DUMMY_HASH = "$2b$12$C6UzMDM.H6dfI/f/IKcEeO7Kx8B0xY6Gv1uCqXcXJbB0pZ6Ua0e6W"


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, request: Request, conn: psycopg.Connection = Depends(db)) -> TokenOut:
    lim = limits()
    v = hit(lim["login_ip"], client_ip(request))              # every attempt from this machine
    if not v.allowed:
        raise too_many(v, "login_ip")
    who = body.username.strip().lower()[:64]
    v = peek(lim["login_fail"], who)                           # recent wrong passwords for this account
    if not v.allowed:
        raise too_many(v, "login_fail")                        # even a right password waits: stops guessing
    u = conn.execute("select u.*, d.id as staff_id from app_users u left join delivery_staff d on d.user_id = u.id "
                     "where u.username = %s and u.active", (body.username,)).fetchone()
    # Constant-time-ish: always run bcrypt so response time does not reveal valid usernames.
    ok = verify_password(body.password, u["password_hash"] if u else _DUMMY_HASH)
    if not u or not ok:
        hit(lim["login_fail"], who)
        raise HTTPException(401, "invalid username or password")
    p = Principal(u["id"], u["username"], Role(u["role"]), u["customer_id"], u["staff_id"])
    return TokenOut(access_token=create_token(p), role=p.role.value, display_name=u["display_name"])
