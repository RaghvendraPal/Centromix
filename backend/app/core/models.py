from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class Plugin(Base):
    __tablename__ = "plugins"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    icon: Mapped[str] = mapped_column(String, default="🔌")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String, default="custom")  # seed|catalog|custom
    adapter: Mapped[str | None] = mapped_column(String, nullable=True)  # e.g. "webex"
    config: Mapped[dict] = mapped_column(JSON, default=dict)  # transport/url/command/args/headers/env
    secret_ciphertext: Mapped[str] = mapped_column(Text, default="")  # legacy; values now live in the credential store
    secret_names: Mapped[list] = mapped_column(JSON, default=list)  # names only, so listing never hits the store
    tool_overrides: Mapped[dict] = mapped_column(JSON, default=dict)  # {tool: {enabled, confirm}}
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AppSetting(Base):
    """UI-managed runtime settings. Secret values are stored Fernet-encrypted."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    is_secret: Mapped[bool] = mapped_column(Boolean, default=False)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    email: Mapped[str] = mapped_column(String, unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String, default="")
    password_hash: Mapped[str | None] = mapped_column(String, nullable=True)  # None for SSO-only users
    role: Mapped[str] = mapped_column(String, default="user")  # admin | user
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    auth_provider: Mapped[str] = mapped_column(String, default="local")  # local | oidc | ...
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)  # IdP subject for SSO
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    preferences: Mapped[dict] = mapped_column(JSON, default=dict)  # per-user interface choices, e.g. {"theme": "dark"}


class RefreshToken(Base):
    """Server-side record of issued refresh JWTs so sessions can be revoked."""

    __tablename__ = "refresh_tokens"

    jti: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class SecretBlob(Base):
    """Credentials held by the built-in store: one Fernet-encrypted JSON blob per reference."""

    __tablename__ = "secret_blobs"

    ref: Mapped[str] = mapped_column(String, primary_key=True)  # e.g. plugin/webex, setting/anthropic_api_key
    ciphertext: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ChatSession(Base):
    """One conversation of one user, kept so it can be reopened later. `messages` is the neutral history
    (Anthropic-style blocks) that the agent loop works on; `pending` holds write actions waiting for approval."""

    __tablename__ = "chat_sessions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, index=True)
    title: Mapped[str] = mapped_column(String, default="New chat")
    provider: Mapped[str] = mapped_column(String, default="")
    messages: Mapped[list] = mapped_column(JSON, default=list)
    pending: Mapped[list | None] = mapped_column(JSON, nullable=True)
    routes: Mapped[dict] = mapped_column(JSON, default=dict)  # {index of a user message: {agents, reason, mode}}
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class Skill(Base):
    """A user-written skill, or the override of a built-in one (same id). Built-ins live in code (core/skills.py)."""

    __tablename__ = "skills"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    title: Mapped[str] = mapped_column(String)
    description: Mapped[str] = mapped_column(Text, default="")  # when to use it: what the router reads
    instructions: Mapped[str] = mapped_column(Text, default="")  # the playbook the model follows
    applies_to: Mapped[list] = mapped_column(JSON, default=list)  # words matched against agent ids; ["*"] = any
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AttentionItem(Base):
    """One thing that needs the user's attention, found by the background scan. It stays while its cause exists."""

    __tablename__ = "attention_items"

    id: Mapped[str] = mapped_column(String, primary_key=True)  # hash of source + the source's own reference
    source: Mapped[str] = mapped_column(String, index=True)  # integration id, e.g. jira-bridge, webex
    kind: Mapped[str] = mapped_column(String, default="")  # mention, direct, thread, assigned, due, blocked, watching
    title: Mapped[str] = mapped_column(String, default="")
    detail: Mapped[str] = mapped_column(Text, default="")  # the plain reason found by the scan
    why: Mapped[str] = mapped_column(Text, default="")  # optional one-line wording written by the model
    priority: Mapped[int] = mapped_column(Integer, default=50)  # 0-100, rule based
    signature: Mapped[str] = mapped_column(String, default="")  # changes when there is new activity: reopens done/snoozed items
    meta: Mapped[dict] = mapped_column(JSON, default=dict)  # references (space id, issue key, link) for actions
    status: Mapped[str] = mapped_column(String, default="new")  # new | seen | snoozed | done
    snoozed_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)  # false once the cause is gone
    activity_at: Mapped[str] = mapped_column(String, default="")  # ISO time of the latest activity on the item: the list is sorted newest first by it
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AttentionRun(Base):
    """The most recent scan (one row, id 1)."""

    __tablename__ = "attention_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)  # per source: found count or error


class Notification(Base):
    """Something that just became worth the user's attention (a new or newly active attention item). Clients (desktop app, browser)
    fetch what is new since the last id they saw."""

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    item_id: Mapped[str] = mapped_column(String, default="")
    source: Mapped[str] = mapped_column(String, default="")  # integration id
    kind: Mapped[str] = mapped_column(String, default="")
    title: Mapped[str] = mapped_column(String, default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    priority: Mapped[int] = mapped_column(Integer, default=50)
    url: Mapped[str] = mapped_column(String, default="")
    reason: Mapped[str] = mapped_column(String, default="new")  # new | activity | more


class NotificationState(Base):
    """What the user has already seen (one row, id 1): the highest notification id."""

    __tablename__ = "notification_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_seen_id: Mapped[int] = mapped_column(Integer, default=0)
