import copy
import ipaddress
import re

import pytest

from social_downloader.domain.apikey import (
    ALLOWED_FIELDS,
    ApiKey,
    KeyFileError,
    parse_key_file,
    wildcard_pattern,
)

KEY = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
OTHER_KEY = "11111111-2222-3333-4444-555555555555"

# A fixed set, so these tests don't change when a new extractor is added.
ALL_SERVICES = frozenset({"tiktok", "twitter", "streamable"})


def parse(data: object) -> dict[str, ApiKey]:
    return parse_key_file(data, all_services=ALL_SERVICES)


def parse_one(details: object) -> ApiKey:
    return parse({KEY: details})[KEY]


def assert_rejected(data: object, message: str) -> None:
    # match= searches the message, so `message` may be the start of a longer one.
    with pytest.raises(KeyFileError, match=re.escape(message)):
        parse(data)


# --- constants ---------------------------------------------------------------------
#
# cobalt: ALLOWED_KEYS (security/api-keys.js:18).


def test_allowed_fields_match_cobalt() -> None:
    assert ALLOWED_FIELDS == {"name", "limit", "ips", "userAgents", "allowedServices"}


def test_key_file_error_is_a_value_error() -> None:
    assert issubclass(KeyFileError, ValueError)


# --- the whole file ----------------------------------------------------------------
#
# validateKeys (lines 33-40): the top level must be an object whose keys are
# lowercase UUIDs. In JS an array is an object too; Python accepts only a dict.


@pytest.mark.parametrize(
    "data",
    [
        pytest.param([], id="empty list"),
        pytest.param([{KEY: {}}], id="list holding a valid file"),
        pytest.param(None, id="null"),
        pytest.param("text", id="string"),
        pytest.param(1, id="number"),
        pytest.param(True, id="bool"),
    ],
)
def test_top_level_must_be_an_object(data: object) -> None:
    assert_rejected(data, "input is not an object")


def test_empty_file_gives_no_keys() -> None:
    assert parse({}) == {}


@pytest.mark.parametrize(
    "key",
    [
        pytest.param(KEY.upper(), id="uppercase"),
        pytest.param(f"{{{KEY}}}", id="braces"),
        pytest.param(KEY[:-1], id="one digit short"),
        pytest.param(KEY.replace("-", ""), id="no dashes"),
        pytest.param(f" {KEY}", id="leading space"),
        pytest.param("my-key", id="not a uuid"),
        pytest.param("", id="empty"),
    ],
)
def test_invalid_key(key: str) -> None:
    assert_rejected({key: {}}, "key file contains invalid key(s)")


def test_one_bad_entry_rejects_the_whole_file() -> None:
    # The good key comes first; it must not be returned on its own.
    assert_rejected({KEY: {}, "bad": {}}, "key file contains invalid key(s)")
    assert_rejected({KEY: {}, OTHER_KEY: {"limit": 0}}, "invalid limit")


def test_keys_are_checked_before_details() -> None:
    # cobalt checks every key first (line 38), then every details object (line 42).
    assert_rejected({KEY: None, "bad": {}}, "key file contains invalid key(s)")


# --- a details object --------------------------------------------------------------
#
# Lines 43-50: each value must be an object with only the allowed fields.


@pytest.mark.parametrize(
    "details",
    [
        pytest.param(None, id="null"),
        pytest.param([], id="list"),
        pytest.param("text", id="string"),
        pytest.param(1000, id="number"),
    ],
)
def test_details_must_be_an_object(details: object) -> None:
    assert_rejected({KEY: details}, "some key(s) are incorrectly configured")


@pytest.mark.parametrize(
    "field",
    [
        pytest.param("userAgent", id="typo, singular"),
        pytest.param("limits", id="typo, plural"),
        pytest.param("allowed_services", id="snake case"),
        pytest.param("Limit", id="wrong case"),
        pytest.param("key", id="not a field"),
    ],
)
def test_unexpected_field(field: str) -> None:
    assert_rejected(
        {KEY: {field: 1}}, f"detail object contains unexpected key: {field}"
    )


def test_empty_details_means_no_restriction() -> None:
    assert parse_one({}) == ApiKey(key=KEY)


def test_every_field_at_once() -> None:
    api_key = parse_one(
        {
            "name": "my bot",
            "limit": 1000,
            "ips": ["10.0.0.0/8", "203.0.113.7"],
            "userAgents": ["my-bot/*"],
            "allowedServices": ["tiktok"],
        }
    )
    assert api_key.key == KEY
    assert api_key.name == "my bot"
    assert api_key.limit == 1000
    assert api_key.networks == (
        ipaddress.ip_network("10.0.0.0/8"),
        ipaddress.ip_network("203.0.113.7/32"),
    )
    assert api_key.user_agents is not None
    assert [p.pattern for p in api_key.user_agents] == [
        wildcard_pattern("my-bot/*").pattern
    ]
    assert api_key.allowed_services == frozenset({"tiktok"})


