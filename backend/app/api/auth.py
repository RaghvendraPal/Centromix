import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import func

from ..core import auth, cache
from ..core.db import SessionLocal
from ..core.models import User
from ..core.runtime_settings import rt
from .schemas import AUTHED, AccessToken, AuthConfig, TokenPair, UserOut, errors

router = APIRouter(prefix="/auth", tags=["auth"])
MAX_FAILS, LOCK_SECONDS = 5, 900


class RegisterIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"email": "ada@example.com", "password": "correct-horse-battery", "display_name": "Ada"}]})
    email: EmailStr
    password: str
    display_name: str = Field(default="", max_length=100)


class LoginIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"email": "ada@example.com", "password": "correct-horse-battery"}]})
    email: EmailStr
    password: str


class RefreshIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"refresh_token": "<refresh JWT from login>"}]})
    refresh_token: str


class PasswordIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"current_password": "correct-horse-battery", "new_password": "another-long-passphrase"}]})
    current_password: str
    new_password: str


class ProfileIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"display_name": "Mahesh A", "preferences": {"theme": "dark"}}]})
    display_name: str | None = Field(None, description="1 to 80 characters.")
    preferences: dict | None = Field(None, description="`{\"theme\": \"light\" | \"dark\" | \"system\"}`. Merged into the saved preferences.")


class FocusPin(BaseModel):
    kind: str = Field(pattern="^(project|space)$")
    key: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    plugin_id: str = Field(min_length=1, max_length=200)
    site: str = Field(min_length=1, max_length=500)


def _count_users() -> int:
    with SessionLocal() as db:
        return db.query(func.count(User.id)).scalar() or 0


@router.get("/config", response_model=AuthConfig, summary="Sign-in options",
            description="**Public.** Tells the login page whether registration is open (always for the very first "
                        "account, otherwise only when an admin allowed it), how long before expiry users are warned, "
                        "and which sign-in providers exist. SSO providers will be listed here.")
def config():
    """Public: lets the login page decide what to show. SSO providers will be listed here later."""
    first = _count_users() == 0
    return {"registration_open": first or bool(rt.allow_registration), "first_user": first,
            "session_warning_seconds": rt.session_warning_seconds, "remi_enabled": bool(rt.remi_enabled),
            "providers": [{"id": "local", "label": "Email & password"}]}


@router.post("/register", status_code=201, response_model=TokenPair, responses=errors(403, 409),
             summary="Create an account",
             description="**Public.** The first account ever created becomes the administrator. Afterwards this returns "
                         "403 unless an admin enabled self-registration. Passwords need at least 10 characters. "
                         "On success the user is signed in and receives tokens.")
async def register(body: RegisterIn):
    first = _count_users() == 0
    if not first and not rt.allow_registration:
        raise HTTPException(403, "registration is closed; ask an admin to create your account")
    auth.validate_password(body.password)
    email = body.email.lower()
    with SessionLocal() as db:
        if db.query(User).filter(User.email == email).first():
            raise HTTPException(409, "an account with this email already exists")
        user = User(id=uuid.uuid4().hex, email=email, display_name=body.display_name or email.split("@")[0],
                    password_hash=auth.hash_password(body.password), role="admin" if first else "user")
        db.add(user)
        try:
            db.commit()
        except Exception as e:  # noqa: BLE001  race on unique email
            raise HTTPException(409, "an account with this email already exists") from e
    return {**auth.issue_tokens(user), "user": auth.public_user(user)}


@router.post("/login", response_model=TokenPair, responses=errors(401, 429), summary="Sign in",
             description="**Public.** Exchanges email and password for an access token (JWT, default 15 minutes) and a "
                         "session token (default 8 hours). After 5 failed attempts the account is locked for 15 minutes "
                         "(429). Use the access token as `Authorization: Bearer <token>`.")
