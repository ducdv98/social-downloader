import asyncio
from collections.abc import Awaitable, Callable

import pytest
from fakeredis import FakeAsyncRedis

from social_downloader.domain.store import Store
from social_downloader.infra.redis_store import RedisStore

# --- helpers --------------------------------------------------------------------------
#
# Every test runs its whole scenario inside ONE asyncio.run. Real redis-py connections
# belong to the event loop that opened them, and each asyncio.run starts a new loop,
# so a client must not be shared across several asyncio.run calls.
#
# FakeAsyncRedis is a subclass of redis.asyncio.Redis that talks to an in-process fake
# server. Each new instance gets its own empty server, so tests don't leak into each
# other. Tests also call the fake client directly to see what landed in "Redis".

PREFIX = "tunnel"


def _run(scenario: Callable[[], Awaitable[None]]) -> None:
    async def main() -> None:
        await scenario()

    asyncio.run(main())


# --- the Protocol ---------------------------------------------------------------------


def test_redis_store_fits_the_store_protocol() -> None:
    # mypy checks this line: RedisStore must have Store's get and set shapes.
    store: Store = RedisStore(FakeAsyncRedis(), PREFIX)
    assert store is not None


# --- basic get and set ----------------------------------------------------------------


def test_get_on_a_missing_key_returns_none() -> None:
    async def scenario() -> None:
        store = RedisStore(FakeAsyncRedis(), PREFIX)
        assert await store.get("x") is None

    _run(scenario)


def test_set_then_get_returns_the_same_bytes() -> None:
    async def scenario() -> None:
        store = RedisStore(FakeAsyncRedis(), PREFIX)
        await store.set("x", b"\x00ciphertext\xff", 90)
        assert await store.get("x") == b"\x00ciphertext\xff"

    _run(scenario)


def test_second_set_on_the_same_key_wins() -> None:
    async def scenario() -> None:
        store = RedisStore(FakeAsyncRedis(), PREFIX)
        await store.set("x", b"first", 90)
        await store.set("x", b"second", 90)
        assert await store.get("x") == b"second"

    _run(scenario)


def test_keys_are_independent() -> None:
    async def scenario() -> None:
        store = RedisStore(FakeAsyncRedis(), PREFIX)
        await store.set("a", b"A", 90)
        assert await store.get("b") is None
        assert await store.get("a") == b"A"

    _run(scenario)


# --- the key prefix -------------------------------------------------------------------
#
# The store writes "<prefix>:<key>", so one Redis can hold tunnels and, later, rate
# limits without their keys colliding.


def test_value_is_stored_under_the_prefixed_key() -> None:
    async def scenario() -> None:
        client = FakeAsyncRedis()
        store = RedisStore(client, PREFIX)
        await store.set("x", b"v", 90)
        assert await client.get("tunnel:x") == b"v"
        assert await client.get("x") is None
        assert await client.keys("*") == [b"tunnel:x"]

    _run(scenario)


def test_get_reads_the_prefixed_key() -> None:
    async def scenario() -> None:
        client = FakeAsyncRedis()
        store = RedisStore(client, PREFIX)
        await client.set("tunnel:x", b"written directly")
        await client.set("x", b"no prefix")
        assert await store.get("x") == b"written directly"

    _run(scenario)


def test_prefixes_isolate_stores_on_one_client() -> None:
    async def scenario() -> None:
        client = FakeAsyncRedis()
        tunnels = RedisStore(client, "tunnel")
        other = RedisStore(client, "other")

        await tunnels.set("x", b"T", 90)
        assert await other.get("x") is None

        await other.set("x", b"O", 90)
        assert await tunnels.get("x") == b"T"
        assert await other.get("x") == b"O"

    _run(scenario)


def test_empty_prefix_raises() -> None:
    with pytest.raises(ValueError, match="prefix must not be empty"):
        RedisStore(FakeAsyncRedis(), "")


# --- the ttl --------------------------------------------------------------------------
#
# Expiry itself is Redis's job, so no test waits for it. These tests check our part:
# sending EX with the right number of seconds. client.ttl gives the seconds left
# (-2 means the key doesn't exist, -1 means it never expires).


def test_ttl_reaches_redis() -> None:
    async def scenario() -> None:
        client = FakeAsyncRedis()
        store = RedisStore(client, PREFIX)
        await store.set("x", b"v", 90)
        assert await client.ttl("tunnel:x") == 90

    _run(scenario)


def test_overwrite_resets_the_ttl() -> None:
    async def scenario() -> None:
        client = FakeAsyncRedis()
        store = RedisStore(client, PREFIX)
        await store.set("x", b"old", 90)
        await store.set("x", b"new", 10)
        assert await client.ttl("tunnel:x") == 10
        assert await store.get("x") == b"new"

    _run(scenario)


@pytest.mark.parametrize(
    "ttl_seconds",
    [
        pytest.param(0, id="zero"),
        pytest.param(-1, id="cobalt's 'never expires' value"),
    ],
)
def test_ttl_below_one_raises_and_stores_nothing(ttl_seconds: int) -> None:
    # Same exception and message as MemoryStore: callers must not be able to tell the
    # two implementations apart (Redis alone would raise its own ResponseError).
    async def scenario() -> None:
        client = FakeAsyncRedis()
        store = RedisStore(client, PREFIX)
        with pytest.raises(ValueError, match="ttl_seconds must be at least 1"):
            await store.set("x", b"v", ttl_seconds)
        assert await client.keys("*") == []

    _run(scenario)


# --- a misconfigured client -----------------------------------------------------------


def test_client_that_decodes_responses_raises_type_error() -> None:
    # With decode_responses=True, GET returns str instead of bytes. That is a setup bug,
    # so the store refuses to hand a str to a caller that expects ciphertext bytes.
    async def scenario() -> None:
        client = FakeAsyncRedis(decode_responses=True)
        store = RedisStore(client, PREFIX)
        await store.set("x", b"v", 90)
        with pytest.raises(TypeError, match="decode_responses=False"):
            await store.get("x")

    _run(scenario)


def test_missing_key_with_a_decoding_client_is_still_none() -> None:
    # None is neither bytes nor str, so a missing key never triggers the TypeError.
    async def scenario() -> None:
        store = RedisStore(FakeAsyncRedis(decode_responses=True), PREFIX)
        assert await store.get("x") is None

    _run(scenario)
