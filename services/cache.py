"""Short-TTL cache helper using Redis when configured, with an in-memory fallback."""
from __future__ import annotations

import json
import os
import time
from typing import Any

_mem_cache: dict[str, tuple[float, str]] = {}
_redis_client: Any = None


def _get_redis():
    global _redis_client
    url = os.getenv("REDIS_URL", "").strip()
    if not url:
        return None
    if _redis_client is not None:
        return _redis_client
    try:
        import redis

        client = redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=1.0, socket_timeout=1.0)
        client.ping()
        _redis_client = client
        return _redis_client
    except Exception:
        return None


def cache_get(key: str) -> Any | None:
    client = _get_redis()
    if client is not None:
        try:
            raw = client.get(key)
            return json.loads(raw) if raw is not None else None
        except Exception:
            pass
    entry = _mem_cache.get(key)
    if entry is None:
        return None
    exp, raw = entry
    if time.monotonic() > exp:
        _mem_cache.pop(key, None)
        return None
    return json.loads(raw)


def cache_set(key: str, value: Any, ttl_seconds: int = 30) -> None:
    raw = json.dumps(value, default=str)
    client = _get_redis()
    if client is not None:
        try:
            client.setex(key, int(ttl_seconds), raw)
            return
        except Exception:
            pass
    _mem_cache[key] = (time.monotonic() + int(ttl_seconds), raw)


def cache_delete(key: str) -> None:
    client = _get_redis()
    if client is not None:
        try:
            client.delete(key)
        except Exception:
            pass
    _mem_cache.pop(key, None)


def redis_ping() -> bool:
    url = os.getenv("REDIS_URL", "").strip()
    if not url:
        return False
    try:
        import redis

        client = redis.Redis.from_url(url, socket_connect_timeout=1.0, socket_timeout=1.0)
        return bool(client.ping())
    except Exception:
        return False
