"""JWT authentication and role-based access control."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import get_settings


class Role(StrEnum):
    CUSTOMER = "customer"
    SHOPKEEPER = "shopkeeper"
    DELIVERY = "delivery"


@dataclass(frozen=True)
class Principal:
    user_id: int
    username: str
    role: Role
    customer_id: int | None = None
    staff_id: int | None = None


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), password_hash.encode())
    except ValueError:
        return False


def create_token(p: Principal, ttl_minutes: int | None = None) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    claims = {
        "sub": str(p.user_id), "usr": p.username, "role": p.role.value,
        "cid": p.customer_id, "sid": p.staff_id,
        "iat": now, "exp": now + timedelta(minutes=ttl_minutes or s.jwt_ttl_minutes),
        "iss": "janki-dairy-sahayak",
    }
    return jwt.encode(claims, s.jwt_secret, algorithm=s.jwt_algorithm)


def decode_token(token: str) -> Principal:
    s = get_settings()
    try:
        c = jwt.decode(token, s.jwt_secret, algorithms=[s.jwt_algorithm], issuer="janki-dairy-sahayak",
                       options={"require": ["exp", "sub", "role", "iss"]})
        role = Role(c["role"])
    except (jwt.PyJWTError, ValueError) as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or expired token") from e
    if role is Role.CUSTOMER and not c.get("cid"):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "customer token without customer id")
    return Principal(int(c["sub"]), c.get("usr", ""), role, c.get("cid"), c.get("sid"))


_bearer = HTTPBearer(auto_error=False)


def current_principal(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> Principal:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing bearer token")
    return decode_token(creds.credentials)


def require_roles(*roles: Role):
    """FastAPI dependency factory: allow only the given roles."""
    def dep(p: Principal = Depends(current_principal)) -> Principal:
        if p.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"role '{p.role}' cannot do this")
        return p
    return dep
