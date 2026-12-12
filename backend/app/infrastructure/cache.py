"""Redis cache & Pub/Sub service with automatic in-memory TTL fallback for demo mode."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

log = logging.getLogger("vla.cache")


class CacheStore:
    backend: str = "memory"

    def get_json(self, key: str) -> Any | None:
        raise NotImplementedError

    def set_json(self, key: str, value: Any, ttl_seconds: int = 300) -> None:
        raise NotImplementedError

    def delete(self, key: str) -> None:
        raise NotImplementedError

    def publish(self, channel: str, payload: dict[str, Any]) -> int:
        return 0

    def health(self) -> dict[str, Any]:
        return {"backend": self.backend, "reachable": True}


class MemoryCache(CacheStore):
    backend = "memory"

    def __init__(self) -> None:
        self._store: dict[str, tuple[float, str]] = {}

    def get_json(self, key: str) -> Any | None:
        item = self._store.get(key)
        if not item:
            return None
        exp, raw = item
        if exp < time.monotonic():
            self._store.pop(key, None)
            return None
        return json.loads(raw)

    def set_json(self, key: str, value: Any, ttl_seconds: int = 300) -> None:
        self._store[key] = (time.monotonic() + max(1, ttl_seconds), json.dumps(value, default=str))

    def delete(self, key: str) -> None:
        self._store.pop(key, None)


class RedisCache(CacheStore):
    backend = "redis"

    def __init__(self, url: str) -> None:
        import redis

        self._url = url
        self._client = redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2)

    def get_json(self, key: str) -> Any | None:
        try:
            raw = self._client.get(key)
            return json.loads(raw) if raw else None
        except Exception as exc:
            log.warning("redis get failed: %s", type(exc).__name__)
            return None

    def set_json(self, key: str, value: Any, ttl_seconds: int = 300) -> None:
        try:
            self._client.setex(key, max(1, ttl_seconds), json.dumps(value, default=str))
        except Exception as exc:
            log.warning("redis set failed: %s", type(exc).__name__)

    def delete(self, key: str) -> None:
        try:
            self._client.delete(key)
        except Exception as exc:
            log.warning("redis delete failed: %s", type(exc).__name__)

    def publish(self, channel: str, payload: dict[str, Any]) -> int:
        try:
            return int(self._client.publish(channel, json.dumps(payload, default=str)))
        except Exception as exc:
            log.warning("redis publish failed: %s", type(exc).__name__)
            return 0

    def health(self) -> dict[str, Any]:
        try:
            ok = bool(self._client.ping())
            return {"backend": "redis", "reachable": ok}
        except Exception as exc:
            return {"backend": "redis", "reachable": False, "error": type(exc).__name__}


def build_cache(redis_url: str | None) -> CacheStore:
    if not redis_url:
        return MemoryCache()
    try:
        return RedisCache(redis_url)
    except Exception as exc:
        log.warning("Redis cache unavailable (%s); falling back to in-memory cache", type(exc).__name__)
        return MemoryCache()
