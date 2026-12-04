from redis.asyncio import Redis


class RedisStore:
    def __init__(self, client: Redis, prefix: str) -> None:
        if not prefix:
            raise ValueError("prefix must not be empty")
        self._client = client
        self._prefix = prefix

    def _key(self, key: str) -> str:
        return f"{self._prefix}:{key}"

    async def get(self, key: str) -> bytes | None:
        value = await self._client.get(self._key(key))
        if isinstance(value, str):
            raise TypeError("RedisStore needs a client with decode_responses=False")
        return value

    async def set(self, key: str, value: bytes, ttl_seconds: int) -> None:
        if ttl_seconds < 1:
            raise ValueError("ttl_seconds must be at least 1")
        await self._client.set(self._key(key), value, ex=ttl_seconds)
