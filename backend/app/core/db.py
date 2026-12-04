from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import settings

_engine_options = {"pool_pre_ping": True}
if settings.database_url.startswith("sqlite"):
    _engine_options["connect_args"] = {"check_same_thread": False, "timeout": 30}
else:
    _engine_options.update(pool_size=5, max_overflow=10)
engine = create_engine(settings.database_url, **_engine_options)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def init_db() -> None:
    from app.integrations import discover

    from . import models  # noqa: F401

    discover()  # imports integration packages -> registers their tables

    Base.metadata.create_all(engine)
    # create_all does not add columns to existing tables. Keep this additive migration
    # portable so the local Windows build can use SQLite without changing server installs.
    additions = {
        "users": ("preferences", "JSON DEFAULT '{}'"),
        "plugins": ("secret_names", "JSON DEFAULT '[]'"),
        "attention_items": ("activity_at", "VARCHAR DEFAULT ''"),
        "chat_sessions": ("routes", "JSON DEFAULT '{}'"),
    }
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table, (column, definition) in additions.items():
            columns = {item["name"] for item in inspector.get_columns(table)}
            if column not in columns:
                conn.exec_driver_sql(f'ALTER TABLE "{table}" ADD COLUMN "{column}" {definition}')
