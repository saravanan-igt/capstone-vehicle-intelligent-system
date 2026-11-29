"""Request rate limiting: Redis fixed windows (shared across replicas) with an in-process fallback.

Keys are hashed, so client IPs and credentials are never stored in Redis in clear text."""

import hashlib
import logging
import threading
import time
from collections import OrderedDict
from typing import Protocol

log = logging.getLogger(__name__)


class RateLimiter(Protocol):
    def hit(self, scope: str, identity: str, limit: int, window_s: int = 60) -> tuple[bool, int]:
        """Returns (allowed, seconds_until_reset)."""
        ...


def _key(scope: str, identity: str, window: int) -> str:
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
    return f"vla:rl:{scope}:{digest}:{window}"


class MemoryRateLimiter:
    def __init__(self, max_keys: int = 50_000) -> None:
        self._counts: OrderedDict[str, int] = OrderedDict()
        self._lock = threading.Lock()
        self._max = max_keys

    def hit(self, scope: str, identity: str, limit: int, window_s: int = 60) -> tuple[bool, int]:
        now = time.time()
        window = int(now // window_s)
        key = _key(scope, identity, window)
        with self._lock:
            count = self._counts.pop(key, 0) + 1
            self._counts[key] = count
            while len(self._counts) > self._max:
                self._counts.popitem(last=False)
        return count <= limit, int(window_s - (now % window_s)) + 1


class RedisRateLimiter:
    def __init__(self, url: str) -> None:
        import redis

        self._redis = redis.Redis.from_url(url, socket_timeout=0.3, socket_connect_timeout=0.3)
        self._fallback = MemoryRateLimiter()

    def hit(self, scope: str, identity: str, limit: int, window_s: int = 60) -> tuple[bool, int]:
        now = time.time()
        key = _key(scope, identity, int(now // window_s))
        try:
            pipe = self._redis.pipeline()
            pipe.incr(key)
            pipe.expire(key, window_s * 2, nx=True)
            count = int(pipe.execute()[0])
        except Exception as exc:  # cache outage: degrade to per-process limits rather than none
            log.warning("rate limiter store unavailable (%s); using in-process limits", type(exc).__name__)
            return self._fallback.hit(scope, identity, limit, window_s)
        return count <= limit, int(window_s - (now % window_s)) + 1


def build_rate_limiter(redis_url: str | None) -> RateLimiter:
    return RedisRateLimiter(redis_url) if redis_url else MemoryRateLimiter()
