"""POST /session: a Turnstile answer in, a session token out (Phase 7, item 4b).

cobalt: core/api.js lines 207-232.

    app.post("/session", sessionLimiter, async (req, res) => {
        if (!env.sessionEnabled) {
            return fail(res, "error.api.auth.not_configured")
        }
        const turnstileResponse = req.header("cf-turnstile-response");
        if (!turnstileResponse) {
            return fail(res, "error.api.auth.turnstile.missing");
        }
        const turnstileResult = await verifyTurnstileToken(turnstileResponse, req.ip);
        if (!turnstileResult) {
            return fail(res, "error.api.auth.turnstile.invalid");
        }
        try {
            res.json(jwt.generate(getIP(req, 32)));
        } catch {
            return fail(res, "error.api.generic");
        }
    });

The middleware order is: proxy headers -> header check (POST / only) -> key check
(POST / only) -> rate limit (the "session" rule) -> route. Cloudflare is replaced by
respx; verify_turnstile itself is tested in tests/test_turnstile.py, and the token
in tests/test_session.py. Here we check that the route wires them together.

POST / does not read the token until item 4c.
"""

import base64
import json
import time
from collections.abc import Iterator
from contextlib import ExitStack
from typing import Any, Protocol

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from social_downloader.api.app import app
from social_downloader.api.errors import ApiErrorCode
from social_downloader.api.ratelimit import client_group
from social_downloader.domain.session import (
    SESSION_IPV6_PREFIX,
    ip_hash,
    verify_token,
)
from social_downloader.infra.turnstile import TURNSTILE_VERIFY_URL

SITEKEY = "1x00000000000000000000AA"
TURNSTILE_SECRET = "1x0000000000000000000000000000000AA"
JWT_SECRET = "0123456789abcdef-test-secret"
SESSION_VARIABLES = {
    "TURNSTILE_SITEKEY": SITEKEY,
    "TURNSTILE_SECRET": TURNSTILE_SECRET,
    "JWT_SECRET": JWT_SECRET,
}

ANSWER = "XXXX.DUMMY.TOKEN.XXXX"
ANSWER_HEADER = {"cf-turnstile-response": ANSWER}
PEER = "203.0.113.7"


def _error(code: str) -> dict[str, Any]:
    return {"status": "error", "error": {"code": f"error.api.{code}"}}


def _claims(token: str) -> dict[str, Any]:
    payload = token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    assert isinstance(claims, dict)
    return claims


# --- fixtures ------------------------------------------------------------------------


@pytest.fixture
def cloudflare() -> Iterator[respx.Route]:
    """siteverify, answering success unless a test changes it.

    respx also blocks every other outgoing request, so a test fails if the route
    calls anything but Cloudflare.
    """
    with respx.mock(assert_all_called=False) as router:
        route = router.post(TURNSTILE_VERIFY_URL)
        route.return_value = httpx.Response(200, json={"success": True})
        yield route


class Start(Protocol):
    def __call__(
        self, *, sessions: bool = ..., peer: str = ..., **variables: str
    ) -> TestClient: ...


@pytest.fixture
def start(monkeypatch: pytest.MonkeyPatch) -> Iterator[Start]:
    """Set the variables and start the app as a client at `peer`.

    `sessions=True` sets the three session variables; tests/conftest.py clears every
    settings variable first.
    """
    with ExitStack() as stack:

        def run(
            *, sessions: bool = True, peer: str = PEER, **variables: str
        ) -> TestClient:
            if sessions:
                for name, value in SESSION_VARIABLES.items():
                    monkeypatch.setenv(name, value)
            for name, value in variables.items():
                monkeypatch.setenv(name, value)
            return stack.enter_context(TestClient(app, client=(peer, 50000)))

        yield run


# --- the error codes -----------------------------------------------------------------


def test_new_error_codes() -> None:
    # The suffixes after "error.api.", as in cobalt's fail() calls and its
    # web/i18n/en/error/api.json.
    assert ApiErrorCode.AUTH_NOT_CONFIGURED.value == "auth.not_configured"
    assert ApiErrorCode.TURNSTILE_MISSING.value == "auth.turnstile.missing"
    assert ApiErrorCode.TURNSTILE_INVALID.value == "auth.turnstile.invalid"


# --- sessions off --------------------------------------------------------------------


def test_sessions_off_is_not_configured(start: Start, cloudflare: respx.Route) -> None:
    response = start(sessions=False).post("/session", headers=ANSWER_HEADER)
    assert response.status_code == 400
    assert response.json() == _error("auth.not_configured")
    assert cloudflare.call_count == 0


def test_sessions_off_is_checked_before_the_answer(
    start: Start, cloudflare: respx.Route
) -> None:
    # No header either: "not configured" still wins, as in cobalt's order.
    response = start(sessions=False).post("/session")
    assert response.json() == _error("auth.not_configured")


