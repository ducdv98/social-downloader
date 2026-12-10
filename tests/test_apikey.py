import ipaddress
import re
from dataclasses import FrozenInstanceError

import pytest

from social_downloader.domain.apikey import (
    API_KEY_SCHEME,
    UUID_PATTERN,
    ApiKey,
    AuthErrorCode,
    authorize,
    services_for_key,
    wildcard_pattern,
)

KEY = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
OTHER_KEY = "11111111-2222-3333-4444-555555555555"
VALID_HEADER = f"Api-Key {KEY}"


# --- constants ---------------------------------------------------------------------
#
# cobalt: UUID_REGEX (security/api-keys.js:14) and the "api-key" scheme (line 195).


def test_scheme_matches_cobalt() -> None:
    assert API_KEY_SCHEME == "api-key"


@pytest.mark.parametrize(
    ("text", "matches"),
    [
        pytest.param(KEY, True, id="lowercase uuid"),
        pytest.param("00000000-0000-0000-0000-000000000000", True, id="all zeros"),
        pytest.param(KEY.upper(), False, id="uppercase is rejected, like cobalt"),
        pytest.param(KEY[:-1], False, id="one digit short"),
        pytest.param(KEY + "f", False, id="one digit long"),
        pytest.param(KEY.replace("-", ""), False, id="no dashes"),
        pytest.param("gggggggg-bbbb-cccc-dddd-eeeeeeeeeeee", False, id="not hex"),
        pytest.param(f"{{{KEY}}}", False, id="braces"),
        pytest.param("", False, id="empty"),
    ],
)
def test_uuid_pattern(text: str, matches: bool) -> None:
    assert (UUID_PATTERN.fullmatch(text) is not None) is matches


def test_auth_error_codes_match_cobalt() -> None:
    # core/api.js:155 answers `error.api.auth.key.${error}`; error_response adds the
    # "error.api." prefix, so the values carry "auth.key." plus cobalt's reason.
    assert {code.value for code in AuthErrorCode} == {
        "auth.key.missing",
        "auth.key.not_api_key",
        "auth.key.invalid",
        "auth.key.not_found",
        "auth.key.invalid_ip",
        "auth.key.ip_not_allowed",
        "auth.key.ua_not_allowed",
    }
    assert AuthErrorCode.MISSING.value == "auth.key.missing"
    assert AuthErrorCode.NOT_API_KEY.value == "auth.key.not_api_key"
    assert AuthErrorCode.INVALID.value == "auth.key.invalid"
    assert AuthErrorCode.NOT_FOUND.value == "auth.key.not_found"
    assert AuthErrorCode.INVALID_IP.value == "auth.key.invalid_ip"
    assert AuthErrorCode.IP_NOT_ALLOWED.value == "auth.key.ip_not_allowed"
    assert AuthErrorCode.UA_NOT_ALLOWED.value == "auth.key.ua_not_allowed"


# --- ApiKey ------------------------------------------------------------------------


def test_api_key_defaults_mean_no_restriction() -> None:
    api_key = ApiKey(key=KEY)
    assert api_key.key == KEY
    assert api_key.name is None
    assert api_key.limit is None
    assert api_key.networks is None
    assert api_key.user_agents is None
    assert api_key.allowed_services is None


def test_api_key_is_frozen() -> None:
    api_key = ApiKey(key=KEY)
    with pytest.raises(FrozenInstanceError):
        api_key.key = OTHER_KEY  # type: ignore[misc]


def test_api_key_accepts_every_limit_form() -> None:
    assert ApiKey(key=KEY, limit=1000).limit == 1000
    assert ApiKey(key=KEY, limit="unlimited").limit == "unlimited"


# --- wildcard_pattern --------------------------------------------------------------
#
# cobalt's generateWildcardRegex (security/api-keys.js:9-12): "*" means any text,
# every other character is literal, and the whole User-Agent must match.

