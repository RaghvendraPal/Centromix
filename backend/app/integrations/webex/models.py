"""Webex-owned tables (cursors + stored summaries)."""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class SpaceCursor(Base):
    __tablename__ = "space_cursors"

    plugin_id: Mapped[str] = mapped_column(String, primary_key=True)
    space_id: Mapped[str] = mapped_column(String, primary_key=True)
    last_message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    last_message_ts: Mapped[str | None] = mapped_column(String, nullable=True)
    last_summarized_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Summary(Base):
    __tablename__ = "summaries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plugin_id: Mapped[str] = mapped_column(String, index=True)
    space_id: Mapped[str] = mapped_column(String, index=True)
    space_title: Mapped[str] = mapped_column(String, default="")
    msg_count: Mapped[int] = mapped_column(Integer, default=0)
    mentions_me: Mapped[bool] = mapped_column(Boolean, default=False)
    summary: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ReadMarker(Base):
    """Where the user last read (or had summarised) each space in this hub. Webex itself exposes no read state, so "unread"
    means "new since this marker"."""

    __tablename__ = "webex_read_markers"

    plugin_id: Mapped[str] = mapped_column(String, primary_key=True)
    space_id: Mapped[str] = mapped_column(String, primary_key=True)
    read_at: Mapped[str] = mapped_column(String)  # ISO time in Webex's format, so it compares as text with `created`
