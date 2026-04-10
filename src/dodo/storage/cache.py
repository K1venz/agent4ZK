from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Protocol

from dodo.core.types import CacheSource
from dodo.settings import Settings


@dataclass(slots=True)
class CacheReadResult:
    value: Any | None
    source: CacheSource


class AsyncCache(Protocol):
    async def get(self, key: str) -> Any | None: ...
    async def get_with_meta(self, key: str) -> CacheReadResult: ...
    async def set(self, key: str, value: Any) -> None: ...
    async def delete(self, key: str) -> None: ...


class InMemoryCache:
    def __init__(self) -> None:
        self._items: dict[str, Any] = {}

    async def get(self, key: str) -> Any | None:
        return self._items.get(key)

    async def get_with_meta(self, key: str) -> CacheReadResult:
        value = self._items.get(key)
        if value is None:
            return CacheReadResult(value=None, source=CacheSource.MISS)
        return CacheReadResult(value=value, source=CacheSource.L1)

    async def set(self, key: str, value: Any) -> None:
        self._items[key] = value

    async def delete(self, key: str) -> None:
        self._items.pop(key, None)


class RedisCache:
    def __init__(self, *, url: str, key_prefix: str = "dodo", ttl_seconds: int = 3600) -> None:
        self.url = url
        self.key_prefix = key_prefix
        self.ttl_seconds = ttl_seconds
        self._client = self._build_client(url)

    async def get(self, key: str) -> Any | None:
        result = await self.get_with_meta(key)
        return result.value

    async def get_with_meta(self, key: str) -> CacheReadResult:
        payload = await self._client.get(self._key(key))
        if payload is None:
            return CacheReadResult(value=None, source=CacheSource.MISS)
        if isinstance(payload, bytes):
            payload = payload.decode("utf-8", errors="ignore")
        return CacheReadResult(value=json.loads(payload), source=CacheSource.L2)

    async def set(self, key: str, value: Any) -> None:
        payload = json.dumps(value, ensure_ascii=False)
        await self._client.set(self._key(key), payload, ex=self.ttl_seconds)

    async def delete(self, key: str) -> None:
        await self._client.delete(self._key(key))

    def _key(self, key: str) -> str:
        return f"{self.key_prefix}:{key}"

    def _build_client(self, url: str):
        try:
            from redis.asyncio import from_url
        except ModuleNotFoundError as exc:
            raise RuntimeError("redis dependency is not installed") from exc
        return from_url(url, encoding="utf-8", decode_responses=False)


class LayeredCache:
    def __init__(self, *, l1: AsyncCache, l2: AsyncCache | None = None) -> None:
        self.l1 = l1
        self.l2 = l2

    async def get(self, key: str) -> Any | None:
        result = await self.get_with_meta(key)
        return result.value

    async def get_with_meta(self, key: str) -> CacheReadResult:
        l1_result = await self.l1.get_with_meta(key)
        if l1_result.source != CacheSource.MISS:
            return l1_result
        if self.l2 is None:
            return l1_result
        l2_result = await self.l2.get_with_meta(key)
        if l2_result.source == CacheSource.L2 and l2_result.value is not None:
            await self.l1.set(key, l2_result.value)
        return l2_result

    async def set(self, key: str, value: Any) -> None:
        await self.l1.set(key, value)
        if self.l2 is not None:
            await self.l2.set(key, value)

    async def delete(self, key: str) -> None:
        await self.l1.delete(key)
        if self.l2 is not None:
            await self.l2.delete(key)


def build_cache(settings: Settings) -> AsyncCache:
    l1 = InMemoryCache()
    if not settings.redis_url:
        return LayeredCache(l1=l1)
    try:
        l2 = RedisCache(
            url=settings.redis_url,
            key_prefix=settings.redis_key_prefix,
            ttl_seconds=settings.redis_cache_ttl_seconds,
        )
    except RuntimeError:
        return LayeredCache(l1=l1)
    return LayeredCache(l1=l1, l2=l2)