# (rule, user agent, matches)
WILDCARD_CASES = [
    pytest.param("*", "", True, id="star matches empty"),
    pytest.param("*", "anything at all", True, id="star matches anything"),
    pytest.param("curl/*", "curl/8.4.0", True, id="prefix"),
    pytest.param("curl/*", "curl/", True, id="star may be empty"),
    pytest.param("curl/*", "xcurl/8.4.0", False, id="anchored at the start"),
    pytest.param("curl/*", "Curl/8.4.0", False, id="case-sensitive"),
    pytest.param("*/1.0", "my-bot/1.0", True, id="suffix"),
    pytest.param("*/1.0", "my-bot/1.0 extra", False, id="anchored at the end"),
    pytest.param("*bot*", "robot", True, id="middle"),
    pytest.param("*bot*", "my bot here", True, id="middle with spaces"),
    pytest.param("*bot*", "bo t", False, id="middle missing"),
    pytest.param("a**b", "ab", True, id="double star, empty"),
    pytest.param("a**b", "a-b", True, id="double star, text"),
    pytest.param("my-bot", "my-bot", True, id="no star, exact"),
    pytest.param("my-bot", "my-bot2", False, id="no star, longer"),
    pytest.param("", "", True, id="empty rule matches empty"),
    pytest.param("", "x", False, id="empty rule only matches empty"),
    # Regex metacharacters are literal (re.escape).
    pytest.param("a.b", "a.b", True, id="dot literal"),
    pytest.param("a.b", "axb", False, id="dot is not any character"),
    pytest.param("(x)+[y]", "(x)+[y]", True, id="brackets literal"),
    pytest.param("(x)+[y]", "xxy", False, id="brackets are not a group or class"),
    pytest.param("^a$b", "^a$b", True, id="anchors literal"),
    pytest.param(r"a\b", r"a\b", True, id="backslash literal"),
    # Unlike fnmatch, "?" is a plain character, not "any one character".
    pytest.param("v?", "v?", True, id="question mark literal"),
    pytest.param("v?", "vx", False, id="question mark is not a wildcard"),
]


@pytest.mark.parametrize(("rule", "user_agent", "matches"), WILDCARD_CASES)
def test_wildcard_pattern(rule: str, user_agent: str, matches: bool) -> None:
    pattern = wildcard_pattern(rule)
    assert isinstance(pattern, re.Pattern)
    assert (pattern.fullmatch(user_agent) is not None) is matches


# --- authorize: the Authorization header -------------------------------------------
#
# validateAuthorization (security/api-keys.js:187-206), checks in order: missing,
# not_api_key, invalid, not_found. JS split(' ', 2) drops the rest, so cobalt rebuilds
# the header to catch extra text; str.partition keeps the rest in the token instead.

PLAIN_KEY = ApiKey(key=KEY)
PLAIN_KEYS = {KEY: PLAIN_KEY}

# (raw header, expected error; None means the key is accepted)
HEADER_CASES = [
    pytest.param(None, AuthErrorCode.MISSING, id="no header"),
    # Scheme checks.
    pytest.param("", AuthErrorCode.NOT_API_KEY, id="empty header"),
    pytest.param("Bearer abc.def.ghi", AuthErrorCode.NOT_API_KEY, id="bearer"),
    pytest.param(f"Bearer {KEY}", AuthErrorCode.NOT_API_KEY, id="bearer with uuid"),
    pytest.param(f"ApiKey {KEY}", AuthErrorCode.NOT_API_KEY, id="no dash"),
    pytest.param(KEY, AuthErrorCode.NOT_API_KEY, id="uuid without scheme"),
    pytest.param(f" Api-Key {KEY}", AuthErrorCode.NOT_API_KEY, id="leading space"),
    pytest.param(f"Api-Key\t{KEY}", AuthErrorCode.NOT_API_KEY, id="tab, not space"),
    # Token checks.
    pytest.param("Api-Key", AuthErrorCode.INVALID, id="scheme only"),
    pytest.param("Api-Key ", AuthErrorCode.INVALID, id="scheme and space only"),
    pytest.param(f"Api-Key  {KEY}", AuthErrorCode.INVALID, id="double space"),
    pytest.param(f"Api-Key {KEY} ", AuthErrorCode.INVALID, id="trailing space"),
    pytest.param(f"Api-Key {KEY} extra", AuthErrorCode.INVALID, id="extra text"),
    pytest.param(f"Api-Key {KEY.upper()}", AuthErrorCode.INVALID, id="uppercase"),
    pytest.param("Api-Key not-a-uuid", AuthErrorCode.INVALID, id="not a uuid"),
    pytest.param(f"Api-Key {KEY[:-1]}", AuthErrorCode.INVALID, id="short uuid"),
    # Lookup.
    pytest.param(f"Api-Key {OTHER_KEY}", AuthErrorCode.NOT_FOUND, id="unknown key"),
    # Accepted; the scheme ignores case, like cobalt's toLowerCase().
    pytest.param(VALID_HEADER, None, id="valid"),
    pytest.param(f"api-key {KEY}", None, id="lowercase scheme"),
    pytest.param(f"API-KEY {KEY}", None, id="uppercase scheme"),
    pytest.param(f"aPi-KeY {KEY}", None, id="mixed-case scheme"),
]


