"""CORS (open questions 44 and 50): api/cors.py and its place in the app.

cobalt mounts the express `cors` library (v2.8.6) twice in core/api.js:
`app.use('/', cors({methods: ['GET', 'POST'], exposedHeaders: [Ratelimit-*]}))`
(lines 114-123), registered before every POST / check and the rate limiter, and
`app.use('/tunnel', cors({methods: ['GET'], exposedHeaders:
['Estimated-Content-Length', 'Content-Disposition']}))` (lines 279-286). Its
three modes (core/env.js lines 70-71, api.js lines 37-40):

- default: `Access-Control-Allow-Origin: *`;
- CORS_WILDCARD=0 with CORS_URL: that one origin;
- CORS_WILDCARD=0 without CORS_URL: no CORS headers at all.

We use Starlette's CORSMiddleware, built from the settings on the first request
(SettingsCorsMiddleware), with one expose list for every path (ADR 0024).
"""

import asyncio
import json
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import HttpUrl
from starlette.middleware.cors import CORSMiddleware
from starlette.types import Receive, Scope, Send

from social_downloader.api.app import app
from social_downloader.api.cors import (
    CORS_EXPOSED_HEADERS,
    CORS_METHODS,
    WILDCARD,
    SettingsCorsMiddleware,
    allowed_origins,
)
from social_downloader.api.settings import Settings

ORIGIN = "https://web.example"
OTHER_ORIGIN = "https://evil.example"
KEY = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
JSON = {"accept": "application/json", "content-type": "application/json"}
# Not a supported service: POST / answers error.api.link.invalid (400) without
# any network call, after the rate limit has counted it.
BODY = {"url": "https://example.com/video"}
FIXED = {"CORS_WILDCARD": "0", "CORS_URL": f"{ORIGIN}/"}
OFF = {"CORS_WILDCARD": "0"}

type Start = Callable[..., TestClient]


@pytest.fixture
def start(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Start]:
    """Set variables (and a key file), then start the real app with its lifespan."""
    with ExitStack() as stack:

        def run(
            *, keys: dict[str, object] | None = None, **variables: str
        ) -> TestClient:
            if keys is not None:
                path = tmp_path / "keys.json"
                path.write_text(json.dumps(keys), encoding="utf-8")
                monkeypatch.setenv("API_KEY_URL", path.as_uri())
            for name, value in variables.items():
                monkeypatch.setenv(name, value)
            return stack.enter_context(TestClient(app))

        yield run


def preflight(
    client: TestClient,
    path: str = "/",
    *,
    origin: str = ORIGIN,
    method: str = "POST",
    headers: str = "content-type",
) -> Any:
    """What a browser sends before a POST with a JSON body."""
    return client.options(
        path,
        headers={
            "origin": origin,
            "access-control-request-method": method,
            "access-control-request-headers": headers,
        },
    )


def post(client: TestClient, *, origin: str | None = ORIGIN, **extra: str) -> Any:
    headers = {**JSON, **extra}
    if origin is not None:
        headers["origin"] = origin
    return client.post("/", json=BODY, headers=headers)


def cors_headers(response: Any) -> dict[str, str]:
    return {
        name: value
        for name, value in response.headers.items()
        if name.startswith("access-control-")
    }


def vary(response: Any) -> set[str]:
    return {
        part.strip().lower() for part in response.headers.get("vary", "").split(",")
    }


# --- constants --------------------------------------------------------------------


def test_wildcard() -> None:
    assert WILDCARD == "*"


def test_methods_are_cobalts() -> None:
    # cobalt: methods: ['GET', 'POST'] (core/api.js line 115).
    assert CORS_METHODS == ("GET", "POST")


def test_exposed_headers_join_cobalts_two_lists() -> None:
    # One list for every path. cobalt's second cors() on /tunnel overwrites the
    # first one's Access-Control-Expose-Headers (res.setHeader), so a page can't
    # read a tunnel's Ratelimit-* headers there; here it can.
    assert CORS_EXPOSED_HEADERS == (
        "Ratelimit-Limit",
        "Ratelimit-Policy",
        "Ratelimit-Remaining",
        "Ratelimit-Reset",
        "Estimated-Content-Length",
        "Content-Disposition",
    )


# --- allowed_origins: the three modes, without an app ------------------------------


def test_the_default_allows_every_origin() -> None:
    assert allowed_origins(Settings()) == ["*"]


