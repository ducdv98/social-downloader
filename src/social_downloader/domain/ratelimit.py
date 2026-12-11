import base64
import hmac
import ipaddress
import math
from dataclasses import dataclass
from typing import Final, Protocol, runtime_checkable

IPV6_PREFIX: Final[int] = 56
RATELIMIT_WINDOW_SECONDS: Final[int] = 60
RATELIMIT_MAX: Final[int] = 20
TUNNEL_RATELIMIT_WINDOW_SECONDS: Final[int] = 60
TUNNEL_RATELIMIT_MAX: Final[int] = 40

SESSION_RATELIMIT_WINDOW_SECONDS: Final[int] = 60
SESSION_RATELIMIT_MAX: Final[int] = 10


def group_ip(ip: str, *, ipv6_prefix: int = IPV6_PREFIX) -> str | None:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None

    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if isinstance(addr, ipaddress.IPv4Address):
        return str(addr)

    network = ipaddress.ip_network((addr, ipv6_prefix), strict=False)
    return str(network.network_address)


def rate_key(group: str, *, salt: bytes) -> str:
    if not salt:
        raise ValueError("salt must not be empty")

    digest = hmac.digest(salt, group.encode(), "sha256")
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


@dataclass(frozen=True)
class Hit:
    count: int  # hits in the current window, this one included
    reset_after: float  # seconds until the window ends


@runtime_checkable
class RateLimitStore(Protocol):
    async def hit(self, key: str, window_seconds: int) -> Hit: ...


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    limit: int
    remaining: int
    reset_seconds: int


def decide(hit: Hit, *, limit: int) -> RateLimitDecision:
    allowed = hit.count <= limit
    remaining = max(limit - hit.count, 0)
    reset_seconds = max(math.ceil(hit.reset_after), 0)
    return RateLimitDecision(allowed, limit, remaining, reset_seconds)
