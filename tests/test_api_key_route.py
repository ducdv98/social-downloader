"""The API key check on POST / (Phase 7, item 3d-1), per-key rate limits (3d-2) and
per-key services (3d-3).

cobalt: core/api.js lines 135-160.

    app.post('/', (req, res, next) => {
        if (!env.apiKeyURL) return next();
        const { success, error } = APIKeys.validateAuthorization(req);
        if (!success) {
            if ((env.sessionEnabled || !env.authRequired)
                && ['missing', 'not_api_key'].includes(error)) {
                return next();
            }
            return fail(res, `error.api.auth.key.${error}`);
        }
        req.authType = "key";
        return next();
    });

The middleware order is: proxy headers -> header and body check -> key check ->
session check -> rate limit -> route, the same order as cobalt's (header check, key
check, session check, apiLimiter, express.json). With sessions off, only
`!env.authRequired` forgives a missing key (ADR 0020); with sessions on, see
tests/test_session_auth.py.

authorize() itself is tested row by row in tests/test_apikey.py. Here we only
check that the middleware calls it with the right inputs and acts on the answer.
"""

import json
from collections.abc import Iterator, Mapping
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Protocol

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from social_downloader.api.app import (
    Resolver,
    app,
    get_api_keys,
    get_resolver,
    request_api_key,
)
from social_downloader.api.errors import error_response
from social_downloader.api.schemas import ApiRequest, RedirectResponse, ResponseModel
from social_downloader.domain.apikey import NO_KEY_ERRORS, ApiKey, AuthErrorCode
from social_downloader.domain.ratelimit import Hit, rate_key
from social_downloader.domain.url import Extracted

KEY = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
OTHER_KEY = "11111111-2222-3333-4444-555555555555"
VALID_HEADER = f"Api-Key {KEY}"

URL = "https://twitter.com/u/status/1"
JSON = {"accept": "application/json", "content-type": "application/json"}
STUB_OK = {
    "status": "redirect",
    "url": "https://stub.example/twitter",
    "filename": "twitter",
}

# A key file with one key and no restrictions.
PLAIN_FILE: dict[str, object] = {KEY: {}}


def _error(code: str) -> dict[str, Any]:
    return {"status": "error", "error": {"code": f"error.api.{code}"}}


def _limit_headers(response: Any) -> dict[str, str]:
    return {
        name: value
        for name, value in response.headers.items()
        if name.startswith("ratelimit-")
    }


# --- fixtures ------------------------------------------------------------------------


async def _stub_resolver(
    request: ApiRequest, extracted: Extracted
) -> tuple[int, ResponseModel]:
    return 200, RedirectResponse(
        url=f"https://stub.example/{extracted.service}",
        filename=extracted.service,
    )


@pytest.fixture(autouse=True)
def seen() -> Iterator[list[ApiKey | None]]:
    """Use a stub resolver, and record request_api_key() for each request.

    The override takes the Request itself, so FastAPI hands it the same request
    object the middleware wrote to. One entry per request that reached the route.
    """
    calls: list[ApiKey | None] = []

    def override(http_request: Request) -> Resolver:
        calls.append(request_api_key(http_request))
        return _stub_resolver

    app.dependency_overrides[get_resolver] = override
    yield calls
    app.dependency_overrides.clear()


class Start(Protocol):
    def __call__(
        self,
        keys: Mapping[str, object] | None = ...,
        *,
        required: bool = ...,
        peer: str = ...,
        **variables: str,
    ) -> TestClient: ...


@pytest.fixture
def start(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Start]:
    """Give the test a function that writes a key file, sets variables and starts.

    `keys=None` leaves API_KEY_URL unset (keys switched off). The lifespan reads
    the file once at startup; tests/conftest.py clears every variable first.
    """
    with ExitStack() as stack:

        def run(
            keys: Mapping[str, object] | None = None,
            *,
            required: bool = False,
            peer: str = "testclient",
            **variables: str,
        ) -> TestClient:
            if keys is not None:
                path = tmp_path / "keys.json"
                path.write_text(json.dumps(keys), encoding="utf-8")
                monkeypatch.setenv("API_KEY_URL", path.as_uri())
            if required:
                monkeypatch.setenv("API_AUTH_REQUIRED", "1")
            for name, value in variables.items():
                monkeypatch.setenv(name, value)
            return stack.enter_context(TestClient(app, client=(peer, 50000)))

        yield run


