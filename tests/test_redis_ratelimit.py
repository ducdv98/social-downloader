"""RedisRateLimitStore: the fixed-window counters in Redis (Phase 8, item 3a).

cobalt uses rate-limit-redis, whose Lua script (dist/index.mjs lines 1-20) runs PTTL,
then either `SET key 1 PX windowMs` (no window yet) or INCR. We send three plain
commands in one MULTI/EXEC transaction instead:

    SET key 0 PX <window ms> NX    only creates the key (and its expiry) when missing
    INCR key                       always adds 1
    PTTL key                       milliseconds left in the window

The result matches MemoryRateLimitStore (tests/test_memory_ratelimit.py): the window
starts at the first hit, later hits never move its end, and the next hit after the
end starts a new window.

There is no fake clock here: FakeAsyncRedis reads the real time. A test "moves time
forward" by shortening the key's lifetime with PEXPIRE, which is what the remaining
time looks like after that many seconds have passed.
"""

import asyncio
from collections.abc import Awaitable, Callable

import pytest
from fakeredis import FakeAsyncRedis, FakeServer
from redis.asyncio.client import Pipeline

from social_downloader.domain.ratelimit import Hit, RateLimitStore
from social_downloader.infra.redis_ratelimit import RedisRateLimitStore

PREFIX = "ratelimit"

# --- helpers --------------------------------------------------------------------------
#
# Every test runs its whole scenario inside ONE asyncio.run, because a redis client
# belongs to the event loop that first used it (see tests/test_redis_store.py).


def _run(scenario: Callable[[], Awaitable[None]]) -> None:
    async def main() -> None:
        await scenario()

    asyncio.run(main())


def _approx(seconds: float) -> object:
    # A few milliseconds of real time pass between SET and PTTL.
    return pytest.approx(seconds, abs=0.05)


async def _let_window_end(client: FakeAsyncRedis, full_key: str) -> None:
    """Make the window end now: 1 ms left, then wait for it to expire."""
    await client.pexpire(full_key, 1)
    await asyncio.sleep(0.01)


# --- the Protocol ---------------------------------------------------------------------


def test_redis_store_fits_the_rate_limit_store_protocol() -> None:
    # mypy checks this line: the store must have the Protocol's hit shape.
    store: RateLimitStore = RedisRateLimitStore(FakeAsyncRedis(), PREFIX)
    assert store is not None


def test_protocol_can_be_checked_at_runtime() -> None:
    # get_rate_limit_store (api/app.py) checks app.state with isinstance.
    assert isinstance(RedisRateLimitStore(FakeAsyncRedis(), PREFIX), RateLimitStore)


def test_empty_prefix_raises() -> None:
    with pytest.raises(ValueError, match="prefix must not be empty"):
        RedisRateLimitStore(FakeAsyncRedis(), "")


# --- counting inside one window -------------------------------------------------------


def test_first_hit_starts_a_window() -> None:
    async def scenario() -> None:
        store = RedisRateLimitStore(FakeAsyncRedis(), PREFIX)
        hit = await store.hit("api:x", 60)
        assert hit.count == 1
        assert hit.reset_after == _approx(60.0)

    _run(scenario)


def test_hit_returns_a_hit() -> None:
    async def scenario() -> None:
        store = RedisRateLimitStore(FakeAsyncRedis(), PREFIX)
        hit = await store.hit("api:x", 60)
        assert isinstance(hit, Hit)
        assert type(hit.count) is int
        assert type(hit.reset_after) is float

    _run(scenario)


def test_hits_count_up() -> None:
    async def scenario() -> None:
        store = RedisRateLimitStore(FakeAsyncRedis(), PREFIX)
        counts = [(await store.hit("api:x", 60)).count for _ in range(5)]
        assert counts == [1, 2, 3, 4, 5]

    _run(scenario)


def test_store_counts_past_any_limit() -> None:
    # The store knows no limit; blocked requests still count, as in cobalt.
    async def scenario() -> None:
        store = RedisRateLimitStore(FakeAsyncRedis(), PREFIX)
        for _ in range(24):
            await store.hit("api:x", 60)
        assert (await store.hit("api:x", 60)).count == 25

    _run(scenario)