@pytest.mark.parametrize(("header", "expected"), HEADER_CASES)
def test_authorize_header(header: str | None, expected: AuthErrorCode | None) -> None:
    result = authorize(
        header, client_ip="1.2.3.4", user_agent="test-agent", keys=PLAIN_KEYS
    )
    if expected is None:
        assert result is PLAIN_KEY
    else:
        assert result == expected


def test_authorize_with_no_keys_loaded() -> None:
    result = authorize(VALID_HEADER, client_ip="1.2.3.4", user_agent=None, keys={})
    assert result == AuthErrorCode.NOT_FOUND


def test_authorize_returns_the_matching_key_only() -> None:
    restricted = ApiKey(key=OTHER_KEY, networks=(), user_agents=())
    keys = {KEY: PLAIN_KEY, OTHER_KEY: restricted}

    # The other key's restrictions don't apply to this one.
    result = authorize(VALID_HEADER, client_ip="1.2.3.4", user_agent=None, keys=keys)
    assert result is PLAIN_KEY


def test_unrestricted_key_ignores_ip_and_user_agent() -> None:
    # No networks and no user_agents: an unparseable IP or a missing User-Agent is fine.
    for client_ip in (None, "testclient", ""):
        result = authorize(
            VALID_HEADER, client_ip=client_ip, user_agent=None, keys=PLAIN_KEYS
        )
        assert result is PLAIN_KEY


# --- authorize: allowed IPs --------------------------------------------------------
#
# security/api-keys.js:208-226. ips may hold single addresses (stored as /32 or /128)
# or CIDR ranges; an address only matches a network of its own version.

IP_KEY = ApiKey(
    key=KEY,
    networks=(
        ipaddress.ip_network("10.0.0.0/8"),
        ipaddress.ip_network("203.0.113.7/32"),
        ipaddress.ip_network("2001:db8::/32"),
    ),
)
IP_KEYS = {KEY: IP_KEY}

# (client ip, expected error; None means the key is accepted)
IP_CASES = [
    # Not an address at all.
    pytest.param(None, AuthErrorCode.INVALID_IP, id="no client"),
    pytest.param("testclient", AuthErrorCode.INVALID_IP, id="TestClient host"),
    pytest.param("", AuthErrorCode.INVALID_IP, id="empty"),
    pytest.param("1.2.3", AuthErrorCode.INVALID_IP, id="three octets"),
    pytest.param("10.0.0.256", AuthErrorCode.INVALID_IP, id="octet too big"),
    # IPv4.
    pytest.param("10.1.2.3", None, id="inside /8"),
    pytest.param("10.255.255.255", None, id="last address of /8"),
    pytest.param("11.0.0.1", AuthErrorCode.IP_NOT_ALLOWED, id="outside /8"),
    pytest.param("203.0.113.7", None, id="single address"),
    pytest.param("203.0.113.8", AuthErrorCode.IP_NOT_ALLOWED, id="next to single"),
    # IPv4-mapped IPv6 is unmapped first, like group_ip.
    pytest.param("::ffff:10.1.2.3", None, id="mapped, inside"),
    pytest.param("::ffff:11.0.0.1", AuthErrorCode.IP_NOT_ALLOWED, id="mapped, outside"),
    # IPv6.
    pytest.param("2001:db8::1", None, id="inside /32"),
    pytest.param("2001:DB8:ffff::1", None, id="inside /32, uppercase"),
    pytest.param("2001:db9::1", AuthErrorCode.IP_NOT_ALLOWED, id="outside /32"),
    pytest.param("::1", AuthErrorCode.IP_NOT_ALLOWED, id="ipv6 loopback"),
]


@pytest.mark.parametrize(("client_ip", "expected"), IP_CASES)
def test_authorize_ip(client_ip: str | None, expected: AuthErrorCode | None) -> None:
    result = authorize(VALID_HEADER, client_ip=client_ip, user_agent=None, keys=IP_KEYS)
    if expected is None:
        assert result is IP_KEY
    else:
        assert result == expected


def test_ipv6_client_never_matches_ipv4_network() -> None:
    # cobalt compares addr.kind() first; Python's `in` answers False without raising.
    api_key = ApiKey(key=KEY, networks=(ipaddress.ip_network("0.0.0.0/0"),))
    result = authorize(
        VALID_HEADER, client_ip="2001:db8::1", user_agent=None, keys={KEY: api_key}
    )
    assert result == AuthErrorCode.IP_NOT_ALLOWED


