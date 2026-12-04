from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core import registry
from app.core.db import Base
from app.core.models import Plugin


def test_desktop_demo_config_migration_preserves_live_settings(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'plugins.db').as_posix()}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(registry, "SessionLocal", session)
    monkeypatch.setattr(registry.settings, "desktop_mode", True)
    live_config = {"url": "https://example.com/mcp", "headers": {"Authorization": "Bearer ${TOKEN}"}}
    with session() as db:
        db.add_all([
            Plugin(id="webex", name="Webex", enabled=True, adapter="webex",
                   config={**live_config, "mock": "webex"}, secret_names=["TOKEN"]),
            Plugin(id="jira-demo", name="Jira (demo)", enabled=True, adapter="jira",
                   config={"mock": "jira", "url": "https://example.com/jira"}, secret_names=["JIRA_TOKEN"]),
            Plugin(id="jira-live", name="Jira", enabled=True, adapter="jira", config=live_config),
        ])
        db.commit()
    manager = registry.MCPClientManager()
    reg = registry.PluginRegistry(manager)
    reg.remove_desktop_demo_configuration()
    reg.remove_desktop_demo_configuration()
    with session() as db:
        webex = db.get(Plugin, "webex")
        jira = db.get(Plugin, "jira-demo")
        live = db.get(Plugin, "jira-live")
        assert webex.config == live_config
        assert webex.enabled and webex.secret_names == ["TOKEN"]
        assert jira.config == {"url": "https://example.com/jira"}
        assert not jira.enabled and jira.secret_names == ["JIRA_TOKEN"]
        assert live.enabled and live.config == live_config
    engine.dispose()


def test_demo_config_migration_does_not_run_on_server(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'plugins.db').as_posix()}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(registry, "SessionLocal", session)
    monkeypatch.setattr(registry.settings, "desktop_mode", False)
    with session() as db:
        db.add(Plugin(id="webex", name="Webex", enabled=True, config={"mock": "webex"}))
        db.commit()
    registry.PluginRegistry(registry.MCPClientManager()).remove_desktop_demo_configuration()
    with session() as db:
        assert db.get(Plugin, "webex").config == {"mock": "webex"}
    engine.dispose()
