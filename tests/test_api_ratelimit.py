"""The HTTP side of rate limiting (Phase 7, item 2c): api/ratelimit.py and the 429 body.

cobalt sets up two limiters in api/src/core/api.js (lines 68-110):
`apiLimiter` on POST / (RATELIMIT_WINDOW 60 s, RATELIMIT_MAX 20) and
`apiTunnelLimiter` on GET /tunnel (60 s, 40). Both use express-rate-limit with
`standardHeaders: 'draft-6'`. Everything here is pure, so no app is needed.
"""

from dataclasses import FrozenInstanceError

import pytest

from social_downloader.api.errors import ApiErrorCode, rate_exceeded_response
from social_downloader.api.ratelimit import (
    RATE_SALT_BYTES,
    UNKNOWN_CLIENT,
    RateLimitRule,
    client_group,
    rate_limit_headers,
    rule_for,
)
from social_downloader.api.settings import Settings
from social_downloader.domain.ratelimit import RateLimitDecision

# Four different numbers, so a row that swaps two of them fails.
SETTINGS = Settings(
    ratelimit_window=30,
    ratelimit_max=5,
    tunnel_ratelimit_window=90,
    tunnel_ratelimit_max=7,
)
API_RULE = RateLimitRule(name="api", window_seconds=30, limit=5)
TUNNEL_RULE = RateLimitRule(name="tunnel", window_seconds=90, limit=7)


# --- constants ------------------------------------------------------------------------


def test_rate_salt_size_matches_cobalt() -> None:
    # security/secrets.js: rateSalt is 64 random bytes, made once per start.
    assert RATE_SALT_BYTES == 64


def test_unknown_client_name() -> None:
    assert UNKNOWN_CLIENT == "unknown"


def test_rule_is_frozen() -> None:
    with pytest.raises(FrozenInstanceError):
        API_RULE.limit = 100  # type: ignore[misc]


# --- rule_for: which requests are limited, and by which rule --------------------------
#
# cobalt: `app.post('/', apiLimiter)` (line 195) and
# `app.get('/tunnel', apiTunnelLimiter, ...)` (line 288). Nothing else is limited.

# (method, path, expected rule)
RULE_CASES = [
    pytest.param("POST", "/", API_RULE, id="POST / is the api rule"),
    pytest.param("GET", "/tunnel", TUNNEL_RULE, id="GET /tunnel is the tunnel rule"),
    pytest.param("GET", "/", None, id="GET / (instance info) is not limited"),
    pytest.param("POST", "/tunnel", None, id="POST /tunnel (405) is not limited"),
    # FastAPI's GET routes don't answer HEAD (405), unlike Express's app.get.
    pytest.param("HEAD", "/tunnel", None, id="HEAD /tunnel (405) is not limited"),
    pytest.param("PUT", "/", None, id="PUT / is not limited"),
    pytest.param("GET", "/tunnel/", None, id="trailing slash is another path"),
    pytest.param("POST", "/tunnel/x", None, id="path below /tunnel"),
    pytest.param("GET", "/nothing-here", None, id="unknown path (404)"),
]


@pytest.mark.parametrize(("method", "path", "expected"), RULE_CASES)
def test_rule_for(method: str, path: str, expected: RateLimitRule | None) -> None:
    assert rule_for(method, path, SETTINGS) == expected


def test_rule_for_reads_the_default_settings() -> None:
    settings = Settings()
    assert rule_for("POST", "/", settings) == RateLimitRule("api", 60, 20)
    assert rule_for("GET", "/tunnel", settings) == RateLimitRule("tunnel", 60, 40)


# --- client_group: what gets hashed into the key --------------------------------------
#
# A real IP is grouped by group_ip (IPv4 whole, IPv6 by /56). Anything else is
# still limited under its own name (decision 1 of item 2c), where cobalt's
# ipaddr.parse would throw.

