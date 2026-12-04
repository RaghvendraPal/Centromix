from sqlalchemy import URL, create_engine, inspect

from app.core import db


def test_init_db_is_compatible_with_sqlite_and_idempotent(monkeypatch, tmp_path):
    engine = create_engine(URL.create("sqlite", database=str(tmp_path / "desktop.db")))
    monkeypatch.setattr(db, "engine", engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE users (id VARCHAR PRIMARY KEY)")
        connection.exec_driver_sql("CREATE TABLE plugins (id VARCHAR PRIMARY KEY)")
        connection.exec_driver_sql("CREATE TABLE attention_items (id VARCHAR PRIMARY KEY)")
        connection.exec_driver_sql("CREATE TABLE chat_sessions (id VARCHAR PRIMARY KEY)")

    db.init_db()
    db.init_db()

    inspector = inspect(engine)
    assert {"users", "plugins", "chat_sessions", "secret_blobs"} <= set(inspector.get_table_names())
    expected_columns = {
        "users": "preferences",
        "plugins": "secret_names",
        "attention_items": "activity_at",
        "chat_sessions": "routes",
    }
    for table, expected in expected_columns.items():
        assert expected in {column["name"] for column in inspector.get_columns(table)}
    engine.dispose()
