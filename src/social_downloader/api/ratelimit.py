from dataclasses import dataclass
from typing import Final, Literal

from social_downloader.api.settings import Settings
from social_downloader.domain.apikey import ApiKey
from social_downloader.domain.ratelimit import IPV6_PREFIX, RateLimitDecision, group_ip

RATE_SALT_BYTES: Final[int] = 64  # cobalt: rateSalt, 64 random bytes per start
UNKNOWN_CLIENT: Final[str] = "unknown"


@dataclass(frozen=True)
class RateLimitRule:
    name: Literal["api", "tunnel", "session"]
    window_seconds: int
    limit: int


def rule_for(
    method: str, path: str, settings: Settings, *, api_key: ApiKey | None
) -> RateLimitRule | None:
    if method == "POST" and path == "/":
        if api_key is not None and api_key.limit == "unlimited":
            return None
        limit = settings.ratelimit_max
        if api_key is not None and isinstance(api_key.limit, int):
            limit = api_key.limit
        return RateLimitRule(
            name="api",
            window_seconds=settings.ratelimit_window,
            limit=limit,
        )

    if method == "GET" and path == "/tunnel":
        return RateLimitRule(
            name="tunnel",
            window_seconds=settings.tunnel_ratelimit_window,
            limit=settings.tunnel_ratelimit_max,
        )

    # cobalt's sessionLimiter runs before the route checks env.sessionEnabled, so
    # /session is counted even when sessions are off.
    if method == "POST" and path == "/session":
        return RateLimitRule(
            name="session",
            window_seconds=settings.session_ratelimit_window,
            limit=settings.session_ratelimit_max,
        )
    return None


def client_group(host: str | None, *, ipv6_prefix: int = IPV6_PREFIX) -> str:
    if host is None:
        return UNKNOWN_CLIENT
    group = group_ip(host, ipv6_prefix=ipv6_prefix)
    return group if group is not None else host


def rate_limit_headers(
    decision: RateLimitDecision, window_seconds: int
) -> dict[str, str]:
    return {
        "ratelimit-policy": f"{decision.limit};w={window_seconds}",
        "ratelimit-limit": str(decision.limit),
        "ratelimit-remaining": str(decision.remaining),
        "ratelimit-reset": str(decision.reset_seconds),
    }


def rate_subject(
    rule: RateLimitRule,
    host: str | None,
    api_key: ApiKey | None,
    *,
    session_token: str | None,
) -> str:
    # cobalt: keyGenerator: req => req.rateLimitKey || keyGenerator(req), where
    # rateLimitKey is the API key or the hashed session token (core/api.js:89, 182).
    if rule.name == "api":
        if api_key is not None:
            return api_key.key
        if session_token is not None:
            return session_token
    return client_group(host)
