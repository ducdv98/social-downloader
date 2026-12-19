import asyncio
import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from importlib import metadata
from typing import Annotated

import httpx
import pytest
import respx
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from social_downloader.api.app import app, get_http_client, lifespan
from social_downloader.infra.http import (
    APP_USER_AGENT,
    GENERIC_USER_AGENT,
    HTTP_TIMEOUT,
    PROBE_TIMEOUT,
    SERVICE_HEADERS,
    VK_CLIENT_AGENT,
    create_http_client,
    probe_length,
    upstream_headers,
)

# --- create_http_client ----------------------------------------------------------

PROXY_VARIABLES = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
)


@pytest.fixture(scope="module")
def inherited_proxy_environment() -> Iterator[None]:
    with pytest.MonkeyPatch.context() as patch:
        for name in PROXY_VARIABLES:
            patch.setenv(name, "inherited")
        yield


@pytest.mark.usefixtures("inherited_proxy_environment")
def test_offline_tests_clear_inherited_proxy_variables() -> None:
    assert set(PROXY_VARIABLES).isdisjoint(os.environ)


# (field, seconds). cobalt sets no timeout, so undici waits up to 300 s.
# We fail fast instead: 5 s to connect, 10 s for every other phase.
TIMEOUT_CASES = [
    pytest.param("connect", 5.0, id="connect"),
    pytest.param("read", 10.0, id="read"),
    pytest.param("write", 10.0, id="write"),
    pytest.param("pool", 10.0, id="pool"),
]


@pytest.mark.parametrize(("phase", "seconds"), TIMEOUT_CASES)
def test_http_timeout_values(phase: str, seconds: float) -> None:
    assert getattr(HTTP_TIMEOUT, phase) == seconds


def test_client_uses_http_timeout() -> None:
    client = create_http_client()
    assert isinstance(client, httpx.AsyncClient)
    assert client.timeout == HTTP_TIMEOUT


def test_each_call_creates_a_new_client() -> None:
    # A factory, not a module global: every app startup gets a fresh pool.
    assert create_http_client() is not create_http_client()


def test_async_with_closes_the_client() -> None:
    async def scenario() -> httpx.AsyncClient:
        async with create_http_client() as client:
            assert not client.is_closed
        return client

    assert asyncio.run(scenario()).is_closed


# --- create_http_client never stores cookies --------------------------------------
#
# One client serves every user. httpx's default jar remembers Set-Cookie and
# sends it on later requests to the same host, so user A's TikTok cookies would
# reach user B's request. cobalt avoids this with new Cookie({}) per request.
# Our client refuses to store any cookie; extractors pass them explicitly.

_COOKIE_URL = "https://www.tiktok.com/@i/video/1"


@dataclass(frozen=True)
class _CookieRun:
    response_cookies: dict[str, str]  # what the first response parsed
    stored: dict[str, str]  # what the client kept afterwards
    second: httpx.Request  # the next request to the same host


def _two_requests(second_headers: dict[str, str] | None = None) -> _CookieRun:
    with respx.mock(assert_all_called=True) as router:
        route = router.get(_COOKIE_URL).respond(
            200, headers=[("set-cookie", "tt_chain_token=abc; Path=/")]
        )

        async def scenario() -> tuple[dict[str, str], dict[str, str]]:
            async with create_http_client() as client:
                first = await client.get(_COOKIE_URL)
                await client.get(_COOKIE_URL, headers=second_headers)
                return dict(first.cookies), dict(client.cookies)

        response_cookies, stored = asyncio.run(scenario())

    return _CookieRun(response_cookies, stored, route.calls[1].request)


def test_response_cookies_are_still_parsed() -> None:
    # The extractor reads response.cookies, so refusing to store must not stop
    # httpx from parsing them.
    assert _two_requests().response_cookies == {"tt_chain_token": "abc"}


def test_client_does_not_keep_cookies() -> None:
    assert _two_requests().stored == {}


def test_client_does_not_send_earlier_cookies() -> None:
    assert "cookie" not in _two_requests().second.headers


