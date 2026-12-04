import os

import pytest

from app.core.local_key import read_or_create_key


def test_plain_key_file_is_created_once(tmp_path):
    path = tmp_path / "key"
    first = read_or_create_key(path, lambda: b"first", protect_with_dpapi=False)

    assert first == b"first"
    assert read_or_create_key(path, lambda: b"second", protect_with_dpapi=False) == b"first"


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI is only available on Windows")
def test_dpapi_key_file_is_protected_and_reused(tmp_path):
    path = tmp_path / "key"
    key = b"test-only-key"

    assert read_or_create_key(path, lambda: key, protect_with_dpapi=True) == key
    assert path.read_bytes() != key
    assert read_or_create_key(path, lambda: b"other", protect_with_dpapi=True) == key