# (window_seconds, expected reset_after on the first hit)
WINDOW_CASES = [
    pytest.param(1, 1.0, id="1 second"),
    pytest.param(10, 10.0, id="10 seconds"),
    pytest.param(60, 60.0, id="the default minute"),
    pytest.param(3600, 3600.0, id="an hour"),
]


@pytest.mark.parametrize(("window_seconds", "expected"), WINDOW_CASES)
def test_window_length_comes_from_the_call(
    window_seconds: int, expected: float
) -> None:
    async def scenario() -> None:
        store = RedisRateLimitStore(FakeAsyncRedis(), PREFIX)
        hit = await store.hit("api:x", window_seconds)
        assert hit.reset_after == _approx(expected)

    _run(scenario)


def test_reset_after_is_in_seconds_not_milliseconds() -> None:
    # PTTL answers 1500 (ms); Hit.reset_after must be 1.5 (s).
    async def scenario() -> None:
        client = FakeAsyncRedis()
        store = RedisRateLimitStore(client, PREFIX)
        await store.hit("api:x", 60)
        await client.pexpire("ratelimit:api:x", 1500)
        hit = await store.hit("api:x", 60)
        assert hit.count == 2
        assert hit.reset_after == _approx(1.5)

    _run(scenario)


def test_later_hits_do_not_extend_the_window() -> None:
    # Fixed window: NX keeps the expiry from the first hit. A store that reset the
    # expiry on every hit would answer 60 here.
    async def scenario() -> None:
        client = FakeAsyncRedis()
        store = RedisRateLimitStore(client, PREFIX)
        await store.hit("api:x", 60)
        await client.pexpire("ratelimit:api:x", 30_000)  # "30 seconds later"
        hit = await store.hit("api:x", 60)
        assert hit.count == 2
        assert hit.reset_after == _approx(30.0)
        assert await client.pttl("ratelimit:api:x") <= 30_000

    _run(scenario)


def test_a_different_window_on_a_later_hit_does_not_move_the_end() -> None:
    # Only the first hit of a window sets its length.
    async def scenario() -> None:
        store = RedisRateLimitStore(FakeAsyncRedis(), PREFIX)
        await store.hit("api:x", 60)
        hit = await store.hit("api:x", 3600)
        assert hit.reset_after == _approx(60.0)

    _run(scenario)


# --- the window boundary --------------------------------------------------------------


def test_after_the_window_ends_a_new_one_starts() -> None:
    async def scenario() -> None:
        client = FakeAsyncRedis()
        store = RedisRateLimitStore(client, PREFIX)
        for _ in range(3):
            await store.hit("api:x", 60)
        await _let_window_end(client, "ratelimit:api:x")
        hit = await store.hit("api:x", 60)
        assert hit.count == 1
        assert hit.reset_after == _approx(60.0)

    _run(scenario)


def test_a_client_blocked_in_one_window_is_fresh_in_the_next() -> None:
    async def scenario() -> None:
        client = FakeAsyncRedis()
        store = RedisRateLimitStore(client, PREFIX)
        for _ in range(30):
            await store.hit("api:x", 60)
        await _let_window_end(client, "ratelimit:api:x")
        assert (await store.hit("api:x", 60)).count == 1
        assert (await store.hit("api:x", 60)).count == 2

    _run(scenario)


# --- what lands in Redis --------------------------------------------------------------


def test_counter_is_stored_under_the_prefixed_key() -> None:
    async def scenario() -> None:
        client = FakeAsyncRedis()
        store = RedisRateLimitStore(client, PREFIX)
        for _ in range(3):
            await store.hit("api:abc", 60)
        assert await client.keys("*") == [b"ratelimit:api:abc"]
        assert await client.get("ratelimit:api:abc") == b"3"

    _run(scenario)