def test_explicit_cookie_header_is_still_sent() -> None:
    run = _two_requests(second_headers={"cookie": "a=b"})
    assert run.second.headers["cookie"] == "a=b"


def test_each_client_gets_its_own_jar() -> None:
    # Built inside the factory, not a module constant shared by every client.
    assert create_http_client().cookies.jar is not create_http_client().cookies.jar


# --- lifespan on the real app -----------------------------------------------------


def test_app_lifespan_opens_and_closes_client() -> None:
    # Only `with TestClient(...)` runs the lifespan. A bare TestClient(app) skips it.
    with TestClient(app):
        client = app.state.http_client
        assert isinstance(client, httpx.AsyncClient)
        assert not client.is_closed
    assert client.is_closed


# --- lifespan + get_http_client on a probe app -----------------------------------
#
# A separate app with the same lifespan and one route that asks for the client.
# This keeps test routes out of the real app.

probe_app = FastAPI(lifespan=lifespan)


@probe_app.get("/probe")
def _probe(
    client: Annotated[httpx.AsyncClient, Depends(get_http_client)],
) -> dict[str, int]:
    return {"id": id(client)}


def test_dependency_returns_client_from_lifespan() -> None:
    with TestClient(probe_app) as c:
        assert c.get("/probe").json()["id"] == id(probe_app.state.http_client)


def test_requests_share_one_client() -> None:
    with TestClient(probe_app) as c:
        first = c.get("/probe").json()["id"]
        second = c.get("/probe").json()["id"]
    assert first == second


def _bare_probe_app(state_value: object | None) -> FastAPI:
    """A probe app with NO lifespan. Optionally puts a value in the state slot."""
    bare = FastAPI()
    if state_value is not None:
        bare.state.http_client = state_value
    bare.get("/probe")(_probe)
    return bare


# (value in app.state.http_client, or None for "never set")
MISCONFIGURED_CASES = [
    pytest.param(None, id="lifespan never ran"),
    pytest.param("not a client", id="wrong type in state"),
]


@pytest.mark.parametrize("state_value", MISCONFIGURED_CASES)
def test_dependency_without_lifespan_fails_loudly(state_value: object | None) -> None:
    # A missing or wrong client is a setup bug. The dependency must raise,
    # not quietly build a new client that nobody will ever close.
    with pytest.raises(RuntimeError):
        TestClient(_bare_probe_app(state_value)).get("/probe")


def test_each_startup_creates_a_new_client() -> None:
    # A closed client can't be reopened, so a restart must build a new one.
    with TestClient(probe_app):
        first = probe_app.state.http_client
    with TestClient(probe_app):
        second = probe_app.state.http_client
    assert first is not second
    assert first.is_closed
    assert second.is_closed


# --- user agents -------------------------------------------------------------------
#
# GENERIC_USER_AGENT is cobalt's browser user agent (config.js:9). The tunnel
# sends it to every CDN (itunnel.js), and the Twitter extractor sends it too.
# APP_USER_AGENT is our version of cobalt's cobaltUserAgent (config.js:10). The
# TikTok extractor sends it, because TikTok's WAF challenges a browser user agent
# coming from a low-reputation IP (ADR 0015, cobalt PR #1514).


def test_generic_user_agent_matches_cobalt() -> None:
    assert GENERIC_USER_AGENT == (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"
    )


def test_app_user_agent_value() -> None:
    # the version comes from the installed package, so it can't drift from
    # pyproject.toml (the same source as GET / in api/app.py)
    version = metadata.version("social-downloader")
    assert APP_USER_AGENT == (
        f"social-downloader/{version} (+https://github.com/ducdv98/social-downloader)"
    )


def test_app_user_agent_is_not_browser_like() -> None:
    # The whole point of the fix: PR #1514 reports that any user agent without
    # "Mozilla/5.0" gets through. Guards against someone "tidying" it back.
    assert "Mozilla/5.0" not in APP_USER_AGENT
    assert APP_USER_AGENT.startswith("social-downloader/")


