import importlib.util
from pathlib import Path

import pytest


path = Path(__file__).resolve().parents[2] / "frontend" / "core" / "oauth_popup.py"
spec = importlib.util.spec_from_file_location("oauth_popup_origin_test", path)
popup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(popup)


def test_desktop_popup_targets_api(monkeypatch):
    monkeypatch.setenv("DESKTOP_MODE", "true")
    monkeypatch.setenv("PUBLIC_URL", "http://127.0.0.1:8501")
    monkeypatch.setenv("PUBLIC_API_URL", "http://127.0.0.1:8000/")
    output = []
    monkeypatch.setattr(popup.components, "html", lambda html, height: output.append(html))
    popup.render("webex")
    assert 'const BASE = "http://127.0.0.1:8000", PATH = "/api/oauth/webex/launch";' in output[0]


def test_web_popup_keeps_public_origin(monkeypatch):
    monkeypatch.delenv("DESKTOP_MODE", raising=False)
    monkeypatch.setenv("PUBLIC_URL", "https://example.com/")
    output = []
    monkeypatch.setattr(popup.components, "html", lambda html, height: output.append(html))
    popup.render("webex")
    assert 'const BASE = "https://example.com", PATH = "/api/oauth/webex/launch";' in output[0]


def test_desktop_missing_api_origin_is_explicit(monkeypatch):
    monkeypatch.setenv("DESKTOP_MODE", "true")
    monkeypatch.delenv("PUBLIC_API_URL", raising=False)
    with pytest.raises(RuntimeError, match="PUBLIC_API_URL"):
        popup.render("webex")
