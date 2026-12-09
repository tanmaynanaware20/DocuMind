import json
import os
import time
import hashlib
from typing import Any, Dict, Optional

try:
    import redis
except ImportError:  # pragma: no cover
    redis = None


class RedisCacheService:
    """
    Redis-backed cache and task-state store with automatic in-memory fallback
    when Redis is unavailable in local dev or CI test environments.
    """

    def __init__(self, redis_url: Optional[str] = None, ttl_seconds: int = 1800):
        self.redis_url = redis_url or os.getenv("REDIS_URL", "redis://localhost:6379/0")
        self.ttl_seconds = ttl_seconds
        self._client = None
        self._redis_available = False
        self._memory_store: Dict[str, Dict[str, Any]] = {}
        self._connect()

    def _connect(self) -> None:
        if redis is None or not self.redis_url:
            self._redis_available = False
            return
        try:
            client = redis.from_url(
                self.redis_url,
                decode_responses=True,
                socket_connect_timeout=0.5,
                socket_timeout=0.5,
            )
            client.ping()
            self._client = client
            self._redis_available = True
        except Exception:
            self._client = None
            self._redis_available = False

    @property
    def backend_name(self) -> str:
        return "redis" if self._redis_available else "memory_fallback"

    def health_check(self) -> Dict[str, Any]:
        if self._client is not None:
            try:
                self._client.ping()
                self._redis_available = True
            except Exception:
                self._redis_available = False
        return {
            "backend": self.backend_name,
            "connected": self._redis_available,
        }

    @staticmethod
    def build_key(namespace: str, raw_key: str) -> str:
        digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:24]
        return f"documind:{namespace}:{digest}"

    def get_json(self, key: str) -> Optional[Any]:
        if self._redis_available and self._client is not None:
            try:
                raw = self._client.get(key)
                return json.loads(raw) if raw is not None else None
            except Exception:
                self._redis_available = False

        entry = self._memory_store.get(key)
        if not entry:
            return None
        if time.time() > entry["expires_at"]:
            self._memory_store.pop(key, None)
            return None
        return entry["value"]

    def set_json(self, key: str, value: Any, ttl_seconds: Optional[int] = None) -> None:
        ttl = ttl_seconds or self.ttl_seconds
        if self._redis_available and self._client is not None:
            try:
                self._client.setex(key, ttl, json.dumps(value))
                return
            except Exception:
                self._redis_available = False

        if len(self._memory_store) >= 500:
            oldest_key = next(iter(self._memory_store))
            self._memory_store.pop(oldest_key, None)
        self._memory_store[key] = {
            "value": value,
            "expires_at": time.time() + ttl,
        }

    def delete(self, key: str) -> None:
        if self._redis_available and self._client is not None:
            try:
                self._client.delete(key)
            except Exception:
                self._redis_available = False
        self._memory_store.pop(key, None)


redis_cache = RedisCacheService()