def _post(
    c: TestClient,
    authorization: str | None = None,
    headers: Mapping[str, str] | None = None,
) -> Any:
    extra = {} if authorization is None else {"authorization": authorization}
    return c.post("/", json={"url": URL}, headers={**JSON, **extra, **(headers or {})})


# --- the pieces: NO_KEY_ERRORS, error_response, the two helpers ----------------------


def test_no_key_errors_are_missing_and_not_api_key() -> None:
    # cobalt: ['missing', 'not_api_key'].includes(error)
    assert NO_KEY_ERRORS == {AuthErrorCode.MISSING, AuthErrorCode.NOT_API_KEY}


@pytest.mark.parametrize("code", list(AuthErrorCode))
def test_error_response_accepts_auth_codes(code: AuthErrorCode) -> None:
    # cobalt: fail(res, `error.api.auth.key.${error}`), and fail() always answers 400.
    status, body = error_response(code)
    assert status == 400
    assert body.model_dump(mode="json", exclude_none=True) == _error(code.value)


def _bare_request(app_: FastAPI) -> Request:
    return Request({"type": "http", "app": app_, "headers": []})


def test_get_api_keys_returns_the_loaded_keys() -> None:
    other = FastAPI()
    keys = {KEY: ApiKey(key=KEY)}
    other.state.api_keys = keys
    assert get_api_keys(_bare_request(other)) is keys


def test_get_api_keys_without_the_lifespan_raises() -> None:
    with pytest.raises(RuntimeError, match="API keys"):
        get_api_keys(_bare_request(FastAPI()))


def test_request_api_key_is_none_by_default() -> None:
    assert request_api_key(_bare_request(FastAPI())) is None


def test_request_api_key_returns_what_the_middleware_stored() -> None:
    request = _bare_request(FastAPI())
    api_key = ApiKey(key=KEY)
    request.state.api_key = api_key
    assert request_api_key(request) is api_key


def test_request_api_key_ignores_a_value_that_is_not_a_key() -> None:
    request = _bare_request(FastAPI())
    request.state.api_key = KEY  # a plain string, not an ApiKey
    assert request_api_key(request) is None


# --- keys switched off ---------------------------------------------------------------


@pytest.mark.parametrize(
    "authorization",
    [
        pytest.param(None, id="no header"),
        pytest.param("Api-Key nope", id="broken key"),
        pytest.param(VALID_HEADER, id="well-formed key"),
    ],
)
def test_without_a_key_url_nothing_is_checked(
    start: Start, seen: list[ApiKey | None], authorization: str | None
) -> None:
    # cobalt: `if (!env.apiKeyURL) return next();`, even for a broken header.
    c = start()
    response = _post(c, authorization)
    assert response.status_code == 200
    assert response.json() == STUB_OK
    assert seen == [None]


def test_without_a_key_url_the_keys_are_never_read(start: Start) -> None:
    # The lifespan sets no app.state.api_keys, so get_api_keys would raise.
    c = start()
    assert _post(c).status_code == 200


# --- keys on: what each header gives -------------------------------------------------

# (Authorization header or None, expected error or None; None means it reaches
# the route)
OPTIONAL_CASES = [
    pytest.param(None, None, id="no header is anonymous"),
    pytest.param("", None, id="empty header is anonymous (not_api_key)"),
    pytest.param("Bearer abc.def.ghi", None, id="bearer is anonymous (not_api_key)"),
    pytest.param("Api-Key not-a-uuid", "auth.key.invalid", id="broken key"),
    pytest.param(f"Api-Key {KEY} extra", "auth.key.invalid", id="extra text"),
    pytest.param(f"Api-Key {OTHER_KEY}", "auth.key.not_found", id="unknown key"),
    pytest.param(VALID_HEADER, None, id="valid key"),
    pytest.param(f"api-key {KEY}", None, id="valid key, lowercase scheme"),
]

