"""Stale-while-revalidate: slow loaders are not awaited again once a value exists."""
import asyncio

from app.core import cache


def test_stale_value_is_returned_at_once_and_refreshed_once_in_the_background():
    calls = []

    async def loader():
        calls.append(1)
        await asyncio.sleep(0.2)
        return len(calls)

    async def go():
        key = "swr:test"
        await cache.delete(key)
        assert await cache.cached_swr(key, loader, fresh_ttl=1) == 1  # first load waits
        assert await cache.cached_swr(key, loader, fresh_ttl=1) == 1 and len(calls) == 1  # fresh: no reload
        await asyncio.sleep(1.1)  # now stale
        assert await cache.cached_swr(key, loader, fresh_ttl=1) == 1  # returned immediately, old value
        await cache.cached_swr(key, loader, fresh_ttl=1)  # second caller must not start another refresh
        await asyncio.sleep(0.4)
        assert len(calls) == 2
        assert await cache.cached_swr(key, loader, fresh_ttl=1) == 2  # refreshed in the background
        await cache.delete(key)

    asyncio.run(go())
