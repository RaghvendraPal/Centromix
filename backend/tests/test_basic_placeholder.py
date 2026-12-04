import base64

from app.core.registry import referenced_secrets
from app.core.secrets import substitute


def test_basic_placeholder_builds_the_authorization_value():
    cfg = {"headers": {"Authorization": "Basic ${basic:EMAIL:TOKEN}"}}
    out = substitute(cfg, {"EMAIL": "a@b.com", "TOKEN": "tok-123"})
    assert out["headers"]["Authorization"] == "Basic " + base64.b64encode(b"a@b.com:tok-123").decode()


def test_both_secrets_count_as_referenced_so_a_missing_one_is_reported():
    assert referenced_secrets({"headers": {"Authorization": "Basic ${basic:EMAIL:TOKEN}"}}) == {"EMAIL", "TOKEN"}
