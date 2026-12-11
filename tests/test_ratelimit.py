import re
from dataclasses import FrozenInstanceError

import pytest

from social_downloader.domain.ratelimit import (
    IPV6_PREFIX,
    RATELIMIT_MAX,
    RATELIMIT_WINDOW_SECONDS,
    SESSION_RATELIMIT_MAX,
    SESSION_RATELIMIT_WINDOW_SECONDS,
    TUNNEL_RATELIMIT_MAX,
    TUNNEL_RATELIMIT_WINDOW_SECONDS,
    Hit,
    RateLimitDecision,
    decide,
    group_ip,
    rate_key,
)

# --- group_ip: who counts as one client --------------------------------------------
#
# cobalt's getIP (processing/request.js:129-140) strips "::ffff:", keeps an IPv4
# address whole and zeroes an IPv6 address after its first 56 bits, so a whole home
# network (one /56 from the provider) shares one limit.


def test_ipv6_prefix_matches_cobalt() -> None:
    assert IPV6_PREFIX == 56


def test_default_limits_match_cobalt() -> None:
    # core/env.js lines 75-79. The Settings defaults read these (Phase 7, item 2c).
    assert RATELIMIT_WINDOW_SECONDS == 60
    assert RATELIMIT_MAX == 20
    assert TUNNEL_RATELIMIT_WINDOW_SECONDS == 60
    assert TUNNEL_RATELIMIT_MAX == 40


def test_session_limits_match_cobalt() -> None:
    # core/env.js lines 81-87: SESSION_RATELIMIT_WINDOW 60, SESSION_RATELIMIT_MAX 10.
    # Read by the Settings defaults (Phase 7, item 4b).
    assert SESSION_RATELIMIT_WINDOW_SECONDS == 60
    assert SESSION_RATELIMIT_MAX == 10


# (raw client address, expected group)
GROUP_CASES = [
    # IPv4: kept whole.
    pytest.param("1.2.3.4", "1.2.3.4", id="ipv4"),
    pytest.param("255.255.255.255", "255.255.255.255", id="ipv4 broadcast"),
    pytest.param("127.0.0.1", "127.0.0.1", id="ipv4 loopback"),
    # IPv4 written as IPv6 ("IPv4-mapped"): becomes plain IPv4, like cobalt's
    # replace(/^::ffff:/, '').
    pytest.param("::ffff:1.2.3.4", "1.2.3.4", id="ipv4-mapped"),
    pytest.param("::FFFF:1.2.3.4", "1.2.3.4", id="ipv4-mapped upper case"),
    pytest.param("::ffff:102:304", "1.2.3.4", id="ipv4-mapped in hex form"),
    # IPv6: everything after the first 56 bits (14 hex digits) is zeroed.
    pytest.param(
        "2001:db8:abcd:12ff:1:2:3:4", "2001:db8:abcd:1200::", id="ipv6 host bits"
    ),
    pytest.param("2001:db8:abcd:1200::", "2001:db8:abcd:1200::", id="ipv6 already"),
    pytest.param("2001:db8:abcd:12ab::1", "2001:db8:abcd:1200::", id="same /56"),
    pytest.param("2001:db8:abcd:1300::1", "2001:db8:abcd:1300::", id="next /56"),
    pytest.param("2001:DB8::1", "2001:db8::", id="ipv6 upper case -> lower case"),
    pytest.param(
        "2001:0db8:0000:0000:0000:0000:0000:0001", "2001:db8::", id="ipv6 long form"
    ),
    pytest.param("::1", "::", id="ipv6 loopback"),
    pytest.param("::", "::", id="ipv6 unspecified"),
    pytest.param("fe80::1%eth0", "fe80::", id="ipv6 zone id is dropped"),
    # "IPv4-compatible" (::1.2.3.4) is an old IPv6 form, not ::ffff:, so cobalt's
    # regex does not strip it and it is grouped like any IPv6 address.
    pytest.param("::1.2.3.4", "::", id="ipv4-compatible is plain ipv6"),
]


@pytest.mark.parametrize(("ip", "expected"), GROUP_CASES)
def test_group_ip(ip: str, expected: str) -> None:
    assert group_ip(ip) == expected


