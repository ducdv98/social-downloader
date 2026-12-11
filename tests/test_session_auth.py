"""The session check on POST / (Phase 7, item 4c).

cobalt: core/api.js lines 135-190.

    app.post('/', (req, res, next) => {            // the key check
        ...
        if ((env.sessionEnabled || !env.authRequired)
            && ['missing', 'not_api_key'].includes(error)) {
            return next();
        }
        ...
    });

    app.post('/', (req, res, next) => {            // the session check
        if (!env.sessionEnabled || req.rateLimitKey) {
            return next();
        }
        ... Authorization: Bearer <token>, verified for getIP(req, 32) ...
        req.rateLimitKey = hashHmac(token, 'rate');
        next();
    });

    app.post('/', apiLimiter);

The middleware order is: proxy headers -> header and body check -> key check ->
session check -> rate limit -> route. check_session itself is tested row by row in
tests/test_session.py; here we check the wiring.
"""

import json
import time
from collections.abc import Iterator, Mapping
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Protocol

import httpx
import pytest
import respx
from fastapi import Request
from fastapi.testclient import TestClient

from social_downloader.api.app import (
    Resolver,
    app,
    get_resolver,
    request_session_token,
)
from social_downloader.api.ratelimit import client_group
from social_downloader.api.schemas import ApiRequest, RedirectResponse, ResponseModel
from social_downloader.domain.session import (
    SESSION_IPV6_PREFIX,
    generate_token,
    new_jti,
)
from social_downloader.domain.url import Extracted
from social_downloader.infra.turnstile import TURNSTILE_VERIFY_URL

SITEKEY = "1x00000000000000000000AA"
TURNSTILE_SECRET = "1x0000000000000000000000000000000AA"
JWT_SECRET = "0123456789abcdef-test-secret"
SESSION_VARIABLES = {
    "TURNSTILE_SITEKEY": SITEKEY,
    "TURNSTILE_SECRET": TURNSTILE_SECRET,
    "JWT_SECRET": JWT_SECRET,
}

PEER = "203.0.113.7"
KEY = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
URL = "https://twitter.com/u/status/1"
JSON = {"accept": "application/json", "content-type": "application/json"}
STUB_OK = {
    "status": "redirect",
    "url": "https://stub.example/twitter",
    "filename": "twitter",
}


def _error(code: str) -> dict[str, Any]:
    return {"status": "error", "error": {"code": f"error.api.{code}"}}


def _token(peer: str = PEER, *, secret: str = JWT_SECRET, lifetime: int = 120) -> str:
    """A token as POST /session would make it for `peer`."""
    return generate_token(
        client_group(peer, ipv6_prefix=SESSION_IPV6_PREFIX),
        secret=secret.encode(),
        now=int(time.time()),
        lifetime=lifetime,
        jti=new_jti(),
    ).token


def _bearer(token: str) -> dict[str, str]:
    return {"authorization": f"Bearer {token}"}


# --- fixtures ------------------------------------------------------------------------


async def _stub_resolver(
    request: ApiRequest, extracted: Extracted
) -> tuple[int, ResponseModel]:
    return 200, RedirectResponse(
        url=f"https://stub.example/{extracted.service}",
        filename=extracted.service,
    )


@pytest.fixture(autouse=True)
def seen_tokens() -> Iterator[list[str | None]]:
    """Use a stub resolver, and record request_session_token() for each request."""
    calls: list[str | None] = []

    def override(http_request: Request) -> Resolver:
        calls.append(request_session_token(http_request))
        return _stub_resolver

    app.dependency_overrides[get_resolver] = override
    yield calls
    app.dependency_overrides.clear()


class Start(Protocol):
    def __call__(
        self,
        *,
        sessions: bool = ...,
        keys: Mapping[str, object] | None = ...,
        required: bool = ...,
        peer: str = ...,
        **variables: str,
    ) -> TestClient: ...


@pytest.fixture
def start(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Start]:
    with ExitStack() as stack:

        def run(
            *,
            sessions: bool = True,
            keys: Mapping[str, object] | None = None,
            required: bool = False,
            peer: str = PEER,
            **variables: str,
        ) -> TestClient:
            if sessions:
                for name, value in SESSION_VARIABLES.items():
                    monkeypatch.setenv(name, value)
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