def test_the_key_has_an_expiry_of_at_most_one_window() -> None:
    # A key without an expiry (PTTL -1) would count forever and block the client
    # for good. cobalt's Lua script resets such a key; ours never creates one.
    async def scenario() -> None:
        client = FakeAsyncRedis()
        store = RedisRateLimitStore(client, PREFIX)
        for _ in range(5):
            await store.hit("api:x", 60)
        assert 0 < await client.pttl("ratelimit:api:x") <= 60_000

    _run(scenario)


def test_keys_are_independent() -> None:
    async def scenario() -> None:
        store = RedisRateLimitStore(FakeAsyncRedis(), PREFIX)
        await store.hit("api:a", 60)
        await store.hit("api:a", 60)
        assert (await store.hit("api:b", 60)).count == 1
        assert (await store.hit("tunnel:a", 60)).count == 1
        assert (await store.hit("api:a", 60)).count == 3

    _run(scenario)


def test_prefixes_isolate_stores_on_one_client() -> None:
    async def scenario() -> None:
        client = FakeAsyncRedis()
        first = RedisRateLimitStore(client, "one")
        second = RedisRateLimitStore(client, "two")
        await first.hit("api:x", 60)
        await first.hit("api:x", 60)
        assert (await second.hit("api:x", 60)).count == 1

    _run(scenario)


def test_other_keys_on_the_same_redis_are_untouched() -> None:
    # The tunnel store shares the client (prefix "streams", ADR 0026).
    async def scenario() -> None:
        client = FakeAsyncRedis()
        await client.set("streams:x", b"record", ex=90)
        store = RedisRateLimitStore(client, PREFIX)
        await store.hit("x", 60)
        assert await client.get("streams:x") == b"record"
        assert await client.ttl("streams:x") == 90

    _run(scenario)


# --- invalid windows ------------------------------------------------------------------


@pytest.mark.parametrize(
    "window_seconds",
    [pytest.param(0, id="zero"), pytest.param(-1, id="negative")],
)
def test_window_below_one_raises_and_writes_nothing(window_seconds: int) -> None:
    # Same message as MemoryRateLimitStore. PX 0 would also be a Redis error.
    async def scenario() -> None:
        client = FakeAsyncRedis()
        store = RedisRateLimitStore(client, PREFIX)
        with pytest.raises(ValueError, match="window_seconds must be at least 1"):
            await store.hit("api:x", window_seconds)
        assert await client.keys("*") == []

    _run(scenario)


# --- several workers on one Redis -----------------------------------------------------


def test_two_workers_share_one_counter() -> None:
    # Two clients (two worker processes) on the same server count one client once.
    async def scenario() -> None:
        server = FakeServer()
        worker_a = RedisRateLimitStore(FakeAsyncRedis(server=server), PREFIX)
        worker_b = RedisRateLimitStore(FakeAsyncRedis(server=server), PREFIX)
        assert (await worker_a.hit("api:x", 60)).count == 1
        assert (await worker_b.hit("api:x", 60)).count == 2
        assert (await worker_a.hit("api:x", 60)).count == 3

    _run(scenario)


def test_concurrent_hits_each_get_their_own_count() -> None:
    # 50 hits at once: every count from 1 to 50 appears exactly once, and the
    # window was created only once.
    async def scenario() -> None:
        server = FakeServer()
        stores = [
            RedisRateLimitStore(FakeAsyncRedis(server=server), PREFIX) for _ in range(5)
        ]
        hits = await asyncio.gather(
            *(stores[i % 5].hit("api:x", 60) for i in range(50))
        )
        assert sorted(hit.count for hit in hits) == list(range(1, 51))

    _run(scenario)


def test_commands_run_in_one_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    # transaction=True wraps SET, INCR and PTTL in MULTI/EXEC, so no other worker's
    # command can land between them.
    async def scenario() -> None:
        client = FakeAsyncRedis()
        original = client.pipeline
        transactions: list[bool] = []

        def spy(transaction: bool = True, shard_hint: str | None = None) -> Pipeline:
            transactions.append(transaction)
            return original(transaction=transaction, shard_hint=shard_hint)

        monkeypatch.setattr(client, "pipeline", spy)
        store = RedisRateLimitStore(client, PREFIX)
        await store.hit("api:x", 60)
        assert transactions == [True]

    _run(scenario)