REQUIRED_CASES = [
    pytest.param(None, "auth.key.missing", id="no header"),
    pytest.param("", "auth.key.not_api_key", id="empty header"),
    pytest.param("Bearer abc.def.ghi", "auth.key.not_api_key", id="bearer"),
    pytest.param("Api-Key not-a-uuid", "auth.key.invalid", id="broken key"),
    pytest.param(f"Api-Key {OTHER_KEY}", "auth.key.not_found", id="unknown key"),
    pytest.param(VALID_HEADER, None, id="valid key"),
]


@pytest.mark.parametrize(("authorization", "expected"), OPTIONAL_CASES)
def test_auth_optional(
    start: Start,
    seen: list[ApiKey | None],
    authorization: str | None,
    expected: str | None,
) -> None:
    c = start(PLAIN_FILE)
    response = _post(c, authorization)
    if expected is None:
        assert response.status_code == 200
        assert response.json() == STUB_OK
        assert len(seen) == 1
    else:
        assert response.status_code == 400
        assert response.json() == _error(expected)
        assert seen == []  # the route never ran


@pytest.mark.parametrize(("authorization", "expected"), REQUIRED_CASES)
def test_auth_required(
    start: Start,
    seen: list[ApiKey | None],
    authorization: str | None,
    expected: str | None,
) -> None:
    c = start(PLAIN_FILE, required=True)
    response = _post(c, authorization)
    if expected is None:
        assert response.status_code == 200
        assert response.json() == STUB_OK
        assert len(seen) == 1
    else:
        assert response.status_code == 400
        assert response.json() == _error(expected)
        assert seen == []


# --- what reaches the route: request.state.api_key -----------------------------------


def test_an_accepted_key_reaches_the_route(
    start: Start, seen: list[ApiKey | None]
) -> None:
    c = start({KEY: {"name": "me", "limit": 500}})
    _post(c, VALID_HEADER)
    assert seen == [ApiKey(key=KEY, name="me", limit=500)]


@pytest.mark.parametrize(
    "authorization",
    [pytest.param(None, id="no header"), pytest.param("Bearer x", id="bearer")],
)
def test_an_anonymous_request_reaches_the_route_without_a_key(
    start: Start, seen: list[ApiKey | None], authorization: str | None
) -> None:
    c = start(PLAIN_FILE)
    _post(c, authorization)
    assert seen == [None]


def test_a_key_does_not_leak_into_the_next_request(
    start: Start, seen: list[ApiKey | None]
) -> None:
    c = start(PLAIN_FILE)
    _post(c, VALID_HEADER)
    _post(c)
    assert seen == [ApiKey(key=KEY), None]


# --- the inputs the middleware passes to authorize() ---------------------------------

# A key that only works from 203.0.113.0/24.
IP_FILE: dict[str, object] = {KEY: {"ips": ["203.0.113.0/24"]}}


@pytest.mark.parametrize(
    ("peer", "expected"),
    [
        pytest.param("203.0.113.9", None, id="allowed ip"),
        pytest.param("198.51.100.1", "auth.key.ip_not_allowed", id="other ip"),
        # TestClient's default peer is the name "testclient", which is no IP.
        pytest.param("testclient", "auth.key.invalid_ip", id="not an ip"),
    ],
)
def test_the_client_ip_is_checked(
    start: Start, peer: str, expected: str | None
) -> None:
    c = start(IP_FILE, peer=peer)
    response = _post(c, VALID_HEADER)
    if expected is None:
        assert response.status_code == 200
    else:
        assert response.json() == _error(expected)