def _post(c: TestClient, headers: Mapping[str, str] | None = None) -> Any:
    return c.post("/", json={"url": URL}, headers={**JSON, **(headers or {})})


# --- sessions off: nothing changes ---------------------------------------------------


def test_sessions_off_needs_no_token(start: Start) -> None:
    response = _post(start(sessions=False))
    assert response.status_code == 200
    assert response.json() == STUB_OK


def test_sessions_off_ignores_a_bearer_header(start: Start) -> None:
    response = _post(start(sessions=False), {"authorization": "Bearer nonsense"})
    assert response.status_code == 200


def test_sessions_off_stores_no_token(
    start: Start, seen_tokens: list[str | None]
) -> None:
    _post(start(sessions=False), _bearer(_token()))
    assert seen_tokens == [None]


# --- sessions on ---------------------------------------------------------------------


def test_no_header_is_jwt_missing(start: Start) -> None:
    response = _post(start())
    assert response.status_code == 400
    assert response.json() == _error("auth.jwt.missing")


def test_a_valid_token_reaches_the_route(start: Start) -> None:
    response = _post(start(), _bearer(_token()))
    assert response.status_code == 200
    assert response.json() == STUB_OK


def test_the_route_sees_the_token(start: Start, seen_tokens: list[str | None]) -> None:
    token = _token()
    _post(start(), _bearer(token))
    assert seen_tokens == [token]


# (authorization header) that must give auth.jwt.invalid
INVALID_CASES = [
    pytest.param({"authorization": "Bearer nonsense"}, id="not a token"),
    pytest.param({"authorization": "Basic dXNlcjpwYXNz"}, id="another scheme"),
    pytest.param({"authorization": "Bearer"}, id="no token"),
    pytest.param({"authorization": "x" * 256}, id="256 characters"),
    pytest.param(
        {"authorization": f"Api-Key {KEY}"}, id="an api key without a key file"
    ),
]


@pytest.mark.parametrize("headers", INVALID_CASES)
def test_bad_headers_are_jwt_invalid(start: Start, headers: dict[str, str]) -> None:
    response = _post(start(), headers)
    assert response.status_code == 400
    assert response.json() == _error("auth.jwt.invalid")


def test_a_token_for_another_ip_is_invalid(start: Start) -> None:
    response = _post(start(), _bearer(_token("198.51.100.9")))
    assert response.json() == _error("auth.jwt.invalid")


def test_a_token_for_the_same_ipv6_slash_32_is_valid(start: Start) -> None:
    client = start(peer="2001:db8:ffff:1::9")
    response = _post(client, _bearer(_token("2001:db8:1::1")))
    assert response.status_code == 200


def test_a_token_signed_with_another_secret_is_invalid(start: Start) -> None:
    token = _token(secret="another-secret-of-28-letters")
    assert _post(start(), _bearer(token)).json() == _error("auth.jwt.invalid")


def test_an_expired_token_is_invalid(start: Start) -> None:
    # A lifetime of -1 second: the exp claim is already in the past.
    response = _post(start(), _bearer(_token(lifetime=-1)))
    assert response.json() == _error("auth.jwt.invalid")


def test_header_check_comes_first(start: Start) -> None:
    # cobalt: the Accept / Content-Type check is the first app.post('/').
    client = start()
    response = client.post("/", json={"url": URL}, headers={"accept": "text/html"})
    assert response.json() == _error("header.accept")


def test_other_routes_need_no_token(start: Start) -> None:
    client = start()
    assert client.get("/").status_code == 200
    # GET /tunnel without a query is the tunnel's own 400, with an empty body.
    tunnel = client.get("/tunnel")
    assert "auth.jwt" not in tunnel.text
    session = client.post("/session")
    assert session.json() == _error("auth.turnstile.missing")


# --- the rate limit counts per token -------------------------------------------------


def test_a_failed_session_check_is_not_counted(start: Start) -> None:
    # The session check runs before apiLimiter, so rejected requests are free and
    # carry no rate-limit headers.
    client = start(RATELIMIT_MAX="1")
    first = _post(client)
    second = _post(client)
    assert (first.status_code, second.status_code) == (400, 400)
    assert "ratelimit-limit" not in second.headers
    assert _post(client, _bearer(_token())).status_code == 200


