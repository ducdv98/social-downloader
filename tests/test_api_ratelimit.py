"""The HTTP side of rate limiting (Phase 7, items 2c, 3d-2 and 4b): api/ratelimit.py
and the 429 body.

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
    rate_subject,
    rule_for,
)
from social_downloader.api.settings import Settings
from social_downloader.domain.apikey import ApiKey, KeyLimit
from social_downloader.domain.ratelimit import RateLimitDecision

# Six different numbers, so a row that swaps two of them fails.
SETTINGS = Settings(
    ratelimit_window=30,
    ratelimit_max=5,
    tunnel_ratelimit_window=90,
    tunnel_ratelimit_max=7,
    session_ratelimit_window=45,
    session_ratelimit_max=3,
)
API_RULE = RateLimitRule(name="api", window_seconds=30, limit=5)
TUNNEL_RULE = RateLimitRule(name="tunnel", window_seconds=90, limit=7)
SESSION_RULE = RateLimitRule(name="session", window_seconds=45, limit=3)

KEY = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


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
    assert rule_for(method, path, SETTINGS, api_key=None) == expected


def test_rule_for_reads_the_default_settings() -> None:
    settings = Settings()
    assert rule_for("POST", "/", settings, api_key=None) == RateLimitRule("api", 60, 20)
    assert rule_for("GET", "/tunnel", settings, api_key=None) == RateLimitRule(
        "tunnel", 60, 40
    )


def test_rule_for_needs_api_key_by_keyword() -> None:
    # Keyword-only and no default: forgetting it in the middleware is a mypy error,
    # and so is passing it by position. At runtime both raise TypeError.
    with pytest.raises(TypeError):
        rule_for("POST", "/", SETTINGS)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        rule_for("POST", "/", SETTINGS, None)  # type: ignore[call-arg]


# --- rule_for with an API key (3d-2) ------------------------------------------------
#
# cobalt: `limit: (req) => req.rateLimitMax || env.rateLimitMax` (core/api.js:92).
# The window is always the instance's: express-rate-limit's windowMs is not per
# request. "unlimited" is Infinity in cobalt (api-keys.js:107-108), which never
# blocks; we skip the limiter instead (option A, ADR 0020).

# (the key's limit, expected rule for POST /)
KEY_RULE_CASES = [
    pytest.param(None, API_RULE, id="no limit field uses RATELIMIT_MAX"),
    pytest.param(500, RateLimitRule("api", 30, 500), id="a bigger limit"),
    pytest.param(2, RateLimitRule("api", 30, 2), id="a smaller limit"),
    pytest.param(1, RateLimitRule("api", 30, 1), id="the smallest limit"),
    # Equal to RATELIMIT_MAX: still the key's own number, nothing special.
    pytest.param(5, RateLimitRule("api", 30, 5), id="same as the default"),
    pytest.param("unlimited", None, id="unlimited is not limited"),
]


@pytest.mark.parametrize(("limit", "expected"), KEY_RULE_CASES)
def test_rule_for_post_with_a_key(
    limit: KeyLimit | None, expected: RateLimitRule | None
) -> None:
    api_key = ApiKey(key=KEY, limit=limit)
    assert rule_for("POST", "/", SETTINGS, api_key=api_key) == expected


@pytest.mark.parametrize("limit", [pytest.param(None, id="no limit"), 500, "unlimited"])
def test_rule_for_tunnel_ignores_the_key(limit: KeyLimit | None) -> None:
    # cobalt's apiTunnelLimiter has a fixed limit and never reads rateLimitMax.
    api_key = ApiKey(key=KEY, limit=limit)
    assert rule_for("GET", "/tunnel", SETTINGS, api_key=api_key) == TUNNEL_RULE


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/"), ("PUT", "/"), ("POST", "/tunnel"), ("GET", "/nothing-here")],
)
def test_rule_for_a_key_never_limits_other_routes(method: str, path: str) -> None:
    api_key = ApiKey(key=KEY, limit=500)
    assert rule_for(method, path, SETTINGS, api_key=api_key) is None


def test_rule_for_reads_the_default_max_with_a_key() -> None:
    settings = Settings()
    api_key = ApiKey(key=KEY)
    assert rule_for("POST", "/", settings, api_key=api_key) == RateLimitRule(
        "api", 60, 20
    )


def test_rule_for_reads_the_current_settings_for_a_key() -> None:
    # The fallback is read from the settings given, not from a constant.
    settings = Settings(ratelimit_max=9, ratelimit_window=11)
    api_key = ApiKey(key=KEY)
    assert rule_for("POST", "/", settings, api_key=api_key) == RateLimitRule(
        "api", 11, 9
    )


def test_rule_for_ignores_the_other_key_fields() -> None:
    # Only `limit` matters here; IPs, user agents and services are checked elsewhere.
    api_key = ApiKey(
        key=KEY,
        name="me",
        limit=50,
        networks=(),
        user_agents=(),
        allowed_services=frozenset({"tiktok"}),
    )
    assert rule_for("POST", "/", SETTINGS, api_key=api_key) == RateLimitRule(
        "api", 30, 50
    )


# --- rate_subject: what gets hashed into the counter name (3d-2) ---------------------
#
# cobalt: `keyGenerator: req => req.rateLimitKey || keyGenerator(req)` on POST /
# (core/api.js:95), and `keyGenerator: req => keyGenerator(req)` on GET /tunnel
# (line 105), which never reads the key.

KEYED = ApiKey(key=KEY, limit=500)

# (rule, host, api key, expected subject)
SUBJECT_CASES = [
    pytest.param(API_RULE, "1.2.3.4", None, "1.2.3.4", id="anonymous ipv4"),
    pytest.param(
        API_RULE, "2001:db8:0:1::1", None, "2001:db8::", id="anonymous ipv6 grouped"
    ),
    pytest.param(API_RULE, None, None, "unknown", id="anonymous without a client"),
    pytest.param(API_RULE, "1.2.3.4", KEYED, KEY, id="a key replaces the ip"),
    pytest.param(API_RULE, "5.6.7.8", KEYED, KEY, id="same key from another ip"),
    pytest.param(API_RULE, None, KEYED, KEY, id="a key without a client"),
    pytest.param(
        API_RULE,
        "1.2.3.4",
        ApiKey(key=KEY),
        KEY,
        id="a key without a limit still has its own counter",
    ),
    pytest.param(TUNNEL_RULE, "1.2.3.4", None, "1.2.3.4", id="tunnel anonymous"),
    pytest.param(TUNNEL_RULE, "1.2.3.4", KEYED, "1.2.3.4", id="tunnel ignores a key"),
    pytest.param(
        RateLimitRule("api", 60, 500),
        "1.2.3.4",
        KEYED,
        KEY,
        id="any api rule, not only API_RULE",
    ),
]


@pytest.mark.parametrize(("rule", "host", "api_key", "expected"), SUBJECT_CASES)
def test_rate_subject(
    rule: RateLimitRule, host: str | None, api_key: ApiKey | None, expected: str
) -> None:
    assert rate_subject(rule, host, api_key, session_token=None) == expected


def test_two_keys_have_two_subjects() -> None:
    other = "11111111-2222-3333-4444-555555555555"
    first = rate_subject(API_RULE, "1.2.3.4", ApiKey(key=KEY), session_token=None)
    second = rate_subject(API_RULE, "1.2.3.4", ApiKey(key=other), session_token=None)
    assert first != second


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


# --- the session rule (Phase 7, item 4b) ----------------------------------------------
#
# cobalt: `app.post("/session", sessionLimiter, ...)` (core/api.js line 207), with
# SESSION_RATELIMIT_WINDOW 60 s and SESSION_RATELIMIT_MAX 10, keyed by the client's
# hashed IP (the same keyGenerator as the tunnel). sessionLimiter runs before the
# route checks env.sessionEnabled, so /session is counted even with sessions off.

# (method, path, expected rule)
SESSION_RULE_CASES = [
    pytest.param("POST", "/session", SESSION_RULE, id="POST /session"),
    pytest.param("GET", "/session", None, id="GET /session (405) is not limited"),
    pytest.param("POST", "/session/", None, id="trailing slash is another path"),
    pytest.param("POST", "/sessions", None, id="another path"),
]


@pytest.mark.parametrize(("method", "path", "expected"), SESSION_RULE_CASES)
def test_rule_for_session(
    method: str, path: str, expected: RateLimitRule | None
) -> None:
    assert rule_for(method, path, SETTINGS, api_key=None) == expected


def test_session_rule_applies_with_sessions_off() -> None:
    # SETTINGS sets no TURNSTILE_* or JWT_SECRET.
    assert SETTINGS.session is None
    assert rule_for("POST", "/session", SETTINGS, api_key=None) == SESSION_RULE


def test_session_rule_reads_the_default_settings() -> None:
    rule = rule_for("POST", "/session", Settings(), api_key=None)
    assert rule == RateLimitRule(name="session", window_seconds=60, limit=10)


@pytest.mark.parametrize("limit", [pytest.param(None, id="no limit"), 500, "unlimited"])
def test_session_rule_ignores_the_key(limit: KeyLimit | None) -> None:
    # The key check runs on POST / only, so no key ever reaches /session; and if
    # one did, a key's limit is for POST / (cobalt's req.rateLimitMax).
    api_key = ApiKey(key=KEY) if limit is None else ApiKey(key=KEY, limit=limit)
    assert rule_for("POST", "/session", SETTINGS, api_key=api_key) == SESSION_RULE


# (host, api key, expected subject): the session counter is per IP group (/56).
SESSION_SUBJECT_CASES = [
    pytest.param("1.2.3.4", None, "1.2.3.4", id="ipv4"),
    pytest.param("2001:db8:0:1::1", None, "2001:db8::", id="ipv6 grouped by /56"),
    pytest.param("2001:db8:0:1::1", KEYED, "2001:db8::", id="a key changes nothing"),
    pytest.param(None, None, "unknown", id="no client"),
]


@pytest.mark.parametrize(("host", "api_key", "expected"), SESSION_SUBJECT_CASES)
def test_session_subject(
    host: str | None, api_key: ApiKey | None, expected: str
) -> None:
    assert rate_subject(SESSION_RULE, host, api_key, session_token=None) == expected


# --- client_group with another IPv6 prefix (4b) ---------------------------------------
#
# The session token binds to getIP(req, 32); the rate limit keeps /56. One function,
# one keyword, so both use the same fallbacks for odd hosts.

# (host, prefix, expected group)
CLIENT_GROUP_PREFIX_CASES = [
    pytest.param("2001:db8:abcd:12ff::1", 32, "2001:db8::", id="ipv6 /32"),
    pytest.param("2001:db8:ffff:ffff::1", 32, "2001:db8::", id="same /32, far away"),
    pytest.param("2001:db9::1", 32, "2001:db9::", id="next /32"),
    pytest.param("2001:db8:abcd:12ff::1", 56, "2001:db8:abcd:1200::", id="ipv6 /56"),
    pytest.param("1.2.3.4", 32, "1.2.3.4", id="ipv4 is never cut"),
    pytest.param("::ffff:1.2.3.4", 32, "1.2.3.4", id="ipv4-mapped becomes ipv4"),
    pytest.param("testclient", 32, "testclient", id="not an address"),
    pytest.param(None, 32, "unknown", id="no client"),
]


@pytest.mark.parametrize(("host", "prefix", "expected"), CLIENT_GROUP_PREFIX_CASES)
def test_client_group_with_a_prefix(
    host: str | None, prefix: int, expected: str
) -> None:
    assert client_group(host, ipv6_prefix=prefix) == expected


def test_client_group_default_prefix_is_still_56() -> None:
    host = "2001:db8:abcd:12ff::1"
    assert client_group(host) == client_group(host, ipv6_prefix=56)


def test_client_group_prefix_is_keyword_only() -> None:
    with pytest.raises(TypeError):
        client_group("::1", 32)  # type: ignore[call-arg]


# --- rate_subject with a session token (Phase 7, item 4c) ----------------------------
#
# cobalt: req.rateLimitKey = hashHmac(token, 'rate') (core/api.js:182), and
# apiLimiter's keyGenerator uses it before the IP. The token is hashed with the rate
# salt like every other subject, so the store never holds it.

TOKEN = "header.payload.signature"

# (rule, host, api key, session token, expected subject)
TOKEN_SUBJECT_CASES = [
    pytest.param(API_RULE, "1.2.3.4", None, TOKEN, TOKEN, id="a token replaces the ip"),
    pytest.param(API_RULE, "5.6.7.8", None, TOKEN, TOKEN, id="same token, other ip"),
    pytest.param(API_RULE, None, None, TOKEN, TOKEN, id="a token without a client"),
    # The middleware never sets both (a key skips the session check); if it did,
    # the key wins, like cobalt's `!env.sessionEnabled || req.rateLimitKey`.
    pytest.param(API_RULE, "1.2.3.4", KEYED, TOKEN, KEY, id="a key wins over a token"),
    pytest.param(
        TUNNEL_RULE, "1.2.3.4", None, TOKEN, "1.2.3.4", id="tunnel ignores it"
    ),
    pytest.param(
        SESSION_RULE, "1.2.3.4", None, TOKEN, "1.2.3.4", id="/session ignores it"
    ),
]


@pytest.mark.parametrize(
    ("rule", "host", "api_key", "token", "expected"), TOKEN_SUBJECT_CASES
)
def test_rate_subject_with_a_session_token(
    rule: RateLimitRule,
    host: str | None,
    api_key: ApiKey | None,
    token: str,
    expected: str,
) -> None:
    assert rate_subject(rule, host, api_key, session_token=token) == expected


def test_two_tokens_have_two_subjects() -> None:
    first = rate_subject(API_RULE, "1.2.3.4", None, session_token="a.b.c")
    second = rate_subject(API_RULE, "1.2.3.4", None, session_token="a.b.d")
    assert first != second


def test_session_token_is_keyword_only() -> None:
    with pytest.raises(TypeError):
        rate_subject(API_RULE, "1.2.3.4", None, TOKEN)  # type: ignore[call-arg]
