from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final

from redis.asyncio import Redis

REDIS_TIMEOUT_SECONDS: Final = 5.0


@asynccontextmanager
async def connect_redis(url: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(
        url,
        decode_responses=False,
        socket_connect_timeout=REDIS_TIMEOUT_SECONDS,
        socket_timeout=REDIS_TIMEOUT_SECONDS,
    )
    try:
        await client.ping()
        yield client
    finally:
        await client.aclose()
