from __future__ import annotations

import pytest

from dodo.core.types import CacheSource
from dodo.storage.cache import CacheReadResult, InMemoryCache, LayeredCache


class FakeL2Cache:
    def __init__(self) -> None:
        self.items: dict[str, object] = {}

    async def get(self, key: str):
        return self.items.get(key)

    async def get_with_meta(self, key: str) -> CacheReadResult:
        if key not in self.items:
            return CacheReadResult(value=None, source=CacheSource.MISS)
        return CacheReadResult(value=self.items[key], source=CacheSource.L2)

    async def set(self, key: str, value):
        self.items[key] = value

    async def delete(self, key: str) -> None:
        self.items.pop(key, None)


@pytest.mark.asyncio
async def test_layered_cache_promotes_l2_hit_into_l1() -> None:
    l1 = InMemoryCache()
    l2 = FakeL2Cache()
    await l2.set("compiled_static_prompt_cache:key", "cached-prompt")
    cache = LayeredCache(l1=l1, l2=l2)

    result = await cache.get_with_meta("compiled_static_prompt_cache:key")

    assert result.source == CacheSource.L2
    assert result.value == "cached-prompt"
    assert await l1.get("compiled_static_prompt_cache:key") == "cached-prompt"