# (request.client.host or None, expected group)
CLIENT_GROUP_CASES = [
    pytest.param("1.2.3.4", "1.2.3.4", id="ipv4 kept whole"),
    pytest.param("2001:db8:0:1:2:3:4:5", "2001:db8::", id="ipv6 grouped by /56"),
    pytest.param("2001:db8:0:ff::1", "2001:db8::", id="same /56, other host"),
    pytest.param("2001:db8:0:100::1", "2001:db8:0:100::", id="next /56"),
    pytest.param("::ffff:1.2.3.4", "1.2.3.4", id="ipv4-mapped becomes ipv4"),
    pytest.param("testclient", "testclient", id="TestClient's default peer"),
    pytest.param("garbage", "garbage", id="garbage from a trusted proxy"),
    pytest.param("", "", id="empty host is kept as it is"),
    pytest.param(None, "unknown", id="no client at all"),
    # The fallback name and a host spelled "unknown" share one counter. Harmless:
    # both are already outside what a real address can be.
    pytest.param("unknown", "unknown", id="literal unknown"),
]


@pytest.mark.parametrize(("host", "expected"), CLIENT_GROUP_CASES)
def test_client_group(host: str | None, expected: str) -> None:
    assert client_group(host) == expected


# --- rate_limit_headers: express-rate-limit's setDraft6Headers ------------------------
#
#   response.setHeader("RateLimit-Policy", `${info.limit};w=${windowSeconds}`);
#   response.setHeader("RateLimit-Limit", info.limit.toString());
#   response.setHeader("RateLimit-Remaining", info.remaining.toString());
#   response.setHeader("RateLimit-Reset", resetSeconds.toString());
#
# HTTP header names are case-insensitive; we write them in lowercase, like every
# other header in this project.


# (decision, window, expected headers)
HEADER_CASES = [
    pytest.param(
        RateLimitDecision(allowed=True, limit=20, remaining=19, reset_seconds=60),
        60,
        {
            "ratelimit-policy": "20;w=60",
            "ratelimit-limit": "20",
            "ratelimit-remaining": "19",
            "ratelimit-reset": "60",
        },
        id="first hit",
    ),
    pytest.param(
        RateLimitDecision(allowed=True, limit=20, remaining=0, reset_seconds=12),
        60,
        {
            "ratelimit-policy": "20;w=60",
            "ratelimit-limit": "20",
            "ratelimit-remaining": "0",
            "ratelimit-reset": "12",
        },
        id="last allowed hit",
    ),
    pytest.param(
        RateLimitDecision(allowed=False, limit=40, remaining=0, reset_seconds=1),
        90,
        {
            "ratelimit-policy": "40;w=90",
            "ratelimit-limit": "40",
            "ratelimit-remaining": "0",
            "ratelimit-reset": "1",
        },
        id="blocked, policy shows the window not the reset",
    ),
]


@pytest.mark.parametrize(("decision", "window", "expected"), HEADER_CASES)
def test_rate_limit_headers(
    decision: RateLimitDecision, window: int, expected: dict[str, str]
) -> None:
    assert rate_limit_headers(decision, window) == expected


def test_headers_never_include_retry_after() -> None:
    # Retry-After belongs only to a 429; the middleware adds it there.
    decision = RateLimitDecision(allowed=False, limit=1, remaining=0, reset_seconds=5)
    assert "retry-after" not in rate_limit_headers(decision, 60)


# --- rate_exceeded_response: cobalt's handleRateExceeded ------------------------------
#
#   code: "error.api.rate_exceeded",
#   context: { limit: env.rateLimitWindow }     <- the window, not the max
#   return res.status(429).json(body);


def test_rate_exceeded_code() -> None:
    assert ApiErrorCode.RATE_EXCEEDED.value == "rate_exceeded"


@pytest.mark.parametrize("window", [1, 60, 3600])
def test_rate_exceeded_response(window: int) -> None:
    status, body = rate_exceeded_response(window)
    assert status == 429
    assert body.model_dump(mode="json", exclude_none=True) == {
        "status": "error",
        "error": {"code": "error.api.rate_exceeded", "context": {"limit": window}},
    }


def test_rate_exceeded_limit_is_a_number() -> None:
    # A JSON number (60), not a string ("60"): cobalt's clients do maths with it.
    _, body = rate_exceeded_response(60)
    dumped = body.model_dump(mode="json", exclude_none=True)
    assert type(dumped["error"]["context"]["limit"]) is int