def test_addresses_in_one_slash_56_share_a_group() -> None:
    first = group_ip("2001:db8:abcd:1200::1")
    last = group_ip("2001:db8:abcd:12ff:ffff:ffff:ffff:ffff")
    assert first == last == "2001:db8:abcd:1200::"


def test_neighbouring_slash_56_blocks_are_different_groups() -> None:
    assert group_ip("2001:db8:abcd:12ff::1") != group_ip("2001:db8:abcd:1300::1")


INVALID_IPS = [
    pytest.param("testclient", id="TestClient's host"),
    pytest.param("localhost", id="hostname"),
    pytest.param("", id="empty"),
    pytest.param(" 1.2.3.4", id="leading space"),
    pytest.param("1.2.3.4 ", id="trailing space"),
    pytest.param("01.2.3.4", id="ipv4 leading zero"),
    pytest.param("1.2.3", id="ipv4 three parts"),
    pytest.param("256.1.1.1", id="ipv4 part over 255"),
    pytest.param("1.2.3.4/32", id="a network, not an address"),
    pytest.param("2001:db8::g", id="ipv6 bad hex digit"),
    pytest.param("2001:db8::1::2", id="ipv6 two double colons"),
    pytest.param("[2001:db8::1]", id="ipv6 in brackets"),
]


@pytest.mark.parametrize("ip", INVALID_IPS)
def test_group_ip_returns_none_for_non_addresses(ip: str) -> None:
    assert group_ip(ip) is None


# (prefix, expected group of 2001:db8:abcd:12ff:1:2:3:4)
PREFIX_CASES = [
    pytest.param(32, "2001:db8::", id="/32 (cobalt's session JWT prefix)"),
    pytest.param(48, "2001:db8:abcd::", id="/48"),
    pytest.param(56, "2001:db8:abcd:1200::", id="/56"),
    pytest.param(64, "2001:db8:abcd:12ff::", id="/64"),
    pytest.param(128, "2001:db8:abcd:12ff:1:2:3:4", id="/128 keeps everything"),
    pytest.param(0, "::", id="/0 zeroes everything"),
]


@pytest.mark.parametrize(("prefix", "expected"), PREFIX_CASES)
def test_group_ip_with_another_prefix(prefix: int, expected: str) -> None:
    assert group_ip("2001:db8:abcd:12ff:1:2:3:4", ipv6_prefix=prefix) == expected


def test_prefix_does_not_change_ipv4() -> None:
    assert group_ip("1.2.3.4", ipv6_prefix=8) == "1.2.3.4"
    assert group_ip("::ffff:1.2.3.4", ipv6_prefix=8) == "1.2.3.4"


def test_ipv6_prefix_is_keyword_only() -> None:
    # mypy checks the "type: ignore" too: if the parameter stops being keyword-only,
    # the ignore becomes unused and mypy --strict reports it.
    with pytest.raises(TypeError):
        group_ip("::1", 64)  # type: ignore[call-arg]


# --- rate_key: the stored key never contains the IP ----------------------------------

SALT = b"s" * 64


def test_rate_key_matches_cobalt() -> None:
    # Computed with node, the same way as cobalt's keyGenerator:
    #   createHmac('sha256', Buffer.alloc(64, 0x73)).update('1.2.3.4')
    #     .digest().toString('base64url')
    assert (
        rate_key("1.2.3.4", salt=SALT) == "wae8xP7B_rA8kGHqn1K_l1zgj39OmJn4zW73nGHK9Zk"
    )
    assert (
        rate_key("2001:db8:abcd:1200::", salt=SALT)
        == "y_9aFKqlaeP1IJHLB7jjPt2qtrV2JPcAMcXxNPnCjnQ"
    )


@pytest.mark.parametrize(
    "group",
    [
        pytest.param("1.2.3.4", id="ipv4"),
        pytest.param("2001:db8:abcd:1200::", id="ipv6"),
        pytest.param("x", id="one character"),
    ],
)
def test_rate_key_is_43_base64url_characters_without_padding(group: str) -> None:
    # 32 bytes of SHA-256 -> 44 base64 characters with one "=", 43 without it.
    key = rate_key(group, salt=SALT)
    assert len(key) == 43
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", key) is not None


def test_rate_key_is_deterministic() -> None:
    assert rate_key("1.2.3.4", salt=SALT) == rate_key("1.2.3.4", salt=SALT)


