from typing import Final

from redis.asyncio import Redis

from social_downloader.domain.ratelimit import Hit

_MS_PER_SECOND: Final = 1000


class RedisRateLimitStore:
    def __init__(self, client: Redis, prefix: str) -> None:
        if not prefix:
            raise ValueError("prefix must not be empty")
        self._client = client
        self._prefix = prefix

    def _key(self, key: str) -> str:
        return f"{self._prefix}:{key}"

    async def hit(self, key: str, window_seconds: int) -> Hit:
        if window_seconds < 1:
            raise ValueError("window_seconds must be at least 1")
        full_key = self._key(key)
        async with self._client.pipeline(transaction=True) as pipe:
            pipe.set(full_key, 0, px=window_seconds * _MS_PER_SECOND, nx=True)
            pipe.incr(full_key)
            pipe.pttl(full_key)
            results = await pipe.execute()
            _, count, ttl_ms = results
        return Hit(count=int(count), reset_after=ttl_ms / _MS_PER_SECOND)
