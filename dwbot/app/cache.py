import hashlib
import json
from typing import Any

METADATA_CACHE_VERSION = "v3"


class MetadataCache:
    """Кэш для метаданных медиафайлов в Redis."""

    def __init__(self, redis, ttl_seconds: int = 3600):
        self.redis = redis
        self.ttl = ttl_seconds

    def _key(self, url: str) -> str:
        """Генерирует ключ кэша на основе URL."""
        url_hash = hashlib.md5(url.encode()).hexdigest()
        return f"metadata:{METADATA_CACHE_VERSION}:{url_hash}"

    async def get(self, url: str) -> dict[str, Any] | None:
        """Получает метаданные из кэша."""
        data = await self.redis.get(self._key(url))
        if data:
            if isinstance(data, bytes):
                data = data.decode()
            return json.loads(data)
        return None

    async def set(self, url: str, metadata: dict[str, Any]) -> None:
        """Сохраняет метаданные в кэш."""
        await self.redis.setex(self._key(url), self.ttl, json.dumps(metadata))