def test_different_groups_give_different_keys() -> None:
    assert rate_key("1.2.3.4", salt=SALT) != rate_key("1.2.3.5", salt=SALT)


def test_different_salts_give_different_keys() -> None:
    assert rate_key("1.2.3.4", salt=SALT) != rate_key("1.2.3.4", salt=b"t" * 64)


def test_rate_key_does_not_contain_the_ip() -> None:
    assert "1.2.3.4" not in rate_key("1.2.3.4", salt=SALT)


def test_empty_salt_raises() -> None:
    # b"" is not None, so a check for None alone lets it through, and HMAC with an
    # empty key gives the same key for every server: anyone could compute it.
    with pytest.raises(ValueError, match="salt"):
        rate_key("1.2.3.4", salt=b"")


def test_salt_is_keyword_only() -> None:
    with pytest.raises(TypeError):
        rate_key("1.2.3.4", SALT)  # type: ignore[call-arg]


# --- Hit and RateLimitDecision ----------------------------------------------------


def test_hit_is_frozen() -> None:
    hit = Hit(count=1, reset_after=60.0)
    with pytest.raises(FrozenInstanceError):
        hit.count = 2  # type: ignore[misc]


def test_decision_is_frozen() -> None:
    decision = RateLimitDecision(allowed=True, limit=20, remaining=19, reset_seconds=60)
    with pytest.raises(FrozenInstanceError):
        decision.allowed = False  # type: ignore[misc]


# --- decide: allowed and remaining ------------------------------------------------
#
# express-rate-limit blocks only when totalHits > limit, so hit number 20 of 20 still
# passes, and remaining is Math.max(limit - totalHits, 0).

# (count, limit, expected allowed, expected remaining)
COUNT_CASES = [
    pytest.param(1, 20, True, 19, id="first hit"),
    pytest.param(19, 20, True, 1, id="one before the limit"),
    pytest.param(20, 20, True, 0, id="exactly the limit still passes"),
    pytest.param(21, 20, False, 0, id="one over the limit"),
    pytest.param(100, 20, False, 0, id="far over: remaining never negative"),
    pytest.param(1, 1, True, 0, id="limit 1, first hit"),
    pytest.param(2, 1, False, 0, id="limit 1, second hit"),
    pytest.param(40, 40, True, 0, id="tunnel limit"),
    pytest.param(41, 40, False, 0, id="tunnel limit plus one"),
]


@pytest.mark.parametrize(("count", "limit", "allowed", "remaining"), COUNT_CASES)
def test_decide_allowed_and_remaining(
    count: int, limit: int, allowed: bool, remaining: int
) -> None:
    decision = decide(Hit(count=count, reset_after=30.0), limit=limit)
    assert decision.allowed is allowed
    assert decision.remaining == remaining


def test_decide_copies_the_limit() -> None:
    assert decide(Hit(count=1, reset_after=30.0), limit=20).limit == 20


# --- decide: reset_seconds ---------------------------------------------------------
#
# cobalt's getResetSeconds: Math.max(0, Math.ceil(seconds left)).

# (reset_after, expected reset_seconds)
RESET_CASES = [
    pytest.param(60.0, 60, id="whole window left"),
    pytest.param(59.2, 60, id="rounds up"),
    pytest.param(59.0, 59, id="whole number stays"),
    pytest.param(0.2, 1, id="a fraction left shows as 1"),
    pytest.param(1e-9, 1, id="a tiny fraction left shows as 1"),
    pytest.param(0.0, 0, id="nothing left"),
    pytest.param(-0.5, 0, id="never negative"),
]


@pytest.mark.parametrize(("reset_after", "expected"), RESET_CASES)
def test_decide_reset_seconds(reset_after: float, expected: int) -> None:
    decision = decide(Hit(count=1, reset_after=reset_after), limit=20)
    assert decision.reset_seconds == expected
    assert isinstance(decision.reset_seconds, int)


def test_decide_whole_decision() -> None:
    assert decide(Hit(count=21, reset_after=12.5), limit=20) == RateLimitDecision(
        allowed=False, limit=20, remaining=0, reset_seconds=13
    )


def test_limit_is_keyword_only() -> None:
    with pytest.raises(TypeError):
        decide(Hit(count=1, reset_after=1.0), 20)  # type: ignore[call-arg]