def test_the_limit_is_per_token(start: Start) -> None:
    client = start(RATELIMIT_MAX="1")
    first, second = _token(), _token()
    assert _post(client, _bearer(first)).status_code == 200
    assert _post(client, _bearer(first)).status_code == 429
    # Same IP, new token: a new counter, as in cobalt (hashHmac(token, 'rate')).
    assert _post(client, _bearer(second)).status_code == 200


def test_a_session_uses_the_default_limit(start: Start) -> None:
    response = _post(start(RATELIMIT_MAX="7"), _bearer(_token()))
    assert response.headers["ratelimit-limit"] == "7"


# --- API keys and sessions together (open question 52) -------------------------------
#
# cobalt's key check forgives `missing` and `not_api_key` when sessions are on, even
# with API_AUTH_REQUIRED; the session check then needs a Bearer token. An accepted
# key skips the session check (`req.rateLimitKey` is already set).


def test_a_valid_api_key_needs_no_token(
    start: Start, seen_tokens: list[str | None]
) -> None:
    client = start(keys={KEY: {}}, required=True)
    response = _post(client, {"authorization": f"Api-Key {KEY}"})
    assert response.status_code == 200
    assert seen_tokens == [None]


def test_auth_required_with_sessions_takes_a_token(start: Start) -> None:
    # Without sessions this would be auth.key.not_api_key.
    client = start(keys={KEY: {}}, required=True)
    assert _post(client, _bearer(_token())).status_code == 200


def test_auth_required_with_sessions_and_no_header_is_jwt_missing(
    start: Start,
) -> None:
    # Without sessions this would be auth.key.missing.
    client = start(keys={KEY: {}}, required=True)
    assert _post(client).json() == _error("auth.jwt.missing")


@pytest.mark.parametrize(
    ("authorization", "code"),
    [
        pytest.param("Api-Key not-a-uuid", "auth.key.invalid", id="bad key"),
        pytest.param(
            "Api-Key 11111111-2222-3333-4444-555555555555",
            "auth.key.not_found",
            id="unknown key",
        ),
    ],
)
def test_a_bad_api_key_is_still_rejected(
    start: Start, authorization: str, code: str
) -> None:
    # Only `missing` and `not_api_key` are forgiven; a wrong key is a key error.
    client = start(keys={KEY: {}})
    assert _post(client, {"authorization": authorization}).json() == _error(code)


def test_auth_required_without_sessions_is_unchanged(start: Start) -> None:
    client = start(sessions=False, keys={KEY: {}}, required=True)
    assert _post(client).json() == _error("auth.key.missing")
    assert _post(client, _bearer("x")).json() == _error("auth.key.not_api_key")


# --- GET / shows the sitekey ---------------------------------------------------------
#
# cobalt: turnstileSitekey: env.sessionEnabled ? env.turnstileSitekey : undefined
# (core/api.js line 57). The web app reads it to draw the challenge.


def test_instance_info_shows_the_sitekey(start: Start) -> None:
    info = start().get("/").json()
    assert info["cobalt"]["turnstileSitekey"] == SITEKEY


def test_instance_info_hides_the_sitekey_with_sessions_off(start: Start) -> None:
    info = start(sessions=False).get("/").json()
    assert "turnstileSitekey" not in info["cobalt"]


def test_instance_info_never_shows_the_secrets(start: Start) -> None:
    text = start().get("/").text
    assert TURNSTILE_SECRET not in text
    assert JWT_SECRET not in text


# --- end to end ----------------------------------------------------------------------


def test_a_session_from_post_session_opens_post_slash(start: Start) -> None:
    with respx.mock(assert_all_called=True) as router:
        router.post(TURNSTILE_VERIFY_URL).respond(200, json={"success": True})
        client = start()
        session = client.post(
            "/session", headers={"cf-turnstile-response": "XXXX.DUMMY.TOKEN.XXXX"}
        )
        token = session.json()["token"]
    response = _post(client, _bearer(token))
    assert response.status_code == 200
    assert response.json() == STUB_OK


def test_cloudflare_is_not_called_by_post_slash(start: Start) -> None:
    # Verifying a token needs only the secret: no network.
    with respx.mock(assert_all_called=False) as router:
        route = router.post(TURNSTILE_VERIFY_URL).mock(
            return_value=httpx.Response(200, json={"success": True})
        )
        _post(start(), _bearer(_token()))
    assert route.call_count == 0