def test_empty_network_list_allows_no_ip() -> None:
    # In JS `[]` is truthy, so cobalt checks an empty list and nothing matches.
    # In Python `()` is falsy: the check must be `is not None`, not truthiness.
    api_key = ApiKey(key=KEY, networks=())
    result = authorize(
        VALID_HEADER, client_ip="10.1.2.3", user_agent=None, keys={KEY: api_key}
    )
    assert result == AuthErrorCode.IP_NOT_ALLOWED


def test_empty_network_list_still_parses_the_ip_first() -> None:
    api_key = ApiKey(key=KEY, networks=())
    result = authorize(
        VALID_HEADER, client_ip="testclient", user_agent=None, keys={KEY: api_key}
    )
    assert result == AuthErrorCode.INVALID_IP


# --- authorize: allowed User-Agents ------------------------------------------------
#
# security/api-keys.js:228-233. A missing User-Agent is tested as "" (cobalt tests the
# string "undefined"; see ADR 0003).

UA_KEY = ApiKey(
    key=KEY,
    user_agents=(wildcard_pattern("Mozilla/5.0 *"), wildcard_pattern("my-bot/1.0")),
)
UA_KEYS = {KEY: UA_KEY}

# (user agent, expected error; None means the key is accepted)
UA_CASES = [
    pytest.param("Mozilla/5.0 (X11; Linux x86_64)", None, id="first pattern"),
    pytest.param("Mozilla/5.0 ", None, id="star matches empty rest"),
    pytest.param("my-bot/1.0", None, id="second pattern, exact"),
    pytest.param("Mozilla/5.0", AuthErrorCode.UA_NOT_ALLOWED, id="missing the space"),
    pytest.param("mozilla/5.0 x", AuthErrorCode.UA_NOT_ALLOWED, id="case-sensitive"),
    pytest.param("my-bot/1x0", AuthErrorCode.UA_NOT_ALLOWED, id="dot is literal"),
    pytest.param("my-bot/1.0 x", AuthErrorCode.UA_NOT_ALLOWED, id="whole string"),
    pytest.param("xmy-bot/1.0", AuthErrorCode.UA_NOT_ALLOWED, id="prefix text"),
    pytest.param("", AuthErrorCode.UA_NOT_ALLOWED, id="empty"),
    pytest.param(None, AuthErrorCode.UA_NOT_ALLOWED, id="missing"),
    pytest.param("undefined", AuthErrorCode.UA_NOT_ALLOWED, id="the word undefined"),
]


@pytest.mark.parametrize(("user_agent", "expected"), UA_CASES)
def test_authorize_user_agent(
    user_agent: str | None, expected: AuthErrorCode | None
) -> None:
    result = authorize(
        VALID_HEADER, client_ip="1.2.3.4", user_agent=user_agent, keys=UA_KEYS
    )
    if expected is None:
        assert result is UA_KEY
    else:
        assert result == expected


@pytest.mark.parametrize("user_agent", [None, "", "anything"])
def test_star_pattern_allows_any_user_agent(user_agent: str | None) -> None:
    api_key = ApiKey(key=KEY, user_agents=(wildcard_pattern("*"),))
    result = authorize(
        VALID_HEADER, client_ip="1.2.3.4", user_agent=user_agent, keys={KEY: api_key}
    )
    assert result is api_key


def test_empty_user_agent_list_allows_none() -> None:
    api_key = ApiKey(key=KEY, user_agents=())
    result = authorize(
        VALID_HEADER, client_ip="1.2.3.4", user_agent="anything", keys={KEY: api_key}
    )
    assert result == AuthErrorCode.UA_NOT_ALLOWED


# --- authorize: the first failing check wins ---------------------------------------

STRICT_KEY = ApiKey(
    key=KEY,
    networks=(ipaddress.ip_network("10.0.0.0/8"),),
    user_agents=(wildcard_pattern("my-bot/*"),),
)
STRICT_KEYS = {KEY: STRICT_KEY}

# (header, client ip, user agent, expected error; None means accepted)
ORDER_CASES = [
    pytest.param(
        None, "testclient", None, AuthErrorCode.MISSING, id="missing before all"
    ),
    pytest.param(
        f"Api-Key {OTHER_KEY}",
        "testclient",
        None,
        AuthErrorCode.NOT_FOUND,
        id="not found before ip",
    ),
    pytest.param(
        VALID_HEADER,
        "testclient",
        "curl/8",
        AuthErrorCode.INVALID_IP,
        id="invalid ip before user agent",
    ),
    pytest.param(
        VALID_HEADER,
        "11.0.0.1",
        "curl/8",
        AuthErrorCode.IP_NOT_ALLOWED,
        id="ip not allowed before user agent",
    ),
    pytest.param(
        VALID_HEADER,
        "10.0.0.1",
        "curl/8",
        AuthErrorCode.UA_NOT_ALLOWED,
        id="good ip, bad user agent",
    ),
    pytest.param(VALID_HEADER, "10.0.0.1", "my-bot/2", None, id="both allowed"),
]