# --- upstream_headers --------------------------------------------------------------
#
# The headers GET /tunnel sends to the CDN. cobalt merges the extractor's headers
# with getHeaders(service) on its internal hop, and the service ones win
# (itunnel.js:33-36, shared.js:6-26).


def test_service_headers_table() -> None:
    assert SERVICE_HEADERS == {
        "bilibili": {"referer": "https://www.bilibili.com/"},
        "tiktok": {"referer": "https://www.tiktok.com/"},
        "vk": {"user-agent": VK_CLIENT_AGENT},
        "youtube": {
            "accept": "*/*",
            "origin": "https://www.youtube.com",
            "referer": "https://www.youtube.com",
            "dnt": "?1",
        },
    }


def test_vk_gets_its_app_user_agent_over_the_generic_one() -> None:
    assert upstream_headers({}, "vk", None)["user-agent"] == VK_CLIENT_AGENT


def test_upstream_headers_for_tiktok() -> None:
    assert upstream_headers({"cookie": "tt=1"}, "tiktok", None) == {
        "cookie": "tt=1",
        "user-agent": GENERIC_USER_AGENT,
        "referer": "https://www.tiktok.com/",
        "accept-encoding": "identity",
    }


def test_upstream_headers_for_a_service_without_extras() -> None:
    assert upstream_headers({}, "twitter", None) == {
        "user-agent": GENERIC_USER_AGENT,
        "accept-encoding": "identity",
    }


def test_upstream_headers_adds_the_range() -> None:
    headers = upstream_headers({}, "twitter", "bytes=0-99")
    assert headers["range"] == "bytes=0-99"


def test_upstream_headers_without_range_has_no_range_key() -> None:
    # cobalt sends `Range: undefined`, which undici drops; a key with an empty
    # value would be a different request.
    assert "range" not in upstream_headers({}, "tiktok", None)


def test_empty_range_is_still_passed_on() -> None:
    # Only None means "the client sent none".
    assert upstream_headers({}, "tiktok", "")["range"] == ""


# (extractor headers, expected value for the overridden key)
OVERRIDE_CASES = [
    pytest.param(
        {"user-agent": "extractor-agent"},
        ("user-agent", GENERIC_USER_AGENT),
        id="generic user-agent beats the extractor's",
    ),
    pytest.param(
        {"referer": "https://evil.example/"},
        ("referer", "https://www.tiktok.com/"),
        id="service referer beats the extractor's",
    ),
    pytest.param(
        {"accept-encoding": "gzip"},
        ("accept-encoding", "identity"),
        id="identity always wins",
    ),
]


@pytest.mark.parametrize(("extractor_headers", "expected"), OVERRIDE_CASES)
def test_later_steps_override_the_extractor(
    extractor_headers: dict[str, str], expected: tuple[str, str]
) -> None:
    name, value = expected
    assert upstream_headers(extractor_headers, "tiktok", None)[name] == value


def test_client_range_beats_an_extractor_range() -> None:
    headers = upstream_headers({"range": "bytes=0-"}, "tiktok", "bytes=5-")
    assert headers["range"] == "bytes=5-"


def test_upstream_headers_returns_a_new_dict() -> None:
    extractor_headers = {"cookie": "tt=1"}
    headers = upstream_headers(extractor_headers, "tiktok", "bytes=0-")
    assert headers is not extractor_headers
    assert extractor_headers == {"cookie": "tt=1"}  # the record's value is untouched
    assert SERVICE_HEADERS["tiktok"] == {"referer": "https://www.tiktok.com/"}


# --- probe_length -------------------------------------------------------------------
#
# cobalt: stream/internal.js lines 158-192 (`probeInternalTunnel`). One HEAD request,
# 3 seconds, redirects followed, status must be exactly 200, content-length must be a
# number. Any failure gives None (cobalt: an empty `catch {}` returns undefined).
# probe_length reports the raw number, so "0" gives 0: estimate_length rejects it.

PROBE_URL = "https://cdn.example/v.mp4"
PROBE_REDIRECT_URL = "https://cdn2.example/v.mp4"