def test_the_ip_is_the_real_client_behind_a_trusted_proxy(start: Start) -> None:
    # ProxyHeadersMiddleware runs first, so the key check sees the forwarded IP,
    # not the proxy's own address (10.0.0.2 is not in the key's range).
    c = start(IP_FILE, peer="10.0.0.2")
    response = _post(c, VALID_HEADER, {"x-forwarded-for": "203.0.113.9"})
    assert response.status_code == 200


def test_an_untrusted_peer_cannot_forge_its_ip(start: Start) -> None:
    c = start(IP_FILE, peer="198.51.100.1")
    response = _post(c, VALID_HEADER, {"x-forwarded-for": "203.0.113.9"})
    assert response.json() == _error("auth.key.ip_not_allowed")


# A key that only works with curl.
UA_FILE: dict[str, object] = {KEY: {"userAgents": ["curl/*"]}}


@pytest.mark.parametrize(
    ("user_agent", "expected"),
    [
        pytest.param("curl/8.4.0", None, id="allowed user agent"),
        pytest.param("Mozilla/5.0", "auth.key.ua_not_allowed", id="other agent"),
        # TestClient sends "testclient" when the test sets nothing.
        pytest.param(None, "auth.key.ua_not_allowed", id="testclient's default"),
    ],
)
def test_the_user_agent_is_checked(
    start: Start, user_agent: str | None, expected: str | None
) -> None:
    c = start(UA_FILE)
    headers = {} if user_agent is None else {"user-agent": user_agent}
    response = _post(c, VALID_HEADER, headers)
    if expected is None:
        assert response.status_code == 200
    else:
        assert response.json() == _error(expected)


# --- order: which check answers first ------------------------------------------------


def test_bad_accept_header_wins_over_a_bad_key(start: Start) -> None:
    c = start(PLAIN_FILE, required=True)
    response = _post(c, "Api-Key nope", {"accept": "text/html"})
    assert response.json() == _error("header.accept")


def test_oversized_body_wins_over_a_bad_key(start: Start) -> None:
    c = start(PLAIN_FILE, required=True)
    big = json.dumps({"url": "x" * 1100})
    response = c.post("/", content=big, headers={**JSON, "authorization": "nope"})
    assert response.json() == _error("invalid_body")


def test_a_bad_key_wins_over_a_bad_body(start: Start) -> None:
    # The body is validated in the route, after the key check, as in cobalt
    # (express.json runs after the key middleware).
    c = start(PLAIN_FILE)
    response = c.post(
        "/",
        content="not json",
        headers={**JSON, "authorization": f"Api-Key {OTHER_KEY}"},
    )
    assert response.json() == _error("auth.key.not_found")


def test_a_missing_key_wins_over_a_missing_url(start: Start) -> None:
    c = start(PLAIN_FILE, required=True)
    response = c.post("/", json={}, headers=JSON)
    assert response.json() == _error("auth.key.missing")


def test_middleware_order() -> None:
    # Starlette lists the outermost layer first; index 0 is ProxyHeadersMiddleware
    # (tests/test_app.py) and index 1 is SettingsCorsMiddleware (tests/test_cors.py).
    # Each @app.middleware("http") layer keeps its function in kwargs["dispatch"].
    # Starlette types kwargs values as `object`, so getattr.
    names = [
        getattr(m.kwargs["dispatch"], "__name__", None) for m in app.user_middleware[2:]
    ]
    assert names == [
        "_check_headers",
        "_check_api_key",
        "_check_session",
        "_rate_limit",
    ]


# --- the rate limiter never sees a rejected key --------------------------------------


def test_a_rejected_key_is_not_counted(start: Start) -> None:
    c = start(PLAIN_FILE, RATELIMIT_MAX="3")
    for _ in range(5):
        rejected = _post(c, f"Api-Key {OTHER_KEY}")
        assert rejected.status_code == 400
        assert _limit_headers(rejected) == {}
    response = _post(c)
    assert response.status_code == 200
    assert _limit_headers(response)["ratelimit-remaining"] == "2"