def test_wildcard_off_without_a_url_means_no_cors() -> None:
    # cobalt: origin is undefined, so the cors library just calls next().
    assert allowed_origins(Settings(cors_wildcard=False)) is None


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param("https://web.example", id="bare"),
        pytest.param("https://web.example/", id="trailing slash"),
        pytest.param("https://Web.Example", id="upper case"),
        pytest.param("https://web.example:443", id="default port"),
    ],
)
def test_wildcard_off_with_a_url_allows_that_origin(raw: str) -> None:
    settings = Settings(cors_wildcard=False, cors_url=HttpUrl(raw))
    assert allowed_origins(settings) == [ORIGIN]


# --- where the layer sits ---------------------------------------------------------


def test_cors_is_just_inside_proxy_headers() -> None:
    # Starlette lists the outermost layer first. CORS must be outside the header,
    # key and session checks and the rate limit (tests/test_api_key_route.py
    # checks their order), so it answers preflights before any of them and adds
    # its headers to their 400s and 429s.
    # Starlette types .cls as a factory, so compare it as a plain object (as
    # tests/test_app.py does for ProxyHeadersMiddleware).
    layer: object = app.user_middleware[1].cls
    assert layer is SettingsCorsMiddleware


# --- the default: every origin ----------------------------------------------------


@pytest.mark.parametrize("path", ["/", "/session", "/tunnel"])
def test_a_preflight_is_answered(start: Start, path: str) -> None:
    response = preflight(start(), path)
    assert response.status_code == 200
    assert cors_headers(response) == {
        "access-control-allow-origin": "*",
        "access-control-allow-methods": "GET, POST",
        "access-control-allow-headers": "content-type",
        "access-control-max-age": "600",
    }


def test_a_preflight_copies_the_requested_headers(start: Start) -> None:
    # cobalt's cors library reflects Access-Control-Request-Headers when
    # allowedHeaders isn't set (configureAllowedHeaders); POST / needs
    # Content-Type, and Authorization for a key or a session token.
    response = preflight(start(), headers="authorization, content-type")
    allowed = {
        name.strip()
        for name in response.headers["access-control-allow-headers"].split(",")
    }
    assert allowed == {"authorization", "content-type"}


def test_a_preflight_for_another_method_is_refused(start: Start) -> None:
    # Starlette answers 400; cobalt answers 204 with Allow-Methods: GET,POST.
    # The browser blocks the PUT either way.
    response = preflight(start(), method="PUT")
    assert response.status_code == 400


def test_a_preflight_is_not_counted_by_the_rate_limit(start: Start) -> None:
    client = start(RATELIMIT_MAX="1")
    for _ in range(3):
        assert preflight(client).status_code == 200
    assert post(client).status_code == 400  # the first counted request
    assert post(client).status_code == 429


def test_a_preflight_needs_no_key(start: Start) -> None:
    # A browser never sends Authorization on a preflight.
    client = start(keys={KEY: {}}, API_AUTH_REQUIRED="1")
    assert preflight(client, headers="authorization, content-type").status_code == 200


def test_a_response_allows_every_origin_and_exposes_the_headers(start: Start) -> None:
    response = post(start())
    assert response.headers["access-control-allow-origin"] == "*"
    assert response.headers["access-control-expose-headers"] == ", ".join(
        CORS_EXPOSED_HEADERS
    )


def test_a_429_is_readable_by_the_page(start: Start) -> None:
    client = start(RATELIMIT_MAX="1")
    post(client)
    response = post(client)
    assert response.status_code == 429
    assert response.headers["access-control-allow-origin"] == "*"
    assert response.json()["error"]["code"] == "error.api.rate_exceeded"


def test_a_header_check_error_is_readable_by_the_page(start: Start) -> None:
    response = post(start(), accept="text/html")
    assert response.status_code == 400
    assert response.headers["access-control-allow-origin"] == "*"


def test_a_key_error_is_readable_by_the_page(start: Start) -> None:
    client = start(keys={KEY: {}}, API_AUTH_REQUIRED="1")
    response = post(client)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "error.api.auth.key.missing"
    assert response.headers["access-control-allow-origin"] == "*"


@pytest.mark.parametrize("path", ["/", "/health", "/tunnel"])
def test_get_routes_get_the_headers_too(start: Start, path: str) -> None:
    response = start().get(path, headers={"origin": ORIGIN})
    assert response.headers["access-control-allow-origin"] == "*"