# --- the Turnstile answer ------------------------------------------------------------


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({}, id="no header"),
        pytest.param({"cf-turnstile-response": ""}, id="empty header"),
    ],
)
def test_no_answer_is_missing(
    start: Start, cloudflare: respx.Route, headers: dict[str, str]
) -> None:
    # cobalt: `if (!turnstileResponse)`, and "" is false in JS.
    response = start().post("/session", headers=headers)
    assert response.status_code == 400
    assert response.json() == _error("auth.turnstile.missing")
    assert cloudflare.call_count == 0


def test_header_name_is_case_insensitive(start: Start, cloudflare: respx.Route) -> None:
    response = start().post("/session", headers={"CF-Turnstile-Response": ANSWER})
    assert response.status_code == 200


def test_cloudflare_says_no(start: Start, cloudflare: respx.Route) -> None:
    cloudflare.return_value = httpx.Response(
        200, json={"success": False, "error-codes": ["invalid-input-response"]}
    )
    response = start().post("/session", headers=ANSWER_HEADER)
    assert response.status_code == 400
    assert response.json() == _error("auth.turnstile.invalid")


def test_cloudflare_unreachable_is_invalid(
    start: Start, cloudflare: respx.Route
) -> None:
    cloudflare.side_effect = httpx.ConnectError("refused")
    response = start().post("/session", headers=ANSWER_HEADER)
    assert response.status_code == 400
    assert response.json() == _error("auth.turnstile.invalid")


def test_cloudflare_gets_the_secret_the_answer_and_the_raw_ip(
    start: Start, cloudflare: respx.Route
) -> None:
    # remoteip is cobalt's req.ip: the address itself, not the /32 group.
    peer = "2001:db8:abcd:12ff::1"
    start(peer=peer).post("/session", headers=ANSWER_HEADER)
    assert cloudflare.call_count == 1
    assert json.loads(cloudflare.calls.last.request.content) == {
        "secret": TURNSTILE_SECRET,
        "response": ANSWER,
        "remoteip": peer,
    }


def test_no_accept_or_content_type_needed(
    start: Start, cloudflare: respx.Route
) -> None:
    # cobalt's Accept / Content-Type check is on app.post('/') only, and a browser
    # sends this request without a body.
    response = start().post(
        "/session", headers={**ANSWER_HEADER, "accept": "text/html"}
    )
    assert response.status_code == 200


def test_get_is_not_allowed(start: Start, cloudflare: respx.Route) -> None:
    assert start().get("/session").status_code == 405


# --- the token -----------------------------------------------------------------------


def test_answer_is_token_and_exp(start: Start, cloudflare: respx.Route) -> None:
    # cobalt: res.json(jwt.generate(...)), so exactly {token, exp} and no "status".
    response = start().post("/session", headers=ANSWER_HEADER)
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"token", "exp"}
    assert isinstance(body["token"], str)
    assert body["exp"] == 118


def test_exp_follows_jwt_expiry(start: Start, cloudflare: respx.Route) -> None:
    response = start(JWT_EXPIRY="300").post("/session", headers=ANSWER_HEADER)
    assert response.json()["exp"] == 298


def test_exp_claim_is_now_plus_the_lifetime(
    start: Start, cloudflare: respx.Route
) -> None:
    client = start(JWT_EXPIRY="300")
    before = int(time.time())
    token = client.post("/session", headers=ANSWER_HEADER).json()["token"]
    after = int(time.time())
    assert before + 300 <= _claims(token)["exp"] <= after + 300


def test_token_verifies_for_the_peer(start: Start, cloudflare: respx.Route) -> None:
    token = start().post("/session", headers=ANSWER_HEADER).json()["token"]
    group = client_group(PEER, ipv6_prefix=SESSION_IPV6_PREFIX)
    secret = JWT_SECRET.encode()
    assert verify_token(token, group, secret=secret, now=int(time.time())) is True


def test_token_is_signed_with_jwt_secret(start: Start, cloudflare: respx.Route) -> None:
    token = start().post("/session", headers=ANSWER_HEADER).json()["token"]
    other = b"another-secret-of-28-letters"
    assert verify_token(token, PEER, secret=other, now=int(time.time())) is False


# (peer, the address the token's sub is the hash of)
SUB_CASES = [
    pytest.param("203.0.113.7", "203.0.113.7", id="ipv4 whole"),
    pytest.param("2001:db8:abcd:12ff::1", "2001:db8::", id="ipv6 grouped by /32"),
    pytest.param("::ffff:203.0.113.7", "203.0.113.7", id="ipv4-mapped becomes ipv4"),
]