# --- per-key rate limits (3d-2) ------------------------------------------------------
#
# cobalt: `limit: (req) => req.rateLimitMax || env.rateLimitMax` and
# `keyGenerator: req => req.rateLimitKey || keyGenerator(req)` (core/api.js:92-95).
# A key's counter follows the key across IPs; the window stays the instance's.
# "unlimited" skips the limiter (option A, ADR 0020); cobalt counts it and sends
# `Infinity` in the headers.
#
# Small, different numbers, so a header that mixes them up fails.
WINDOW, MAX = "30", "3"
LIMITED_KEY = "aaaaaaaa-0000-0000-0000-000000000001"  # "limit": 5
DEFAULT_KEY = "aaaaaaaa-0000-0000-0000-000000000002"  # no limit field
UNLIMITED_KEY = "aaaaaaaa-0000-0000-0000-000000000003"  # "limit": "unlimited"
LIMITS_FILE: dict[str, object] = {
    LIMITED_KEY: {"limit": 5},
    DEFAULT_KEY: {},
    UNLIMITED_KEY: {"limit": "unlimited"},
}


def _auth(key: str) -> str:
    return f"Api-Key {key}"


def _start_limits(start: Start, peer: str = "203.0.113.1") -> TestClient:
    return start(LIMITS_FILE, peer=peer, RATELIMIT_WINDOW=WINDOW, RATELIMIT_MAX=MAX)


def _peer(address: str) -> TestClient:
    """Another client on the app that is already running.

    Without `with`, TestClient skips the lifespan, so it shares the running app's
    store, salt and keys instead of making new ones.
    """
    return TestClient(app, client=(address, 50000))