def test_several_keys() -> None:
    keys = parse({KEY: {"limit": 5}, OTHER_KEY: {"limit": "unlimited"}})
    assert set(keys) == {KEY, OTHER_KEY}
    assert keys[KEY] == ApiKey(key=KEY, limit=5)
    assert keys[OTHER_KEY] == ApiKey(key=OTHER_KEY, limit="unlimited")


def test_input_is_not_changed() -> None:
    # cobalt's formatKeys writes Infinity back into the input (line 108); ours must not.
    data = {
        KEY: {
            "limit": "unlimited",
            "ips": ["10.0.0.1/8"],
            "userAgents": ["*"],
            "allowedServices": "all",
        }
    }
    before = copy.deepcopy(data)
    parse(data)
    assert data == before


def test_fields_are_checked_in_order() -> None:
    # name, limit, ips, userAgents, allowedServices: the first bad one is reported.
    assert_rejected(
        {KEY: {"allowedServices": "x", "ips": "x", "limit": 0, "name": 1}},
        "detail object contains invalid name",
    )
    assert_rejected(
        {KEY: {"allowedServices": "x", "ips": "x", "limit": 0}},
        "detail object contains invalid limit",
    )
    assert_rejected(
        {KEY: {"allowedServices": "x", "userAgents": "x", "ips": "x"}},
        "details object contains value for `ips` which is not an array",
    )
    assert_rejected(
        {KEY: {"allowedServices": "x", "userAgents": "x"}},
        "details object contains value for `userAgents` which is not an array",
    )


# --- name --------------------------------------------------------------------------
#
# cobalt allows `name` but never checks or keeps it; we keep it and check it is text.


@pytest.mark.parametrize("name", ["my bot", ""])
def test_valid_name(name: str) -> None:
    assert parse_one({"name": name}).name == name


@pytest.mark.parametrize(
    "name",
    [
        pytest.param(None, id="null"),
        pytest.param(1, id="number"),
        pytest.param(["my bot"], id="list"),
    ],
)
def test_invalid_name(name: object) -> None:
    assert_rejected({KEY: {"name": name}}, "detail object contains invalid name")


# --- limit -------------------------------------------------------------------------
#
# Lines 52-57. cobalt skips falsy values (0, null, "") and accepts any number >= 1,
# 1.5 included. Stricter here (ADR 0003): a present limit must be valid.


@pytest.mark.parametrize(
    "limit",
    [
        pytest.param(1, id="smallest"),
        pytest.param(1000, id="number"),
        pytest.param("unlimited", id="unlimited"),
    ],
)
def test_valid_limit(limit: int | str) -> None:
    assert parse_one({"limit": limit}).limit == limit


@pytest.mark.parametrize(
    "limit",
    [
        pytest.param(0, id="zero, cobalt uses the default"),
        pytest.param(-1, id="negative"),
        pytest.param(1.5, id="fraction, cobalt accepts"),
        pytest.param(1.0, id="float that looks whole"),
        pytest.param(True, id="true, bool is an int subclass"),
        pytest.param(False, id="false"),
        pytest.param(None, id="null, cobalt uses the default"),
        pytest.param("", id="empty string, cobalt uses the default"),
        pytest.param("100", id="number as string"),
        pytest.param("Unlimited", id="unlimited, wrong case"),
        pytest.param([10], id="list"),
    ],
)
def test_invalid_limit(limit: object) -> None:
    assert_rejected({KEY: {"limit": limit}}, "detail object contains invalid limit")


# --- ips ---------------------------------------------------------------------------
#
# Lines 59-70 and 114-123: a single address becomes /32 or /128; a CIDR range is kept.
# ipaddr.js accepts host bits ("10.0.0.1/8"), so we parse with strict=False.

# (entries in the file, expected networks)
VALID_IPS = [
    pytest.param(["203.0.113.7"], ("203.0.113.7/32",), id="single ipv4"),
    pytest.param(["2001:db8::1"], ("2001:db8::1/128",), id="single ipv6"),
    pytest.param(["10.0.0.0/8"], ("10.0.0.0/8",), id="ipv4 range"),
    pytest.param(["2001:db8::/32"], ("2001:db8::/32",), id="ipv6 range"),
    pytest.param(["10.0.0.1/8"], ("10.0.0.0/8",), id="host bits are dropped"),
    pytest.param(["2001:DB8::/32"], ("2001:db8::/32",), id="uppercase ipv6"),
    pytest.param(
        ["10.0.0.0/8", "2001:db8::/32"],
        ("10.0.0.0/8", "2001:db8::/32"),
        id="mixed versions keep their order",
    ),
    pytest.param([], (), id="empty list allows no ip"),
]


@pytest.mark.parametrize(("ips", "expected"), VALID_IPS)
def test_valid_ips(ips: list[str], expected: tuple[str, ...]) -> None:
    networks = parse_one({"ips": ips}).networks
    assert isinstance(networks, tuple)
    assert networks == tuple(ipaddress.ip_network(n) for n in expected)