@pytest.mark.parametrize(("peer", "grouped"), SUB_CASES)
def test_sub_is_the_hash_of_the_grouped_ip(
    start: Start, cloudflare: respx.Route, peer: str, grouped: str
) -> None:
    token = start(peer=peer).post("/session", headers=ANSWER_HEADER).json()["token"]
    assert _claims(token)["sub"] == ip_hash(grouped, secret=JWT_SECRET.encode())


def test_a_phone_moving_inside_its_slash_32_keeps_its_session(
    start: Start, cloudflare: respx.Route
) -> None:
    # Why /32 and not /56: a mobile IPv6 address changes often, inside a big block.
    token = (
        start(peer="2001:db8:1::1")
        .post("/session", headers=ANSWER_HEADER)
        .json()["token"]
    )
    later = client_group("2001:db8:ffff:ffff::9", ipv6_prefix=SESSION_IPV6_PREFIX)
    secret = JWT_SECRET.encode()
    assert verify_token(token, later, secret=secret, now=int(time.time())) is True


def test_two_sessions_get_two_tokens(start: Start, cloudflare: respx.Route) -> None:
    # A new jti each time (new_jti), even within the same second.
    client = start()
    first = client.post("/session", headers=ANSWER_HEADER).json()["token"]
    second = client.post("/session", headers=ANSWER_HEADER).json()["token"]
    assert first != second
    assert _claims(first)["jti"] != _claims(second)["jti"]


# --- the session rate limit ----------------------------------------------------------


def test_the_limit_answers_429_with_cobalts_body(
    start: Start, cloudflare: respx.Route
) -> None:
    client = start(SESSION_RATELIMIT_MAX="2", SESSION_RATELIMIT_WINDOW="45")
    for _ in range(2):
        assert client.post("/session", headers=ANSWER_HEADER).status_code == 200
    response = client.post("/session", headers=ANSWER_HEADER)
    assert response.status_code == 429
    # The session window, not RATELIMIT_WINDOW (cobalt reports env.rateLimitWindow
    # in every handleRateExceeded; both are 60 by default).
    assert response.json() == {
        "status": "error",
        "error": {"code": "error.api.rate_exceeded", "context": {"limit": 45}},
    }
    assert response.headers["ratelimit-policy"] == "2;w=45"
    assert response.headers["ratelimit-remaining"] == "0"
    assert "retry-after" in response.headers


def test_a_limited_request_never_reaches_cloudflare(
    start: Start, cloudflare: respx.Route
) -> None:
    client = start(SESSION_RATELIMIT_MAX="1")
    client.post("/session", headers=ANSWER_HEADER)
    client.post("/session", headers=ANSWER_HEADER)
    assert cloudflare.call_count == 1


def test_successful_answers_carry_the_limit_headers(
    start: Start, cloudflare: respx.Route
) -> None:
    response = start().post("/session", headers=ANSWER_HEADER)
    assert response.headers["ratelimit-policy"] == "10;w=60"
    assert response.headers["ratelimit-limit"] == "10"
    assert response.headers["ratelimit-remaining"] == "9"


def test_failed_answers_count_too(start: Start, cloudflare: respx.Route) -> None:
    # The limiter runs before the route, so guessing answers costs a request each.
    client = start(SESSION_RATELIMIT_MAX="2")
    client.post("/session")  # turnstile.missing
    client.post("/session")  # turnstile.missing
    assert client.post("/session", headers=ANSWER_HEADER).status_code == 429


def test_the_limit_applies_with_sessions_off(
    start: Start, cloudflare: respx.Route
) -> None:
    # sessionLimiter runs before the `!env.sessionEnabled` check.
    client = start(sessions=False, SESSION_RATELIMIT_MAX="1")
    assert client.post("/session").json() == _error("auth.not_configured")
    assert client.post("/session").status_code == 429


def test_the_limit_is_per_client(start: Start, cloudflare: respx.Route) -> None:
    # Behind a trusted proxy (127.0.0.1), X-Forwarded-For names the client, so one
    # app can see two clients.
    client = start(peer="127.0.0.1", SESSION_RATELIMIT_MAX="1")

    def post(ip: str) -> int:
        headers = {**ANSWER_HEADER, "x-forwarded-for": ip}
        return int(client.post("/session", headers=headers).status_code)

    assert post("203.0.113.7") == 200
    assert post("203.0.113.7") == 429
    assert post("198.51.100.9") == 200


def test_session_and_tunnel_counters_are_separate(
    start: Start, cloudflare: respx.Route
) -> None:
    # Each rule has its own counter name ("session:..." vs "tunnel:..."), so using
    # up one never blocks the other.
    client = start(SESSION_RATELIMIT_MAX="1", TUNNEL_RATELIMIT_MAX="1")
    client.post("/session", headers=ANSWER_HEADER)
    assert client.post("/session", headers=ANSWER_HEADER).status_code == 429
    assert client.get("/tunnel").status_code != 429
