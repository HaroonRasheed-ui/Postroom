"""Short-TTL cache helper using Redis when configured, with an in-memory fallback."""
from __future__ import annotations

import os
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
