import yaml

from app.core import registry


def test_catalog_is_read_as_utf8(tmp_path, monkeypatch):
    catalog_path = tmp_path / "catalog.yaml"
    catalog_path.write_text(yaml.safe_dump({"catalog": [{"name": "Webex", "icon": "💬"}]}, allow_unicode=True),
                            encoding="utf-8")
    monkeypatch.setattr(registry, "CATALOG_PATH", catalog_path)

    assert registry.load_catalog() == [{"name": "Webex", "icon": "💬"}]
