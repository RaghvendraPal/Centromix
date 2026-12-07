import asyncio
import shutil
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core import agents, apm_definitions, skills
from app.core.db import Base


def test_bundled_definitions_are_used_by_runtime():
    assert len(skills.BUILTIN) == 17
    assert skills.BUILTIN == apm_definitions.load_skills()
    jira = agents.spec_for(SimpleNamespace(id="jira", name="Jira", adapter=None, config={}))
    assert jira["instructions"] == apm_definitions.load_agents()["jira"]["instructions"]
    assert jira["label"] == "Jira agent"
    assert "approval" in jira["instructions"]


def test_edits_to_package_are_loaded_and_bad_files_fail(monkeypatch, tmp_path):
    source = apm_definitions._root()
    shutil.copytree(source, tmp_path / "package")
    monkeypatch.setenv("CENTROMIX_APM_DIR", str(tmp_path / "package"))
    path = tmp_path / "package" / "skills" / "jira-attention" / "SKILL.md"
    path.write_text(path.read_text(encoding="utf-8").replace("Finish by offering", "Then finish by offering"), encoding="utf-8")
    assert "Then finish by offering" in apm_definitions.load_skills()[0]["instructions"]
    path.unlink()
    with pytest.raises(RuntimeError, match="Missing required APM skills"):
        apm_definitions.load_skills()
    agent_path = tmp_path / "package" / "agents" / "jira-agent.agent.md"
    agent_path.write_text("invalid", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Cannot load APM definition"):
        apm_definitions.load_agents()


def test_skill_database_override_and_reset_are_preserved(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'skills.db').as_posix()}")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(skills, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    original = next(item for item in skills.all_skills() if item["id"] == "jira-attention")
    skills.upsert("jira-attention", {"title": "Custom", "description": "Custom description",
                                     "instructions": "Custom instructions", "applies_to": ["jira"]})
    overridden = next(item for item in skills.all_skills() if item["id"] == "jira-attention")
    assert overridden["overridden"] and overridden["instructions"] == "Custom instructions"
    skills.delete("jira-attention")
    reset = next(item for item in skills.all_skills() if item["id"] == "jira-attention")
    assert not reset["overridden"] and reset["instructions"] == original["instructions"]
    engine.dispose()


def test_router_uses_packaged_skill_and_agent(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'routing.db').as_posix()}")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(skills, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    spec = agents.spec_for(SimpleNamespace(id="jira", name="Jira", adapter=None, config={}))
    available = skills.available([spec])

    async def route_model(messages, tools, system, max_tokens, pid=None):
        assert "jira-attention" in system
        return [{"type": "text", "text": '{"agents":["jira"],"skills":["jira-attention"],"reason":"assigned"}'}]

    monkeypatch.setattr(agents.llm, "step", route_model)
    route = asyncio.run(agents.route([{"role": "user", "content": "My assigned issues"}], [spec], available, None))
    assert route["agents"] == ["jira"] and route["skills"] == ["jira-attention"]
    skill = next(item for item in available if item["id"] == "jira-attention")
    prompt = agents.system_prompt("Base", [spec], [skill])
    assert spec["instructions"] in prompt and skill["instructions"] in prompt
    engine.dispose()