@pytest.mark.parametrize(
    "ips",
    [
        pytest.param("10.0.0.0/8", id="string, not a list"),
        pytest.param({"10.0.0.0/8": True}, id="object"),
        pytest.param(None, id="null"),
    ],
)
def test_ips_must_be_a_list(ips: object) -> None:
    assert_rejected(
        {KEY: {"ips": ips}},
        "details object contains value for `ips` which is not an array",
    )


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param("10.0.0.300", id="octet too big"),
        pytest.param("10.0.0.0/33", id="prefix too long"),
        pytest.param("2001:db8::/129", id="ipv6 prefix too long"),
        pytest.param("10.1", id="short form, ipaddr.js accepts"),
        pytest.param(" 10.0.0.1", id="leading space"),
        pytest.param("not-an-ip", id="text"),
        pytest.param("", id="empty"),
        pytest.param(167772161, id="number"),
        pytest.param(None, id="null"),
    ],
)
def test_invalid_ip(bad: object) -> None:
    assert_rejected(
        {KEY: {"ips": ["10.0.0.0/8", bad]}},
        f"`ips` in details contains an invalid IP or CIDR range: {bad}",
    )


# --- userAgents --------------------------------------------------------------------
#
# Lines 72-80 and 126-128: each entry becomes a wildcard pattern.


def test_valid_user_agents() -> None:
    patterns = parse_one({"userAgents": ["Mozilla/5.0 *", "my-bot/1.0"]}).user_agents
    assert isinstance(patterns, tuple)
    assert [p.pattern for p in patterns] == [
        wildcard_pattern("Mozilla/5.0 *").pattern,
        wildcard_pattern("my-bot/1.0").pattern,
    ]


def test_user_agent_patterns_work() -> None:
    patterns = parse_one({"userAgents": ["my-bot/*"]}).user_agents
    assert patterns is not None
    assert patterns[0].fullmatch("my-bot/2.1") is not None
    assert patterns[0].fullmatch("curl/8") is None


def test_empty_user_agent_list_allows_none() -> None:
    assert parse_one({"userAgents": []}).user_agents == ()


@pytest.mark.parametrize(
    "user_agents",
    [
        pytest.param("my-bot/*", id="string, not a list"),
        pytest.param(None, id="null"),
        pytest.param({"my-bot/*": True}, id="object"),
    ],
)
def test_user_agents_must_be_a_list(user_agents: object) -> None:
    assert_rejected(
        {KEY: {"userAgents": user_agents}},
        "details object contains value for `userAgents` which is not an array",
    )


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param(1, id="number"),
        pytest.param(None, id="null"),
        pytest.param(["my-bot/*"], id="nested list"),
    ],
)
def test_invalid_user_agent(bad: object) -> None:
    assert_rejected(
        {KEY: {"userAgents": ["ok/*", bad]}},
        f"`userAgents` in details contains an invalid user agent: {bad}",
    )


# --- allowedServices ---------------------------------------------------------------
#
# Lines 82-93 and 130-136. "all" means every service the port knows, enabled or not:
# that is how a key unlocks a service the instance has disabled (core/api.js:248-251).


def test_all_services() -> None:
    assert parse_one({"allowedServices": "all"}).allowed_services == ALL_SERVICES


@pytest.mark.parametrize(
    ("services", "expected"),
    [
        pytest.param(["tiktok"], {"tiktok"}, id="one"),
        pytest.param(["tiktok", "twitter"], {"tiktok", "twitter"}, id="two"),
        pytest.param(["tiktok", "tiktok"], {"tiktok"}, id="duplicates collapse"),
        pytest.param([], set(), id="empty list allows no service"),
    ],
)
def test_service_list(services: list[str], expected: set[str]) -> None:
    allowed = parse_one({"allowedServices": services}).allowed_services
    assert isinstance(allowed, frozenset)
    assert allowed == expected


@pytest.mark.parametrize(
    "services",
    [
        pytest.param("tiktok", id="one service as a string"),
        pytest.param("ALL", id="all, wrong case"),
        pytest.param(None, id="null"),
        pytest.param({"tiktok": True}, id="object"),
        pytest.param(1, id="number"),
    ],
)
def test_services_must_be_a_list_or_all(services: object) -> None:
    assert_rejected(
        {KEY: {"allowedServices": services}},
        "details object contains value for `allowedServices` which is not an array"
        " or `all`",
    )


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param("youtube", id="not ported"),
        pytest.param("TikTok", id="wrong case"),
        pytest.param("", id="empty"),
        pytest.param(1, id="number"),
        pytest.param(None, id="null"),
    ],
)
def test_invalid_service(bad: object) -> None:
    assert_rejected(
        {KEY: {"allowedServices": ["tiktok", bad]}},
        "`allowedServices` in details contains an invalid service",
    )


def test_services_are_checked_against_the_argument() -> None:
    # "streamable" is known here, but not to a smaller instance.
    data = {KEY: {"allowedServices": ["streamable"]}}
    assert parse(data)[KEY].allowed_services == frozenset({"streamable"})
    with pytest.raises(KeyFileError, match="invalid service"):
        parse_key_file(data, all_services=frozenset({"tiktok"}))
