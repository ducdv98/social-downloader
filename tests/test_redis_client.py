"""The Redis connection and the tunnel store choice (Phase 8, item 2a).

cobalt picks its store once, at import time (store/store.js lines 3-8):

    if (env.redisURL) import('./redis-store.js') else import('./memory-store.js')

and every cobalt RedisStore opens its own client (redis-store.js lines 6-8). We open
ONE client in the lifespan with connect_redis, ping it so that a wrong API_REDIS_URL
stops the startup, hand it to RedisStore(client, "streams"), and close it at shutdown.

No test here needs a Redis server, except the last one, which needs nothing to be
listening on port 1. Redis.from_url is replaced by FakeRedisFactory, which records how
it was called and returns a SpyRedis: a FakeAsyncRedis (a subclass of
redis.asyncio.Redis with an in-process server) that also remembers aclose().
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import pytest
from fakeredis import FakeAsyncRedis, FakeServer
from fastapi.testclient import TestClient
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from social_downloader.api.app import RATE_LIMIT_STORE_PREFIX, TUNNEL_STORE_PREFIX, app
from social_downloader.infra.memory_ratelimit import MemoryRateLimitStore
from social_downloader.infra.memory_store import MemoryStore
from social_downloader.infra.redis_client import REDIS_TIMEOUT_SECONDS, connect_redis
from social_downloader.infra.redis_ratelimit import RedisRateLimitStore
from social_downloader.infra.redis_store import RedisStore

URL = "redis://cache.internal:6379/0"

# --- helpers --------------------------------------------------------------------------


class SpyRedis(FakeAsyncRedis):
    """A fake client that records whether aclose() ran."""

    spy_closed: bool = False

    async def aclose(self, close_connection_pool: bool | None = None) -> None:
        self.spy_closed = True
        await super().aclose(close_connection_pool)


@dataclass
class FakeRedisFactory:
    """Stands in for Redis.from_url. Each call builds a new SpyRedis.

    `down=True` gives the client a server that refuses every command, the way a
    stopped Redis or a wrong host would: ping() raises redis's ConnectionError.
    """

    down: bool = False
    # Set it to give every client the same server: one Redis that outlives a
    # restart of the API (item 3b). None gives each client a new, empty server.
    server: FakeServer | None = None
    calls: list[tuple[str, dict[str, object]]] = field(default_factory=list)
    clients: list[SpyRedis] = field(default_factory=list)

    def __call__(self, url: str, **kwargs: object) -> SpyRedis:
        self.calls.append((url, kwargs))
        server = self.server if self.server is not None else FakeServer()
        server.connected = not self.down
        client = SpyRedis(server=server)
        self.clients.append(client)
        return client


@pytest.fixture
def factory(monkeypatch: pytest.MonkeyPatch) -> FakeRedisFactory:
    # A callable object set on the class is not bound like a method, so
    # Redis.from_url(url, ...) calls factory(url, ...). monkeypatch restores it.
    fake = FakeRedisFactory()
    monkeypatch.setattr(Redis, "from_url", fake)
    return fake


def _run(scenario: Callable[[], Awaitable[None]]) -> None:
    # One asyncio.run per test: a redis client belongs to the loop that opened it.
    async def main() -> None:
        await scenario()

    asyncio.run(main())


# --- connect_redis: how the client is built -------------------------------------------


def test_timeout_is_five_seconds() -> None:
    # Without a timeout an unreachable host waits for the OS TCP timeout (minutes).
    assert REDIS_TIMEOUT_SECONDS == 5.0


def test_builds_the_client_from_the_url_with_bytes_and_timeouts(
    factory: FakeRedisFactory,
) -> None:
    # decode_responses=False: RedisStore.get raises TypeError on a str, because
    # tunnel records are encrypted bytes.
    async def scenario() -> None:
        async with connect_redis(URL):
            pass

    _run(scenario)
    assert factory.calls == [
        (
            URL,
            {
                "decode_responses": False,
                "socket_connect_timeout": REDIS_TIMEOUT_SECONDS,
                "socket_timeout": REDIS_TIMEOUT_SECONDS,
            },
        )
    ]


def test_yields_the_client_it_built(factory: FakeRedisFactory) -> None:
    async def scenario() -> None:
        async with connect_redis(URL) as client:
            assert client is factory.clients[0]

    _run(scenario)


def test_the_yielded_client_works(factory: FakeRedisFactory) -> None:
    async def scenario() -> None:
        async with connect_redis(URL) as client:
            await client.set("k", b"\x00v\xff")
            assert await client.get("k") == b"\x00v\xff"

    _run(scenario)


# --- connect_redis: the ping ----------------------------------------------------------


def test_a_redis_that_is_down_raises_before_the_body(
    factory: FakeRedisFactory,
) -> None:
    # The ping runs before the yield, so the caller never gets a dead client.
    factory.down = True
    body_ran = False

    async def scenario() -> None:
        nonlocal body_ran
        async with connect_redis(URL):
            body_ran = True

    with pytest.raises(RedisConnectionError):
        _run(scenario)
    assert body_ran is False


# --- connect_redis: closing -----------------------------------------------------------


def test_the_client_is_open_while_the_body_runs(factory: FakeRedisFactory) -> None:
    async def scenario() -> None:
        async with connect_redis(URL):
            assert factory.clients[0].spy_closed is False

    _run(scenario)


def test_closes_the_client_on_a_normal_exit(factory: FakeRedisFactory) -> None:
    async def scenario() -> None:
        async with connect_redis(URL):
            pass

    _run(scenario)
    assert factory.clients[0].spy_closed is True


def test_closes_the_client_when_the_body_raises(factory: FakeRedisFactory) -> None:
    async def scenario() -> None:
        async with connect_redis(URL):
            raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        _run(scenario)
    assert factory.clients[0].spy_closed is True


def test_closes_the_client_when_the_ping_fails(factory: FakeRedisFactory) -> None:
    # This is why the ping sits inside the try: a ping before it would leave the
    # connection pool open ("Unclosed connection" warning at exit).
    factory.down = True

    async def scenario() -> None:
        async with connect_redis(URL):
            pass

    with pytest.raises(RedisConnectionError):
        _run(scenario)
    assert factory.clients[0].spy_closed is True


# --- the lifespan: which tunnel store -------------------------------------------------


def test_prefix_is_streams() -> None:
    # cobalt's name (new Store('streams'), stream/manage.js line 17). Not "tunnel",
    # which the rate limiter already uses for its keys (ADR 0019).
    assert TUNNEL_STORE_PREFIX == "streams"


def test_without_api_redis_url_no_client_is_made(factory: FakeRedisFactory) -> None:
    with TestClient(app):
        assert isinstance(app.state.tunnel_store, MemoryStore)
    assert factory.calls == []


def test_with_api_redis_url_the_tunnel_store_is_redis(
    monkeypatch: pytest.MonkeyPatch, factory: FakeRedisFactory
) -> None:
    monkeypatch.setenv("API_REDIS_URL", URL)
    with TestClient(app):
        assert isinstance(app.state.tunnel_store, RedisStore)


def test_one_startup_makes_one_client(
    monkeypatch: pytest.MonkeyPatch, factory: FakeRedisFactory
) -> None:
    monkeypatch.setenv("API_REDIS_URL", URL)
    with TestClient(app):
        assert len(factory.calls) == 1


def test_the_lifespan_passes_the_parsed_url(
    monkeypatch: pytest.MonkeyPatch, factory: FakeRedisFactory
) -> None:
    # str(settings.api_redis_url), with the default port and database filled in.
    monkeypatch.setenv("API_REDIS_URL", "redis://cache.internal")
    with TestClient(app):
        pass
    assert factory.calls[0][0] == "redis://cache.internal:6379/0"


def test_records_land_under_the_streams_prefix(
    monkeypatch: pytest.MonkeyPatch, factory: FakeRedisFactory
) -> None:
    # Go through app.state.tunnel_store, then look at the raw key in the fake Redis.
    # portal.call runs a coroutine on the TestClient's own event loop, the loop
    # where the lifespan created the client.
    monkeypatch.setenv("API_REDIS_URL", URL)
    with TestClient(app) as c:
        assert c.portal is not None
        store = app.state.tunnel_store
        c.portal.call(store.set, "abc123", b"record", 60)
        raw = c.portal.call(factory.clients[0].get, "streams:abc123")
    assert raw == b"record"


# --- the lifespan: which rate-limit store (item 3a) -----------------------------------
#
# The same client feeds both stores. Keys: ratelimit:<rule>:<hash>, like cobalt's
# RLapi_ / RLtunnel_ / RLsession_ prefixes (core/api.js lines 86-106).

JSON_HEADERS = {"Accept": "application/json", "Content-Type": "application/json"}


def test_rate_limit_prefix_is_ratelimit() -> None:
    assert RATE_LIMIT_STORE_PREFIX == "ratelimit"


def test_without_api_redis_url_the_rate_limit_store_is_in_memory(
    factory: FakeRedisFactory,
) -> None:
    with TestClient(app):
        assert isinstance(app.state.rate_limit_store, MemoryRateLimitStore)


def test_with_api_redis_url_the_rate_limit_store_is_redis(
    monkeypatch: pytest.MonkeyPatch, factory: FakeRedisFactory
) -> None:
    monkeypatch.setenv("API_REDIS_URL", URL)
    with TestClient(app):
        assert isinstance(app.state.rate_limit_store, RedisRateLimitStore)


def test_both_stores_share_one_client(
    monkeypatch: pytest.MonkeyPatch, factory: FakeRedisFactory
) -> None:
    monkeypatch.setenv("API_REDIS_URL", URL)
    with TestClient(app) as c:
        assert c.portal is not None
        c.portal.call(app.state.tunnel_store.set, "abc", b"record", 60)
        c.portal.call(app.state.rate_limit_store.hit, "api:x", 60)
        keys = c.portal.call(factory.clients[0].keys, "*")
    assert len(factory.calls) == 1
    assert sorted(keys) == [b"ratelimit:api:x", b"streams:abc"]


def test_a_request_is_counted_in_redis(
    monkeypatch: pytest.MonkeyPatch, factory: FakeRedisFactory
) -> None:
    # Through the real middleware: two POST / requests from one client give one
    # ratelimit:api:<hash> key with the value 2, and the headers count down.
    monkeypatch.setenv("API_REDIS_URL", URL)
    with TestClient(app, client=("203.0.113.7", 50000)) as c:
        assert c.portal is not None
        first = c.post("/", json={"url": "https://example.com"}, headers=JSON_HEADERS)
        second = c.post("/", json={"url": "https://example.com"}, headers=JSON_HEADERS)
        keys = c.portal.call(factory.clients[0].keys, "ratelimit:*")
        value = c.portal.call(factory.clients[0].get, keys[0]) if keys else None
    assert first.headers["Ratelimit-Remaining"] == "19"
    assert second.headers["Ratelimit-Remaining"] == "18"
    assert len(keys) == 1
    # redis-py types keys() as a list of str, but a client with
    # decode_responses=False returns bytes; isinstance makes that visible to mypy.
    key = keys[0]
    assert isinstance(key, bytes)
    assert key.startswith(b"ratelimit:api:")
    assert value == b"2"


def test_without_api_redis_url_nothing_reaches_redis(
    factory: FakeRedisFactory,
) -> None:
    with TestClient(app, client=("203.0.113.7", 50000)) as c:
        c.post("/", json={"url": "https://example.com"}, headers=JSON_HEADERS)
    assert factory.clients == []


# --- the lifespan: the shared rate salt (item 3b) -------------------------------------
#
# Two TestClient startups on one fake Redis stand for the API before and after a
# restart (or for two workers). The counter only continues when both use the same
# salt, because the key is ratelimit:api:<hmac(ip, salt)>.

RATE_SALT = "rate-salt-long-enough-0123456789abcd"  # 36 bytes
CLIENT = ("203.0.113.7", 50000)


def _post_once() -> str:
    """Start the app, send one POST /, stop the app; return Ratelimit-Remaining."""
    with TestClient(app, client=CLIENT) as c:
        response = c.post(
            "/", json={"url": "https://example.com"}, headers=JSON_HEADERS
        )
    # TestClient's response type reaches mypy as Any; str() makes it a str.
    return str(response.headers["Ratelimit-Remaining"])


def _rate_limit_keys(server: FakeServer) -> list[bytes]:
    keys: list[bytes] = []

    async def scenario() -> None:
        found = await FakeAsyncRedis(server=server).keys("ratelimit:*")
        keys.extend(key for key in found if isinstance(key, bytes))

    _run(scenario)
    return keys


def test_with_rate_salt_the_count_continues_after_a_restart(
    monkeypatch: pytest.MonkeyPatch, factory: FakeRedisFactory
) -> None:
    factory.server = FakeServer()
    monkeypatch.setenv("API_REDIS_URL", URL)
    monkeypatch.setenv("RATE_SALT", RATE_SALT)
    assert _post_once() == "19"
    assert _post_once() == "18"
    assert _post_once() == "17"
    assert len(_rate_limit_keys(factory.server)) == 1


def test_without_rate_salt_a_restart_counts_from_zero(
    monkeypatch: pytest.MonkeyPatch, factory: FakeRedisFactory
) -> None:
    # The gap 3b closes: a new random salt gives the same client a new key.
    factory.server = FakeServer()
    monkeypatch.setenv("API_REDIS_URL", URL)
    assert _post_once() == "19"
    assert _post_once() == "19"
    assert len(_rate_limit_keys(factory.server)) == 2


# --- the lifespan: startup and shutdown -----------------------------------------------


def test_shutdown_closes_the_redis_client(
    monkeypatch: pytest.MonkeyPatch, factory: FakeRedisFactory
) -> None:
    monkeypatch.setenv("API_REDIS_URL", URL)
    with TestClient(app):
        assert factory.clients[0].spy_closed is False
    assert factory.clients[0].spy_closed is True


def test_a_redis_that_is_down_stops_the_startup(
    monkeypatch: pytest.MonkeyPatch, factory: FakeRedisFactory
) -> None:
    # Fail fast, like a bad CORS_URL: no request is ever served with a dead store.
    monkeypatch.setenv("API_REDIS_URL", URL)
    factory.down = True
    with pytest.raises(RedisConnectionError):
        with TestClient(app):
            pytest.fail("the app must not start")
    assert factory.clients[0].spy_closed is True


def test_each_startup_makes_a_new_client(
    monkeypatch: pytest.MonkeyPatch, factory: FakeRedisFactory
) -> None:
    # The client belongs to the event loop of one startup, so it can't be reused.
    monkeypatch.setenv("API_REDIS_URL", URL)
    with TestClient(app):
        pass
    with TestClient(app):
        pass
    assert len(factory.clients) == 2
    assert factory.clients[0] is not factory.clients[1]


# --- the real redis-py client ---------------------------------------------------------


def test_real_client_on_a_closed_port_raises_connection_error() -> None:
    # No fake here: proves that the real Redis.from_url accepts our keyword
    # arguments and that the ping really goes over the network. Nothing listens
    # on port 1, so the connection is refused at once.
    async def scenario() -> None:
        async with connect_redis("redis://127.0.0.1:1/0"):
            pytest.fail("connected to port 1")

    with pytest.raises(RedisConnectionError):
        _run(scenario)
