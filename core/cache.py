"""
AfterDark Tiered Cache Layer (Redis + L1 In-Memory LRU/TTL Fallback)

Automatically connects to Redis when REDIS_URL is configured and reachable.
Seamlessly degrades to a thread-safe, bounded In-Memory LRU+TTL cache when
running locally without a Redis daemon, ensuring zero-config reliability.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, Optional

logger = logging.getLogger("AfterDark.Cache")

try:
    import redis.asyncio as aioredis  # type: ignore
except ImportError:
    aioredis = None


class TieredCache:
    """Async Redis cache with automatic L1 In-Memory LRU+TTL fallback."""

    def __init__(
        self,
        redis_url: Optional[str] = None,
        namespace: str = "afterdark",
        max_memory_items: int = 2048,
        default_ttl: int = 30,
    ) -> None:
        self.redis_url = (redis_url if redis_url is not None else os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")).strip()
        self.namespace = namespace
        self.max_memory_items = max_memory_items
        self.default_ttl = default_ttl

        self._mem: "OrderedDict[str, tuple[float, str]]" = OrderedDict()
        self._mem_lock = threading.Lock()

        self._redis: Any = None
        self._redis_available: Optional[bool] = None
        self._last_probe_ts: float = 0.0
        self._probe_lock = asyncio.Lock()

        self.hits: int = 0
        self.misses: int = 0

    def _full_key(self, key: str) -> str:
        return f"{self.namespace}:{key}"

    async def _get_redis(self) -> Any:
        if aioredis is None or not self.redis_url:
            self._redis_available = False
            return None

        now = time.monotonic()
        if self._redis_available is True and self._redis is not None:
            return self._redis

        # Re-probe at most once every 60 seconds when unavailable
        if self._redis_available is False and (now - self._last_probe_ts) < 60.0:
            return None

        async with self._probe_lock:
            if self._redis_available is True and self._redis is not None:
                return self._redis
            if self._redis_available is False and (time.monotonic() - self._last_probe_ts) < 60.0:
                return None

            self._last_probe_ts = time.monotonic()
            try:
                client = aioredis.from_url(
                    self.redis_url,
                    encoding="utf-8",
                    decode_responses=True,
                    socket_connect_timeout=0.4,
                    socket_timeout=0.8,
                )
                await client.ping()
                self._redis = client
                self._redis_available = True
                logger.info(f"Connected to Redis cache backend ({self.redis_url})")
                return self._redis
            except Exception:
                if self._redis is not None:
                    try:
                        await self._redis.aclose()
                    except Exception:
                        pass
                self._redis = None
                self._redis_available = False
                return None

    def _mem_get(self, full_key: str) -> Optional[str]:
        now = time.monotonic()
        with self._mem_lock:
            entry = self._mem.get(full_key)
            if entry is None:
                return None
            expires_at, raw = entry
            if expires_at <= now:
                self._mem.pop(full_key, None)
                return None
            self._mem.move_to_end(full_key)
            return raw

    def _mem_set(self, full_key: str, raw: str, ttl: int) -> None:
        expires_at = time.monotonic() + max(1, ttl)
        with self._mem_lock:
            self._mem[full_key] = (expires_at, raw)
            self._mem.move_to_end(full_key)
            while len(self._mem) > self.max_memory_items:
                self._mem.popitem(last=False)

    async def get_json(self, key: str) -> Optional[Any]:
        full_key = self._full_key(key)
        client = await self._get_redis()
        if client is not None:
            try:
                raw = await client.get(full_key)
                if raw is not None:
                    self.hits += 1
                    return json.loads(raw)
                self.misses += 1
                return None
            except Exception:
                self._redis_available = False

        raw = self._mem_get(full_key)
        if raw is not None:
            self.hits += 1
            try:
                return json.loads(raw)
            except Exception:
                return None
        self.misses += 1
        return None

    async def set_json(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        effective_ttl = ttl if ttl is not None else self.default_ttl
        full_key = self._full_key(key)
        try:
            raw = json.dumps(value, default=str)
        except Exception:
            return

        # Always keep L1 warm as instant fallback
        self._mem_set(full_key, raw, effective_ttl)

        client = await self._get_redis()
        if client is not None:
            try:
                await client.setex(full_key, max(1, effective_ttl), raw)
            except Exception:
                self._redis_available = False

    async def invalidate_prefix(self, prefix: str) -> int:
        full_prefix = self._full_key(prefix)
        removed = 0
        with self._mem_lock:
            keys_to_drop = [k for k in self._mem.keys() if k.startswith(full_prefix)]
            for k in keys_to_drop:
                self._mem.pop(k, None)
                removed += 1

        client = await self._get_redis()
        if client is not None:
            try:
                cursor = 0
                pattern = f"{full_prefix}*"
                while True:
                    cursor, keys = await client.scan(cursor=cursor, match=pattern, count=200)
                    if keys:
                        removed += await client.delete(*keys)
                    if cursor == 0:
                        break
            except Exception:
                self._redis_available = False
        return removed

    async def clear(self) -> None:
        await self.invalidate_prefix("")

    def stats(self) -> Dict[str, Any]:
        with self._mem_lock:
            mem_entries = len(self._mem)
        total_req = self.hits + self.misses
        hit_rate = round((self.hits / total_req) * 100, 1) if total_req > 0 else 0.0
        return {
            "backend": "redis" if self._redis_available else "memory_lru",
            "redis_configured": bool(self.redis_url),
            "redis_connected": bool(self._redis_available),
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate_pct": hit_rate,
            "l1_entries": mem_entries,
        }


app_cache = TieredCache()
