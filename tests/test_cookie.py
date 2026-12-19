from datetime import UTC, datetime

import pytest

from social_downloader.domain.cookie import Cookie, parse_set_cookie

NOW = datetime(2026, 12, 19, tzinfo=UTC)


def test_from_string_splits_on_semicolon_space_and_first_equals() -> None:
    cookie = Cookie.from_string("a=1; b=x=y; c=")
    assert cookie.values() == {"a": "1", "b": "x=y", "c": ""}


def test_round_trip_keeps_order() -> None:
    text = "client_id=1; client_secret=2; refresh_token=3"
    assert str(Cookie.from_string(text)) == text


def test_set_reports_whether_anything_changed() -> None:
    cookie = Cookie.from_string("a=1")
    assert cookie.set("a", "1") is False
    assert cookie.set("a", "2") is True
    assert cookie.set("b", "") is True
    assert cookie.values() == {"a": "2", "b": ""}


def test_unset_drops_names_and_ignores_unknown_ones() -> None:
    cookie = Cookie.from_string("a=1; b=2")
    assert cookie.unset(["a", "zzz"]) is True
    assert cookie.unset(["zzz"]) is False
    assert cookie.values() == {"b": "2"}


def test_repr_does_not_leak_values() -> None:
    assert "secret" not in repr(Cookie({"token": "secret"}))


# (header values, to_set, to_remove)
SET_COOKIE_CASES = [
    pytest.param(["a=1; Path=/; Secure"], {"a": "1"}, [], id="plain"),
    pytest.param(["a=x=y"], {"a": "x=y"}, [], id="equals in the value"),
    pytest.param(
        ["a=1; Expires=Wed, 01 Jan 2031 00:00:00 GMT"], {"a": "1"}, [], id="future"
    ),
    pytest.param(
        ["a=1; Expires=Thu, 01 Jan 1970 00:00:00 GMT"], {}, ["a"], id="expired"
    ),
    pytest.param(["a=1; Max-Age=0"], {}, ["a"], id="max-age zero"),
    pytest.param(["a=1; Max-Age=60"], {"a": "1"}, [], id="max-age positive"),
    pytest.param(["a=1; Expires=garbage"], {"a": "1"}, [], id="bad date is ignored"),
    pytest.param(["novalue", "=x", ""], {}, [], id="not cookies"),
    pytest.param(["a=1", "b=2", "a=3"], {"a": "3", "b": "2"}, [], id="last one wins"),
]


@pytest.mark.parametrize(("headers", "to_set", "to_remove"), SET_COOKIE_CASES)
def test_parse_set_cookie(
    headers: list[str], to_set: dict[str, str], to_remove: list[str]
) -> None:
    assert parse_set_cookie(headers, now=NOW) == (to_set, to_remove)
