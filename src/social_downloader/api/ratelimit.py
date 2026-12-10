from dataclasses import dataclass
from typing import Final, Literal

from social_downloader.api.settings import Settings
from social_downloader.domain.apikey import ApiKey
from social_downloader.domain.ratelimit import RateLimitDecision, group_ip

RATE_SALT_BYTES: Final[int] = 64  # cobalt: rateSalt, 64 random bytes per start
UNKNOWN_CLIENT: Final[str] = "unknown"


@dataclass(frozen=True)
class RateLimitRule:
    name: Literal["api", "tunnel"]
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
    return None


def client_group(host: str | None) -> str:
    if host is None:
        return UNKNOWN_CLIENT
    group = group_ip(host)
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


def rate_subject(rule: RateLimitRule, host: str | None, api_key: ApiKey | None) -> str:
    if rule.name == "api" and api_key is not None:
        return api_key.key
    return client_group(host)
