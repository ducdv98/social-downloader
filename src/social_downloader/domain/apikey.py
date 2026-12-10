import ipaddress
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Literal

UUID_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)

API_KEY_SCHEME: Final[str] = "api-key"
ALLOWED_FIELDS: Final[frozenset[str]] = frozenset(
    {"name", "limit", "ips", "userAgents", "allowedServices"}
)


class KeyFileError(ValueError):
    """The key file is malformed; the message says what is wrong."""


type KeyLimit = int | Literal["unlimited"]
type Network = ipaddress.IPv4Network | ipaddress.IPv6Network


class AuthErrorCode(StrEnum):
    MISSING = "auth.key.missing"
    NOT_API_KEY = "auth.key.not_api_key"
    INVALID = "auth.key.invalid"
    NOT_FOUND = "auth.key.not_found"
    INVALID_IP = "auth.key.invalid_ip"
    IP_NOT_ALLOWED = "auth.key.ip_not_allowed"
    UA_NOT_ALLOWED = "auth.key.ua_not_allowed"


NO_KEY_ERRORS: Final[frozenset[AuthErrorCode]] = frozenset(
    {AuthErrorCode.MISSING, AuthErrorCode.NOT_API_KEY}
)


@dataclass(frozen=True)
class ApiKey:
    key: str  # lowercase UUID
    name: str | None = None
    limit: KeyLimit | None = None  # None: the instance default
    networks: tuple[Network, ...] | None = None  # None: any IP
    user_agents: tuple[re.Pattern[str], ...] | None = None  # None: any User-Agent
    allowed_services: frozenset[str] | None = None  # None: the instance default


def wildcard_pattern(rule: str) -> re.Pattern[str]:
    pieces = rule.split("*")
    escaped = [re.escape(piece) for piece in pieces]
    return re.compile(".*".join(escaped))


def authorize(
    header: str | None,
    *,
    client_ip: str | None,
    user_agent: str | None,
    keys: Mapping[str, ApiKey],
) -> ApiKey | AuthErrorCode:
    if header is None:
        return AuthErrorCode.MISSING
    scheme, _, token = header.partition(" ")
    if scheme.lower() != API_KEY_SCHEME:
        return AuthErrorCode.NOT_API_KEY

    if UUID_PATTERN.fullmatch(token) is None:
        return AuthErrorCode.INVALID

    api_key = keys.get(token)
    if api_key is None:
        return AuthErrorCode.NOT_FOUND

    if api_key.networks is not None:
        if client_ip is None:
            return AuthErrorCode.INVALID_IP
        try:
            ip = ipaddress.ip_address(client_ip)
        except ValueError:
            return AuthErrorCode.INVALID_IP

        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if not any(ip in network for network in api_key.networks):
            return AuthErrorCode.IP_NOT_ALLOWED

    if api_key.user_agents is not None:
        ua = user_agent or ""
        if not any(pattern.fullmatch(ua) for pattern in api_key.user_agents):
            return AuthErrorCode.UA_NOT_ALLOWED

    return api_key


def parse_key_file(data: object, *, all_services: frozenset[str]) -> dict[str, ApiKey]:
    if not isinstance(data, dict):
        raise KeyFileError("input is not an object")

    # Every key first, then every details object, like cobalt (lines 38 and 42).
    if any(
        not isinstance(key, str) or UUID_PATTERN.fullmatch(key) is None for key in data
    ):
        raise KeyFileError("key file contains invalid key(s)")

    result: dict[str, ApiKey] = {}
    for key, value in data.items():
        if not isinstance(value, dict):
            raise KeyFileError("some key(s) are incorrectly configured")
        unexpected = next(
            (field for field in value if field not in ALLOWED_FIELDS), None
        )
        if unexpected is not None:
            raise KeyFileError(f"detail object contains unexpected key: {unexpected}")

        # Each field: absent means None; present must be valid ("in", not .get()).
        name: str | None = None
        if "name" in value:
            raw_name = value["name"]
            if not isinstance(raw_name, str):
                raise KeyFileError("detail object contains invalid name")
            name = raw_name

        limit: KeyLimit | None = None
        if "limit" in value:
            raw_limit = value["limit"]
            if raw_limit == "unlimited":
                limit = "unlimited"
            elif type(raw_limit) is int and raw_limit >= 1:  # type(): rejects bool
                limit = raw_limit
            else:
                raise KeyFileError("detail object contains invalid limit")

        networks: tuple[Network, ...] | None = None
        if "ips" in value:
            raw_ips = value["ips"]
            if not isinstance(raw_ips, list):
                raise KeyFileError(
                    "details object contains value for `ips` which is not an array"
                )
            parsed_ips: list[Network] = []
            for ip in raw_ips:
                if not isinstance(ip, str):
                    raise KeyFileError(
                        f"`ips` in details contains an invalid IP or CIDR range: {ip}"
                    )
                try:
                    parsed_ips.append(ipaddress.ip_network(ip, strict=False))
                except ValueError as e:
                    raise KeyFileError(
                        f"`ips` in details contains an invalid IP or CIDR range: {ip}"
                    ) from e
            networks = tuple(parsed_ips)

        user_agents: tuple[re.Pattern[str], ...] | None = None
        if "userAgents" in value:
            raw_uas = value["userAgents"]
            if not isinstance(raw_uas, list):
                raise KeyFileError(
                    "details object contains value for `userAgents`"
                    " which is not an array"
                )
            for ua in raw_uas:
                if not isinstance(ua, str):
                    raise KeyFileError(
                        f"`userAgents` in details contains an invalid user agent: {ua}"
                    )
            user_agents = tuple(wildcard_pattern(ua) for ua in raw_uas)

        allowed_services: frozenset[str] | None = None
        if "allowedServices" in value:
            raw_services = value["allowedServices"]
            if raw_services == "all":
                allowed_services = all_services
            elif isinstance(raw_services, list):
                # isinstance first: a nested list is unhashable (TypeError).
                if any(
                    not isinstance(s, str) or s not in all_services
                    for s in raw_services
                ):
                    raise KeyFileError(
                        "`allowedServices` in details contains an invalid service"
                    )
                allowed_services = frozenset(raw_services)
            else:
                raise KeyFileError(
                    "details object contains value for `allowedServices`"
                    " which is not an array or `all`"
                )

        result[key] = ApiKey(
            key=key,
            name=name,
            limit=limit,
            networks=networks,
            user_agents=user_agents,
            allowed_services=allowed_services,
        )

    return result


def services_for_key(
    api_key: ApiKey | None, *, default: frozenset[str]
) -> frozenset[str]:
    """The services this request may use: the key's own set, or the default."""
    if api_key is None:
        return default
    if api_key.allowed_services is None:
        return default
    return api_key.allowed_services
