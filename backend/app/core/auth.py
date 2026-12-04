"""Authentication: Argon2 password hashing + JWT access/refresh tokens.

Every login method (local password now, OIDC/SAML SSO later) ends in `issue_tokens(user)`,
so the rest of the app only ever sees our own JWTs.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import settings
from .db import SessionLocal
from .local_key import read_or_create_key
from .models import RefreshToken, User
from .runtime_settings import rt

ISSUER = "agentic-hub"
ALGORITHM = "HS256"
_ph = PasswordHasher()
_DUMMY_HASH = _ph.hash("dummy-password-for-timing")
_bearer = HTTPBearer(
    auto_error=False, bearerFormat="JWT",
    description="Access token (JWT) from `POST /api/auth/login`. Send as `Authorization: Bearer <access_token>`. "
                "Access tokens last 15 minutes; renew with `POST /api/auth/refresh`.")


# ---- passwords ---------------------------------------------------------------
def validate_password(pw: str) -> None:
    if len(pw) < 10:
        raise HTTPException(422, "password must be at least 10 characters")
    if len(pw) > 128:
        raise HTTPException(422, "password must be at most 128 characters")
    if pw.lower() in {"password123", "1234567890", "qwertyuiop"} or len(set(pw)) < 4:
        raise HTTPException(422, "password is too weak")


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(pw: str, hashed: str | None) -> bool:
    try:
        return _ph.verify(hashed or _DUMMY_HASH, pw) and hashed is not None  # constant-ish time when no user
    except (VerifyMismatchError, InvalidHashError):
        return False


# ---- tokens ------------------------------------------------------------------
def _secret() -> str:
    if settings.jwt_secret:
        return settings.jwt_secret
    if settings.require_external_keys:
        raise RuntimeError("JWT_SECRET was not provided (expected from the OS keychain via `just`)")
    path = settings.data_dir / "jwt.key"
    return read_or_create_key(
        path, lambda: (uuid.uuid4().hex + uuid.uuid4().hex).encode(),
        protect_with_dpapi=settings.desktop_mode,
    ).decode().strip()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _encode(claims: dict) -> str:
    return jwt.encode(claims, _secret(), algorithm=ALGORITHM)


def decode_token(token: str, expected_type: str) -> dict:
    try:
        claims = jwt.decode(token, _secret(), algorithms=[ALGORITHM], issuer=ISSUER,
                            options={"require": ["exp", "iat", "sub", "jti"]})
    except jwt.ExpiredSignatureError as e:
        raise HTTPException(401, "token expired") from e
    except jwt.PyJWTError as e:
        raise HTTPException(401, "invalid token") from e
    if claims.get("type") != expected_type:
        raise HTTPException(401, "wrong token type")
    return claims


def issue_tokens(user: User) -> dict:
    now = _now()
    access_exp = now + timedelta(minutes=rt.access_token_minutes)
    refresh_exp = now + timedelta(minutes=rt.session_minutes)
    jti = uuid.uuid4().hex
    base = {"sub": user.id, "iss": ISSUER, "iat": now}
    access = _encode({**base, "type": "access", "role": user.role, "exp": access_exp, "jti": uuid.uuid4().hex})
    refresh = _encode({**base, "type": "refresh", "exp": refresh_exp, "jti": jti})
    with SessionLocal() as db:
        db.add(RefreshToken(jti=jti, user_id=user.id, expires_at=refresh_exp.replace(tzinfo=None)))
        db.commit()
    return {"access_token": access, "refresh_token": refresh, "token_type": "bearer",
            "expires_in": rt.access_token_minutes * 60, "refresh_expires_in": rt.session_minutes * 60,
            "session_warning_seconds": rt.session_warning_seconds}


def refresh_access(refresh_token: str) -> dict:
    """Exchange a valid, non-revoked refresh JWT for a new access token (refresh token is kept)."""
    claims = decode_token(refresh_token, "refresh")
    with SessionLocal() as db:
        rec = db.get(RefreshToken, claims["jti"])
        user = db.get(User, claims["sub"])
    if not rec or rec.revoked or not user or not user.is_active:
        raise HTTPException(401, "session revoked")
    now = _now()
    exp = now + timedelta(minutes=rt.access_token_minutes)
    access = _encode({"sub": user.id, "iss": ISSUER, "iat": now, "type": "access", "role": user.role,
                      "exp": exp, "jti": uuid.uuid4().hex})
    return {"access_token": access, "token_type": "bearer", "expires_in": rt.access_token_minutes * 60,
            "user": public_user(user)}


def extend_session(refresh_token: str) -> dict:
    """"Stay signed in": swap a still-valid refresh token for a brand-new session (old one is revoked)."""
    claims = decode_token(refresh_token, "refresh")
    with SessionLocal() as db:
        rec = db.get(RefreshToken, claims["jti"])
        user = db.get(User, claims["sub"])
        if not rec or rec.revoked or not user or not user.is_active:
            raise HTTPException(401, "session revoked")
        rec.revoked = True
        db.commit()
    return {**issue_tokens(user), "user": public_user(user)}


def revoke_refresh(refresh_token: str) -> None:
    try:
        claims = decode_token(refresh_token, "refresh")
    except HTTPException:
        return
    with SessionLocal() as db:
        rec = db.get(RefreshToken, claims["jti"])
        if rec:
            rec.revoked = True
            db.commit()


def revoke_all(user_id: str) -> None:
    with SessionLocal() as db:
        db.query(RefreshToken).filter(RefreshToken.user_id == user_id).update({"revoked": True})
        db.commit()


def user_from_refresh_cookie(token: str | None) -> User | None:
    """Session lookup for a plain browser navigation (the OAuth popup), which cannot carry an Authorization header.
    Same checks as /auth/refresh: valid refresh JWT, not revoked, user still active."""
    if not token:
        return None
    try:
        claims = decode_token(token, "refresh")
    except HTTPException:
        return None
    with SessionLocal() as db:
        rec = db.get(RefreshToken, claims["jti"])
        user = db.get(User, claims["sub"])
    if not rec or rec.revoked or not user or not user.is_active:
        return None
    return user


def public_user(u: User) -> dict:
    return {"id": u.id, "email": u.email, "display_name": u.display_name, "role": u.role,
            "is_active": u.is_active, "auth_provider": u.auth_provider,
            "created_at": u.created_at.isoformat(), "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
            "preferences": u.preferences or {}}


# ---- FastAPI dependencies ----------------------------------------------------
def get_current_user(cred: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> User:
    if not cred:
        raise HTTPException(401, "not authenticated", headers={"WWW-Authenticate": "Bearer"})
    claims = decode_token(cred.credentials, "access")
    with SessionLocal() as db:
        user = db.get(User, claims["sub"])
    if not user or not user.is_active:
        raise HTTPException(401, "user disabled or removed")
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "admin only")
    return user