def _run_probe(
    mock: httpx.Response | Exception, headers: Mapping[str, str] | None = None
) -> tuple[int | None, respx.Route]:
    async def scenario() -> int | None:
        async with httpx.AsyncClient() as client:
            return await probe_length(client, PROBE_URL, headers or {})

    with respx.mock(assert_all_called=True) as router:
        route = router.head(PROBE_URL)
        if isinstance(mock, Exception):
            route.mock(side_effect=mock)
        else:
            route.mock(return_value=mock)
        result = asyncio.run(scenario())
    return result, route


# (response, expected)
PROBE_CASES = [
    pytest.param(
        httpx.Response(200, headers={"content-length": "1234"}), 1234, id="200"
    ),
    pytest.param(
        httpx.Response(200, headers={"content-length": "0"}), 0, id="200 with zero"
    ),
    pytest.param(httpx.Response(200), None, id="200 without content-length"),
    pytest.param(
        httpx.Response(200, headers={"content-length": "abc"}),
        None,
        id="content-length is not a number",
    ),
    pytest.param(
        httpx.Response(200, headers={"content-length": "12.5"}),
        None,
        id="content-length is not an int",
    ),
    pytest.param(
        httpx.Response(200, headers={"content-length": ""}),
        None,
        id="content-length is empty",
    ),
    pytest.param(
        httpx.Response(206, headers={"content-length": "1234"}),
        None,
        id="206: only 200 counts, as in cobalt",
    ),
    pytest.param(httpx.Response(403), None, id="403"),
    pytest.param(httpx.Response(404), None, id="404"),
    pytest.param(httpx.Response(405), None, id="405: the CDN refuses HEAD"),
    pytest.param(httpx.Response(500), None, id="500"),
]


@pytest.mark.parametrize(("response", "expected"), PROBE_CASES)
def test_probe_length(response: httpx.Response, expected: int | None) -> None:
    result, _ = _run_probe(response)
    assert result == expected


# (exception the transport raises)
PROBE_ERROR_CASES = [
    pytest.param(httpx.ConnectTimeout("too slow"), id="connect timeout"),
    pytest.param(httpx.ReadTimeout("too slow"), id="read timeout"),
    pytest.param(httpx.ConnectError("refused"), id="connection refused"),
    pytest.param(httpx.RemoteProtocolError("garbage"), id="broken response"),
]


@pytest.mark.parametrize("error", PROBE_ERROR_CASES)
def test_probe_length_network_error_gives_none(error: Exception) -> None:
    result, _ = _run_probe(error)
    assert result is None


def test_probe_sends_head_with_the_given_headers() -> None:
    headers = {"cookie": "tt=1", "accept-encoding": "identity"}
    _, route = _run_probe(httpx.Response(200, headers={"content-length": "1"}), headers)
    request = route.calls.last.request
    assert request.method == "HEAD"
    assert request.headers["cookie"] == "tt=1"
    assert request.headers["accept-encoding"] == "identity"


def test_probe_timeout_is_three_seconds() -> None:
    assert PROBE_TIMEOUT == httpx.Timeout(3.0)


def test_probe_passes_its_own_timeout() -> None:
    # The shared client waits 10 s; a probe must give up after 3 s (cobalt:
    # AbortSignal.timeout(3000)), because the response headers wait for it.
    _, route = _run_probe(httpx.Response(200, headers={"content-length": "1"}))
    timeout = route.calls.last.request.extensions["timeout"]
    assert timeout == {"connect": 3.0, "read": 3.0, "write": 3.0, "pool": 3.0}


def test_probe_follows_redirects() -> None:
    # cobalt: maxRedirections: 16. CDNs often redirect to a regional edge.
    async def scenario() -> int | None:
        async with httpx.AsyncClient() as client:
            return await probe_length(client, PROBE_URL, {})

    with respx.mock(assert_all_called=True) as router:
        router.head(PROBE_URL).respond(302, headers={"location": PROBE_REDIRECT_URL})
        router.head(PROBE_REDIRECT_URL).respond(200, headers={"content-length": "42"})
        assert asyncio.run(scenario()) == 42