async def login(body: LoginIn, request: Request):
    email = body.email.lower()
    ip = request.client.host if request.client else "?"
    fail_key = f"auth:fail:{email}"
    if int(await cache.get_json(fail_key) or 0) >= MAX_FAILS:
        raise HTTPException(429, "too many failed attempts; try again in 15 minutes")
    with SessionLocal() as db:
        user = db.query(User).filter(User.email == email).first()
    ok = auth.verify_password(body.password, user.password_hash if user else None)
    if not (ok and user and user.is_active):
        n = await cache.incr(f"auth:fail:{email}:count", LOCK_SECONDS)
        if n >= MAX_FAILS:
            await cache.set_json(fail_key, n, LOCK_SECONDS)
        await cache.incr(f"auth:fail:ip:{ip}", 60)  # visibility only
        raise HTTPException(401, "invalid email or password")
    await cache.delete(f"auth:fail:{email}:count")
    with SessionLocal() as db:
        u = db.get(User, user.id)
        u.last_login_at = datetime.utcnow()
        db.commit()
        db.refresh(u)
    return {**auth.issue_tokens(u), "user": auth.public_user(u)}


@router.post("/refresh", response_model=AccessToken, responses=errors(401), summary="Get a new access token",
             description="**Public (needs a valid session token).** Exchanges the session (refresh) token for a new "
                         "access token. The session token itself is unchanged and keeps its original expiry.")
def refresh(body: RefreshIn):
    return auth.refresh_access(body.refresh_token)


@router.post("/extend", response_model=TokenPair, responses=errors(401), summary="Stay signed in (extend the session)",
             description="**Public (needs a valid session token).** Issues a brand-new session and revokes the old one. "
                         "The UI calls this when the user clicks *Stay signed in* on the expiry warning.")
def extend(body: RefreshIn):
    """Continue working: issues a fresh session. Called when the user clicks "Stay signed in"."""
    return auth.extend_session(body.refresh_token)


@router.post("/logout", status_code=204, summary="Sign out",
             description="**Public.** Revokes the given session token. Always succeeds, even for an unknown token.")
def logout(body: RefreshIn):
    auth.revoke_refresh(body.refresh_token)


@router.get("/me", response_model=UserOut, responses=AUTHED, summary="Current user",
            description="Returns the signed-in user.")
def me(user: User = Depends(auth.get_current_user)):
    return auth.public_user(user)


@router.patch("/me", response_model=UserOut, responses=errors(401, 422), summary="Update my profile",
              description="Changes the signed-in user's own display name and/or interface preferences. Only `display_name` (1 to 80 "
                          "characters), `preferences.theme`, and `preferences.focus_pins` are accepted; preferences are merged, so "
                          "sending one key keeps the others.")
def update_me(body: ProfileIn, user: User = Depends(auth.get_current_user)):
    with SessionLocal() as db:
        u = db.get(User, user.id)
        if body.display_name is not None:
            name = " ".join(body.display_name.split())
            if not 1 <= len(name) <= 80:
                raise HTTPException(422, "the name must be 1 to 80 characters")
            u.display_name = name
        if body.preferences is not None:
            extra = set(body.preferences) - {"theme", "focus_pins"}
            if extra:
                raise HTTPException(422, f"unknown preference(s): {', '.join(sorted(extra))}")
            if "theme" in body.preferences and body.preferences["theme"] not in ("light", "dark", "system"):
                raise HTTPException(422, "theme must be light, dark or system")
            values = dict(body.preferences)
            if "focus_pins" in values:
                from pydantic import TypeAdapter, ValidationError
                try:
                    pins = TypeAdapter(list[FocusPin]).validate_python(values["focus_pins"])
                except ValidationError as e:
                    raise HTTPException(422, "Invalid Focus View pins") from e
                if len(pins) > 20:
                    raise HTTPException(422, "At most 20 Focus View pins are allowed")
                values["focus_pins"] = [pin.model_dump() for pin in pins]
            u.preferences = {**(u.preferences or {}), **values}
        db.commit()
        db.refresh(u)
        return auth.public_user(u)


@router.post("/change-password", status_code=204, responses=errors(401, 422), summary="Change my password",
             description="Requires the current password. Signs the user out everywhere (all sessions are revoked).")
def change_password(body: PasswordIn, user: User = Depends(auth.get_current_user)):
    if not auth.verify_password(body.current_password, user.password_hash):
        raise HTTPException(401, "current password is incorrect")
    auth.validate_password(body.new_password)
    with SessionLocal() as db:
        u = db.get(User, user.id)
        u.password_hash = auth.hash_password(body.new_password)
        db.commit()
    auth.revoke_all(user.id)  # sign out everywhere
