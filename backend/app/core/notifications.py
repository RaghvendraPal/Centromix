"""The notification feed: what became worth the user's attention, in the order it happened. The scan writes it (see attention._upsert);
clients (the desktop app, the browser) ask for what is newer than the last id they saw, and the hub remembers what the user has seen."""
from datetime import datetime

from .db import SessionLocal
from .models import Notification, NotificationState, Plugin


def _row(n: Notification, names: dict[str, str], last_seen: int) -> dict:
    return {"id": n.id, "created_at": n.created_at.isoformat() + "Z", "source": n.source, "source_name": names.get(n.source, n.source), "kind": n.kind, "title": n.title,
            "detail": n.detail, "priority": n.priority, "url": n.url, "reason": n.reason, "seen": n.id <= last_seen}


def _names(db) -> dict[str, str]:
    return {p.id: p.name.split(" (")[0] for p in db.query(Plugin).all()}


def last_seen(db) -> int:
    st = db.get(NotificationState, 1)
    return st.last_seen_id if st else 0


def latest_id(db) -> int:
    n = db.query(Notification).order_by(Notification.id.desc()).first()
    return n.id if n else 0


def feed(after: int | None = None, recent: int = 0, limit: int = 50) -> dict:
    """`after`: the notifications newer than that id, oldest first (what a client has not shown yet). `recent`: the newest N, newest first
    (the bell's list). Always: the latest id and how many are unseen."""
    with SessionLocal() as db:
        seen, latest, names = last_seen(db), latest_id(db), _names(db)
        unseen = db.query(Notification).filter(Notification.id > seen).count()
        items: list[Notification] = []
        if after is not None:
            items = db.query(Notification).filter(Notification.id > after).order_by(Notification.id.asc()).limit(limit).all()
        elif recent:
            items = db.query(Notification).order_by(Notification.id.desc()).limit(recent).all()
        return {"latest": latest, "last_seen": seen, "unseen": unseen, "items": [_row(n, names, seen) for n in items]}


def mark_seen(up_to: int | None = None) -> dict:
    with SessionLocal() as db:
        top = latest_id(db) if up_to is None else min(max(int(up_to), 0), latest_id(db))
        st = db.get(NotificationState, 1) or NotificationState(id=1, last_seen_id=0)
        st.last_seen_id = max(st.last_seen_id, top)  # never goes back
        db.add(st)
        db.commit()
    return feed()


def prune(keep_days: int = 14) -> int:
    from datetime import timedelta

    with SessionLocal() as db:
        n = db.query(Notification).filter(Notification.created_at < datetime.utcnow() - timedelta(days=keep_days)).delete()
        db.commit()
        return n
