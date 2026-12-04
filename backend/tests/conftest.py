"""Integration-test setup: a throwaway Postgres database + Redis db 15, created before the app is imported."""
import os
import tempfile
import uuid

import psycopg
import pytest

PG_HOST = os.environ.get("TEST_PG_HOST", "postgres")
REDIS_HOST = os.environ.get("TEST_REDIS_HOST", "redis")
PG_PASS = os.environ.get("POSTGRES_PASSWORD", "hub")
DB_NAME = f"hub_test_{uuid.uuid4().hex[:8]}"


def _admin_conn():
    return psycopg.connect(f"postgresql://hub:{PG_PASS}@{PG_HOST}:5432/postgres", autocommit=True)


try:
    with _admin_conn() as c:
        c.execute(f'CREATE DATABASE "{DB_NAME}"')
    HAVE_DB = True
except Exception:  # noqa: BLE001  (unit-only runs without infra)
    HAVE_DB = False

os.environ["DATABASE_URL"] = f"postgresql+psycopg://hub:{PG_PASS}@{PG_HOST}:5432/{DB_NAME}"
os.environ["REDIS_URL"] = f"redis://{REDIS_HOST}:6379/15"
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["MCP_SUPERVISOR_INTERVAL"] = "0.5"  # the background reconnect loop ticks quickly in tests
os.environ["DEFAULT_CREDENTIAL_STORE"] = "database"  # tests start on the built-in store; Vault tests switch explicitly


@pytest.fixture(scope="session")
def client():
    if not HAVE_DB:
        pytest.skip("Postgres not reachable (run via `just test`)")
    import redis

    redis.Redis(host=REDIS_HOST, db=15).flushdb()  # no state (e.g. login lockouts) from earlier runs
    from fastapi.testclient import TestClient

    from app.core.db import engine
    from app.main import app

    with TestClient(app) as c:
        yield c
    engine.dispose()
    with _admin_conn() as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)')