@pytest.mark.parametrize(("header", "client_ip", "user_agent", "expected"), ORDER_CASES)
def test_authorize_check_order(
    header: str | None,
    client_ip: str | None,
    user_agent: str | None,
    expected: AuthErrorCode | None,
) -> None:
    result = authorize(
        header, client_ip=client_ip, user_agent=user_agent, keys=STRICT_KEYS
    )
    if expected is None:
        assert result is STRICT_KEY
    else:
        assert result == expected


# --- services_for_key: which services a request may use (3d-3) ----------------------
#
# cobalt: getAllowedServices (security/api-keys.js:256-266), passed to
# extract(url, enabledServices = env.enabledServices) (processing/url.js:192).
#
#   if (typeof key !== "string") return;            // anonymous -> the default
#   if (!allowedServices) return;                   // no field -> the default
#   if (allowedServices === "all") return env.allServices;
#   return allowedServices;
#
# "all" is already expanded by parse_key_file, so here it is just a full set.
# A key's set replaces the default; it doesn't narrow it. In JS `[]` is truthy, so
# an empty list stays empty; in Python an empty frozenset is falsy, which is why
# the function must use `is None`.

DEFAULT_SERVICES = frozenset({"twitter", "tiktok"})
EVERY_SERVICE = frozenset({"twitter", "youtube", "streamable", "tiktok"})

# (the key, or None for an anonymous request; expected services)
SERVICES_CASES = [
    pytest.param(None, DEFAULT_SERVICES, id="anonymous gets the default"),
    pytest.param(ApiKey(key=KEY), DEFAULT_SERVICES, id="no field gets the default"),
    pytest.param(
        ApiKey(key=KEY, allowed_services=frozenset({"tiktok"})),
        frozenset({"tiktok"}),
        id="a smaller set",
    ),
    pytest.param(
        ApiKey(key=KEY, allowed_services=frozenset({"youtube"})),
        frozenset({"youtube"}),
        id="a service the default lacks (replaces, not narrows)",
    ),
    pytest.param(
        ApiKey(key=KEY, allowed_services=EVERY_SERVICE),
        EVERY_SERVICE,
        id="all, already expanded",
    ),
    pytest.param(
        ApiKey(key=KEY, allowed_services=frozenset()),
        frozenset(),
        id="an empty set stays empty",
    ),
]


@pytest.mark.parametrize(("api_key", "expected"), SERVICES_CASES)
def test_services_for_key(api_key: ApiKey | None, expected: frozenset[str]) -> None:
    assert services_for_key(api_key, default=DEFAULT_SERVICES) == expected


def test_an_empty_set_is_not_the_default() -> None:
    # The truthiness trap: `allowed_services or default` would return the default.
    locked = ApiKey(key=KEY, allowed_services=frozenset())
    result = services_for_key(locked, default=DEFAULT_SERVICES)
    assert result == frozenset()
    assert result is not DEFAULT_SERVICES


def test_the_default_is_returned_as_it_is() -> None:
    assert services_for_key(None, default=DEFAULT_SERVICES) is DEFAULT_SERVICES
    assert services_for_key(ApiKey(key=KEY), default=DEFAULT_SERVICES) is (
        DEFAULT_SERVICES
    )


def test_the_keys_own_set_is_returned_as_it_is() -> None:
    services = frozenset({"tiktok"})
    api_key = ApiKey(key=KEY, allowed_services=services)
    assert services_for_key(api_key, default=DEFAULT_SERVICES) is services


def test_an_empty_default_is_kept_for_an_anonymous_request() -> None:
    # Every service disabled on the instance: nothing for the public.
    assert services_for_key(None, default=frozenset()) == frozenset()


def test_other_key_fields_do_not_change_the_services() -> None:
    api_key = ApiKey(
        key=KEY,
        name="me",
        limit="unlimited",
        networks=(),
        user_agents=(),
    )
    assert services_for_key(api_key, default=DEFAULT_SERVICES) == DEFAULT_SERVICES


def test_default_is_keyword_only() -> None:
    with pytest.raises(TypeError):
        services_for_key(None, DEFAULT_SERVICES)  # type: ignore[call-arg]
