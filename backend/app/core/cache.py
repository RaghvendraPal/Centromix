"""Redis cache with an in-process fallback.

Used for short-lived data: MCP/Webex responses, the current user, OAuth state.
If Redis is unreachable the app keeps working (per-process memory, same TTL semantics).
"""
import asyncio
import json
import logging
import time
from typing import Any

import redis.asyncio as aioredis

from .config import settings
from .runtime_settings import rt

log = logging.getLogger(__name__)
_redis: aioredis.Redis | None = None
_mem: dict[str, tuple[float, str]] = {}
_warned = False


def _client() -> aioredis.Redis:
    global _redis
    if _redis is None:
        _redis = aioredis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=1.5)
    return _redis


def _fail(e: Exception) -> None:
    global _warned
    if not _warned:
        log.warning("Redis unavailable (%s); using in-process cache", e)
        _warned = True


async def get_json(key: str) -> Any | None:
    if settings.desktop_mode:
        hit = _mem.get(key)
        raw = hit[1] if hit and hit[0] > time.time() else None
        return json.loads(raw) if raw is not None else None
    try:
        raw = await _client().get(key)
    except Exception as e:  # noqa: BLE001
        _fail(e)
        hit = _mem.get(key)
        raw = hit[1] if hit and hit[0] > time.time() else None
    return json.loads(raw) if raw is not None else None


async def set_json(key: str, value: Any, ttl: int | None = None) -> None:
    ttl = ttl or rt.cache_ttl
    raw = json.dumps(value)
    if settings.desktop_mode:
        _mem[key] = (time.time() + ttl, raw)
        return
    try:
        await _client().set(key, raw, ex=ttl)
    except Exception as e:  # noqa: BLE001
        _fail(e)
        _mem[key] = (time.time() + ttl, raw)


async def pop_json(key: str) -> Any | None:
    """Get and delete (single-use values such as OAuth state)."""
    val = await get_json(key)
    await delete(key)
    return val


async def delete(key: str) -> None:
    _mem.pop(key, None)
    if settings.desktop_mode:
        return
    try:
        await _client().delete(key)
    except Exception as e:  # noqa: BLE001
        _fail(e)


async def invalidate_prefix(prefix: str) -> None:
    for k in [k for k in _mem if k.startswith(prefix)]:
        _mem.pop(k, None)
    if settings.desktop_mode:
        return
    try:
        r = _client()
        keys = [k async for k in r.scan_iter(match=f"{prefix}*", count=200)]
        if keys:
            await r.delete(*keys)
    except Exception as e:  # noqa: BLE001
        _fail(e)


async def cached(key: str, loader, ttl: int | None = None):
    """Return the cached value or await loader() and cache its result."""
    hit = await get_json(key)
    if hit is not None:
        return hit
    value = await loader()
    await set_json(key, value, ttl)
    return value


_refreshing: dict[str, "asyncio.Task"] = {}


async def cached_swr(key: str, loader, fresh_ttl: int, stale_ttl: int = 3600):
    """Stale-while-revalidate for slow loaders. Within `fresh_ttl` seconds the cached value is returned. Older (up to
    `stale_ttl`) it is still returned at once while ONE background refresh updates it, so a caller never waits for the
    slow load again; only the very first load (no value at all) waits."""
    hit = await get_json(key)
    if hit is not None:
        if time.time() - hit["at"] > fresh_ttl and key not in _refreshing:
            async def refresh():
                try:
                    await set_json(key, {"at": time.time(), "v": await loader()}, stale_ttl)
                except Exception as e:  # noqa: BLE001
                    log.warning("background refresh of %s failed: %s", key, e)
                finally:
                    _refreshing.pop(key, None)

            _refreshing[key] = asyncio.create_task(refresh())
        return hit["v"]
    value = await loader()
    await set_json(key, {"at": time.time(), "v": value}, stale_ttl)
    return value


async def close() -> None:
    if _redis is not None and not settings.desktop_mode:
        await _redis.aclose()


async def incr(key: str, ttl: int) -> int:
    """Atomic counter with expiry set on first increment (rate limiting)."""
    if settings.desktop_mode:
        hit = _mem.get(key)
        n = (int(hit[1]) if hit and hit[0] > time.time() else 0) + 1
        _mem[key] = (hit[0] if hit and hit[0] > time.time() else time.time() + ttl, str(n))
        return n
    try:
        r = _client()
        n = await r.incr(key)
        if n == 1:
            await r.expire(key, ttl)
        return int(n)
    except Exception as e:  # noqa: BLE001
        _fail(e)
        hit = _mem.get(key)
        n = (int(hit[1]) if hit and hit[0] > time.time() else 0) + 1
        _mem[key] = (hit[0] if hit and hit[0] > time.time() else time.time() + ttl, str(n))
        return n