def test_a_request_without_origin_gets_no_cors_headers(start: Start) -> None:
    # Only browsers read them, and a browser always sends Origin on a
    # cross-origin request. cobalt adds them anyway; a tiny deviation.
    assert cors_headers(post(start(), origin=None)) == {}


# --- CORS_WILDCARD=0 with CORS_URL: one origin -------------------------------------


def test_fixed_preflight_from_the_origin(start: Start) -> None:
    response = preflight(start(**FIXED))
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert "origin" in vary(response)


def test_fixed_preflight_from_another_origin_is_refused(start: Start) -> None:
    # Starlette answers 400; cobalt answers 200 with its fixed CORS_URL. The
    # browser blocks the other origin either way.
    response = preflight(start(**FIXED), origin=OTHER_ORIGIN)
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_fixed_response_to_the_origin(start: Start) -> None:
    response = post(start(**FIXED))
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert response.headers["access-control-expose-headers"] == ", ".join(
        CORS_EXPOSED_HEADERS
    )
    assert "origin" in vary(response)


def test_fixed_response_to_another_origin_has_no_allow_origin(start: Start) -> None:
    response = post(start(**FIXED), origin=OTHER_ORIGIN)
    assert "access-control-allow-origin" not in response.headers


def test_fixed_429_is_readable_by_the_page(start: Start) -> None:
    client = start(RATELIMIT_MAX="1", **FIXED)
    post(client)
    response = post(client)
    assert response.status_code == 429
    assert response.headers["access-control-allow-origin"] == ORIGIN


# --- CORS_WILDCARD=0 without CORS_URL: no CORS ------------------------------------


def test_off_preflight_reaches_the_app(start: Start) -> None:
    # Nothing answers OPTIONS, so FastAPI's router does: 405.
    response = preflight(start(**OFF))
    assert response.status_code == 405
    assert cors_headers(response) == {}


def test_off_response_has_no_cors_headers(start: Start) -> None:
    response = post(start(**OFF))
    assert response.status_code == 400
    assert cors_headers(response) == {}


# --- SettingsCorsMiddleware on its own --------------------------------------------


class Inner:
    """The next ASGI layer: records the scopes it was called with."""

    def __init__(self) -> None:
        self.scopes: list[Scope] = []

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.scopes.append(scope)


async def _receive() -> Any:
    return {"type": "lifespan.startup"}


async def _send(message: Any) -> None:
    return None


def test_a_non_http_scope_goes_straight_through() -> None:
    # The lifespan's own messages arrive before any settings exist.
    inner = Inner()
    scope: Scope = {"type": "lifespan"}
    asyncio.run(SettingsCorsMiddleware(inner)(scope, _receive, _send))
    assert inner.scopes == [scope]


def test_an_http_request_without_settings_fails_loudly() -> None:
    inner = Inner()
    scope: Scope = {"type": "http", "app": SimpleNamespace(state=SimpleNamespace())}
    with pytest.raises(RuntimeError, match="did the lifespan run"):
        asyncio.run(SettingsCorsMiddleware(inner)(scope, _receive, _send))
    assert inner.scopes == []


def test_the_layer_is_built_once_per_settings_object() -> None:
    middleware = SettingsCorsMiddleware(Inner())
    settings = Settings()
    first = middleware._cors_for(settings)
    assert isinstance(first, CORSMiddleware)
    assert middleware._cors_for(settings) is first


def test_new_settings_build_a_new_layer() -> None:
    # A new startup of the lifespan makes a new Settings object.
    middleware = SettingsCorsMiddleware(Inner())
    first = middleware._cors_for(Settings())
    second = middleware._cors_for(Settings())
    assert second is not first


def test_no_cors_means_the_next_layer_itself() -> None:
    inner = Inner()
    middleware = SettingsCorsMiddleware(inner)
    assert middleware._cors_for(Settings(cors_wildcard=False)) is inner


def test_a_restart_with_other_variables_changes_the_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The same `app` object, started twice: the layer follows each startup.
    with TestClient(app) as client:
        assert post(client).headers["access-control-allow-origin"] == "*"
    for name, value in FIXED.items():
        monkeypatch.setenv(name, value)
    with TestClient(app) as client:
        assert post(client).headers["access-control-allow-origin"] == ORIGIN