class _RecordingStore:
    """A RateLimitStore that remembers every call and always answers one hit."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    async def hit(self, key: str, window_seconds: int) -> Hit:
        self.calls.append((key, window_seconds))
        return Hit(count=1, reset_after=float(window_seconds))


# ... the limit ----------------------------------------------------------------------


def test_a_key_with_a_limit_uses_its_own_limit(start: Start) -> None:
    c = _start_limits(start)
    response = _post(c, _auth(LIMITED_KEY))
    assert response.status_code == 200
    assert _limit_headers(response) == {
        "ratelimit-policy": "5;w=30",
        "ratelimit-limit": "5",
        "ratelimit-remaining": "4",
        "ratelimit-reset": "30",
    }


def test_a_key_without_a_limit_uses_ratelimit_max(start: Start) -> None:
    c = _start_limits(start)
    response = _post(c, _auth(DEFAULT_KEY))
    assert _limit_headers(response)["ratelimit-policy"] == "3;w=30"
    assert _limit_headers(response)["ratelimit-remaining"] == "2"


def test_a_key_is_blocked_after_its_own_limit(start: Start) -> None:
    c = _start_limits(start)
    for _ in range(5):
        assert _post(c, _auth(LIMITED_KEY)).status_code == 200

    blocked = _post(c, _auth(LIMITED_KEY))
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "error.api.rate_exceeded"
    assert blocked.json()["error"]["context"] == {"limit": 30}
    assert blocked.headers["retry-after"] == "30"
    assert _limit_headers(blocked)["ratelimit-policy"] == "5;w=30"
    assert _limit_headers(blocked)["ratelimit-remaining"] == "0"


def test_a_reload_changes_the_limit_and_keeps_the_count(start: Start) -> None:
    c = _start_limits(start)
    _post(c, _auth(LIMITED_KEY))

    app.state.api_keys = {LIMITED_KEY: ApiKey(key=LIMITED_KEY, limit=10)}
    response = _post(c, _auth(LIMITED_KEY))
    assert _limit_headers(response)["ratelimit-policy"] == "10;w=30"
    assert _limit_headers(response)["ratelimit-remaining"] == "8"


# ... the counter --------------------------------------------------------------------


def test_a_key_shares_its_count_across_ips(start: Start) -> None:
    c = _start_limits(start, peer="203.0.113.1")
    _post(c, _auth(LIMITED_KEY))
    _post(c, _auth(LIMITED_KEY))
    response = _post(_peer("198.51.100.7"), _auth(LIMITED_KEY))
    assert _limit_headers(response)["ratelimit-remaining"] == "2"


def test_a_key_does_not_use_the_ips_quota(start: Start) -> None:
    c = _start_limits(start)
    for _ in range(4):
        _post(c, _auth(LIMITED_KEY))
    anonymous = _post(c)
    assert anonymous.status_code == 200
    assert _limit_headers(anonymous)["ratelimit-remaining"] == "2"


def test_a_key_still_works_when_the_ip_is_blocked(start: Start) -> None:
    c = _start_limits(start)
    for _ in range(3):
        _post(c)
    assert _post(c).status_code == 429

    response = _post(c, _auth(DEFAULT_KEY))
    assert response.status_code == 200
    assert _limit_headers(response)["ratelimit-remaining"] == "2"


def test_two_keys_on_one_ip_have_two_counters(start: Start) -> None:
    c = _start_limits(start)
    _post(c, _auth(LIMITED_KEY))
    _post(c, _auth(LIMITED_KEY))
    response = _post(c, _auth(DEFAULT_KEY))
    assert _limit_headers(response)["ratelimit-remaining"] == "2"


def test_the_counter_name_is_the_hashed_key(start: Start) -> None:
    c = _start_limits(start)
    store = _RecordingStore()
    app.state.rate_limit_store = store
    _post(c, _auth(LIMITED_KEY))
    assert store.calls == [
        (f"api:{rate_key(LIMITED_KEY, salt=app.state.rate_salt)}", 30)
    ]


def test_the_counter_name_does_not_contain_the_key(start: Start) -> None:
    # In Phase 8 the counters live in Redis; the secret must not (ADR 0020).
    c = _start_limits(start)
    store = _RecordingStore()
    app.state.rate_limit_store = store
    _post(c, _auth(LIMITED_KEY))
    [(name, _)] = store.calls
    assert LIMITED_KEY not in name


# ... "unlimited" (option A) ---------------------------------------------------------


def test_an_unlimited_key_is_never_blocked(start: Start) -> None:
    c = _start_limits(start)
    for _ in range(10):
        response = _post(c, _auth(UNLIMITED_KEY))
        assert response.status_code == 200
        assert _limit_headers(response) == {}


def test_an_unlimited_key_is_not_counted(start: Start) -> None:
    c = _start_limits(start)
    store = _RecordingStore()
    app.state.rate_limit_store = store
    _post(c, _auth(UNLIMITED_KEY))
    assert store.calls == []


def test_an_unlimited_key_does_not_use_the_ips_quota(start: Start) -> None:
    c = _start_limits(start)
    for _ in range(5):
        _post(c, _auth(UNLIMITED_KEY))
    assert _limit_headers(_post(c))["ratelimit-remaining"] == "2"


def test_a_reload_can_make_a_key_unlimited(start: Start) -> None:
    c = _start_limits(start)
    assert _limit_headers(_post(c, _auth(LIMITED_KEY))) != {}
    app.state.api_keys = {LIMITED_KEY: ApiKey(key=LIMITED_KEY, limit="unlimited")}
    assert _limit_headers(_post(c, _auth(LIMITED_KEY))) == {}


# ... requests without an accepted key are counted by IP, as before -----------------


@pytest.mark.parametrize(
    "authorization",
    [pytest.param(None, id="no header"), pytest.param("Bearer x", id="bearer")],
)
def test_an_anonymous_request_is_counted_by_ip(
    start: Start, authorization: str | None
) -> None:
    c = _start_limits(start, peer="203.0.113.1")
    store = _RecordingStore()
    app.state.rate_limit_store = store
    _post(c, authorization)
    assert store.calls == [
        (f"api:{rate_key('203.0.113.1', salt=app.state.rate_salt)}", 30)
    ]


def test_without_a_key_url_a_key_header_is_counted_by_ip(start: Start) -> None:
    c = start(peer="203.0.113.1", RATELIMIT_WINDOW=WINDOW, RATELIMIT_MAX=MAX)
    response = _post(c, _auth(UNLIMITED_KEY))
    assert _limit_headers(response)["ratelimit-policy"] == "3;w=30"
    _post(c)
    assert _limit_headers(_post(c))["ratelimit-remaining"] == "0"


@pytest.mark.parametrize("key", [LIMITED_KEY, UNLIMITED_KEY])
def test_tunnel_is_counted_by_ip_even_with_a_key(start: Start, key: str) -> None:
    # cobalt's apiTunnelLimiter never reads rateLimitKey or rateLimitMax.
    c = start(LIMITS_FILE, peer="203.0.113.1", TUNNEL_RATELIMIT_MAX="4")
    store = _RecordingStore()
    app.state.rate_limit_store = store
    c.get("/tunnel", headers={"authorization": _auth(key)})
    assert store.calls == [
        (f"tunnel:{rate_key('203.0.113.1', salt=app.state.rate_salt)}", 60)
    ]


# --- per-key services (3d-3) ---------------------------------------------------------
#
# cobalt: extract(normalizedRequest.url, APIKeys.getAllowedServices(req.rateLimitKey))
# (core/api.js:249-252). A key's set replaces the instance's enabled services, so
# "all" (and a list that names it) reaches a service DISABLED_SERVICES turned off.
# The pure rule is tested in tests/test_apikey.py.

LINKS = {
    "twitter": "https://twitter.com/u/status/1",
    "youtube": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "streamable": "https://streamable.com/p9cln4",
    "tiktok": "https://www.tiktok.com/@user/video/7300000000000000000",
}
NO_FIELD_KEY = "bbbbbbbb-0000-0000-0000-000000000001"  # no allowedServices
TIKTOK_KEY = "bbbbbbbb-0000-0000-0000-000000000002"  # ["tiktok"]
YOUTUBE_KEY = "bbbbbbbb-0000-0000-0000-000000000003"  # ["youtube"]
ALL_KEY = "bbbbbbbb-0000-0000-0000-000000000004"  # "all"
NONE_KEY = "bbbbbbbb-0000-0000-0000-000000000005"  # []
SERVICES_FILE: dict[str, object] = {
    NO_FIELD_KEY: {},
    TIKTOK_KEY: {"allowedServices": ["tiktok"]},
    YOUTUBE_KEY: {"allowedServices": ["youtube"]},
    ALL_KEY: {"allowedServices": "all"},
    NONE_KEY: {"allowedServices": []},
}


def _start_services(start: Start) -> TestClient:
    # The instance turns youtube off for everyone without a key that allows it.
    return start(SERVICES_FILE, DISABLED_SERVICES="youtube")


def _post_link(c: TestClient, service: str, key: str | None) -> Any:
    headers = {**JSON}
    if key is not None:
        headers["authorization"] = _auth(key)
    return c.post("/", json={"url": LINKS[service]}, headers=headers)


def _stub_ok(service: str) -> dict[str, str]:
    return {
        "status": "redirect",
        "url": f"https://stub.example/{service}",
        "filename": service,
    }


# (key or None, the link's service, allowed?)
SERVICE_CASES = [
    # Anonymous and a key without the field follow DISABLED_SERVICES.
    pytest.param(None, "twitter", True, id="anonymous, enabled service"),
    pytest.param(None, "youtube", False, id="anonymous, disabled service"),
    pytest.param(NO_FIELD_KEY, "tiktok", True, id="no field, enabled service"),
    pytest.param(NO_FIELD_KEY, "youtube", False, id="no field, disabled service"),
    # A list replaces the instance's set.
    pytest.param(TIKTOK_KEY, "tiktok", True, id="listed service"),
    pytest.param(TIKTOK_KEY, "twitter", False, id="enabled but not listed"),
    pytest.param(TIKTOK_KEY, "youtube", False, id="disabled and not listed"),
    pytest.param(YOUTUBE_KEY, "youtube", True, id="listed beats DISABLED_SERVICES"),
    pytest.param(YOUTUBE_KEY, "twitter", False, id="only youtube"),
    # "all" is every known service, disabled ones too.
    pytest.param(ALL_KEY, "twitter", True, id="all: twitter"),
    pytest.param(ALL_KEY, "youtube", True, id="all: disabled youtube"),
    pytest.param(ALL_KEY, "streamable", True, id="all: streamable"),
    pytest.param(ALL_KEY, "tiktok", True, id="all: tiktok"),
    # [] is truthy in JS, so cobalt keeps it: the key can use nothing.
    pytest.param(NONE_KEY, "twitter", False, id="empty list: twitter"),
    pytest.param(NONE_KEY, "tiktok", False, id="empty list: tiktok"),
]


@pytest.mark.parametrize(("key", "service", "allowed"), SERVICE_CASES)
def test_services_per_key(
    start: Start, key: str | None, service: str, allowed: bool
) -> None:
    # The stub resolver's redirect proves extract accepted the link; `seen` can't
    # tell, because FastAPI resolves get_resolver before the route body runs.
    c = _start_services(start)
    response = _post_link(c, service, key)
    if allowed:
        assert response.status_code == 200
        assert response.json() == _stub_ok(service)
    else:
        assert response.status_code == 400
        assert response.json() == _error("service.disabled")


def test_without_a_key_url_a_key_header_does_not_change_services(start: Start) -> None:
    # Keys switched off: the header is never read, so DISABLED_SERVICES applies.
    c = start(DISABLED_SERVICES="youtube")
    response = _post_link(c, "youtube", ALL_KEY)
    assert response.json() == _error("service.disabled")


def test_a_reload_changes_a_keys_services(start: Start) -> None:
    c = _start_services(start)
    assert _post_link(c, "tiktok", TIKTOK_KEY).status_code == 200

    app.state.api_keys = {
        TIKTOK_KEY: ApiKey(key=TIKTOK_KEY, allowed_services=frozenset({"twitter"}))
    }
    assert _post_link(c, "tiktok", TIKTOK_KEY).json() == _error("service.disabled")
    assert _post_link(c, "twitter", TIKTOK_KEY).status_code == 200


def test_one_keys_services_do_not_leak_into_the_next_request(start: Start) -> None:
    c = _start_services(start)
    assert _post_link(c, "youtube", ALL_KEY).status_code == 200
    assert _post_link(c, "youtube", None).json() == _error("service.disabled")


def test_instance_info_lists_the_instance_services_even_with_a_key(
    start: Start,
) -> None:
    # cobalt's serverInfo uses env.enabledServices; it never looks at a key.
    c = _start_services(start)
    response = c.get("/", headers={"authorization": _auth(ALL_KEY)})
    assert response.json()["cobalt"]["services"] == [
        "twitter",
        "streamable",
        "tiktok",
        "facebook",
    ]


# --- other routes are not affected ---------------------------------------------------


def test_tunnel_is_not_checked(start: Start) -> None:
    # cobalt only puts the key middleware on app.post('/').
    c = start(PLAIN_FILE, required=True)
    response = c.get("/tunnel", headers={"authorization": "Api-Key nope"})
    assert "auth.key" not in response.text


def test_instance_info_is_not_checked(start: Start) -> None:
    c = start(PLAIN_FILE, required=True)
    assert c.get("/").status_code == 200


# --- the reload: every request reads the current keys --------------------------------


def test_each_request_reads_the_current_keys(start: Start) -> None:
    # The reload task replaces app.state.api_keys; the middleware must not keep
    # an old copy.
    c = start(PLAIN_FILE)
    assert _post(c, VALID_HEADER).status_code == 200

    app.state.api_keys = {}
    assert _post(c, VALID_HEADER).json() == _error("auth.key.not_found")

    app.state.api_keys = {OTHER_KEY: ApiKey(key=OTHER_KEY)}
    assert _post(c, f"Api-Key {OTHER_KEY}").status_code == 200
