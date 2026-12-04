"""Read or create a persistent application key, using Windows DPAPI for desktop installs."""
import ctypes
import os
from pathlib import Path
from typing import Callable

_DPAPI_PREFIX = b"VERGE-DPAPI\x00"


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    if os.name != "nt":
        raise RuntimeError("Windows DPAPI is only available on Windows")

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    source_buffer = ctypes.create_string_buffer(data)
    source = _DataBlob(len(data), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = _DataBlob()
    function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    function.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.c_wchar_p,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_DataBlob),
    ] if protect else [
        ctypes.POINTER(_DataBlob),
        ctypes.POINTER(ctypes.c_wchar_p),
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_DataBlob),
    ]
    function.restype = ctypes.c_int
    if not function(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(target)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        kernel32.LocalFree(target.pbData)


def _write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if os.name != "nt":
        os.chmod(path, 0o600)


def read_or_create_key(path: Path, generate: Callable[[], bytes], *, protect_with_dpapi: bool) -> bytes:
    """Return a key from disk; desktop keys are DPAPI-protected and scoped to the current Windows user."""
    if path.exists():
        stored = path.read_bytes()
        if protect_with_dpapi:
            if stored.startswith(_DPAPI_PREFIX):
                return _dpapi(stored[len(_DPAPI_PREFIX):], protect=False)
            # Migrate an existing plaintext local key without changing the key itself.
            _write_private(path, _DPAPI_PREFIX + _dpapi(stored, protect=True))
            return stored
        return stored

    value = generate()
    stored = _DPAPI_PREFIX + _dpapi(value, protect=True) if protect_with_dpapi else value
    _write_private(path, stored)
    return value
