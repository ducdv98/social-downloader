"""URL pipeline rows for the Phase 11 services (patterns, aliases, testers)."""

import pytest

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.url import Extracted, extract, normalize_url

# (raw url, service, params)
OK_CASES = [
    pytest.param(
        "https://www.pinterest.com/pin/123456/",
        "pinterest",
        {"id": "123456"},
        id="pinterest pin",
    ),
    pytest.param(
        "https://pinterest.fr/pin/some-title--123/",
        "pinterest",
        {"id": "some-title--123"},
        id="pinterest other tld, name--id",
    ),
    pytest.param(
        "https://pin.it/abc123",
        "pinterest",
        {"shortLink": "abc123"},
        id="pin.it short link",
    ),
    pytest.param(
        "https://newgrounds.com/portal/view/59593",
        "newgrounds",
        {"id": "59593"},
        id="newgrounds movie",
    ),
    pytest.param(
        "https://www.newgrounds.com/audio/listen/709919",
        "newgrounds",
        {"audioId": "709919"},
        id="newgrounds audio",
    ),
    pytest.param(
        "https://www.tumblr.com/post/7777",
        "tumblr",
        {"id": "7777", "subdomain": "www"},
        id="tumblr post/:id",
    ),
    pytest.param(
        "https://www.tumblr.com/bob/7777",
        "tumblr",
        {"user": "bob", "id": "7777", "subdomain": "www"},
        id="tumblr :user/:id",
    ),
    pytest.param(
        "https://bob.tumblr.com/post/7777",
        "tumblr",
        {"id": "7777", "subdomain": "bob"},
        id="tumblr blog subdomain",
    ),
]


@pytest.mark.parametrize(("url", "service", "params"), OK_CASES)
def test_extract(url: str, service: str, params: dict[str, str]) -> None:
    assert extract(normalize_url(url)) == Extracted(service, params)


def test_pin_it_with_a_trailing_slash_is_not_aliased() -> None:
    # Like cobalt, which only aliases pin.it/<code> with exactly two path parts.
    assert extract(normalize_url("https://pin.it/abc/")) == ExtractError(
        ErrorCode.LINK_INVALID
    )


def test_testers_reject_long_ids() -> None:
    assert extract(normalize_url("https://newgrounds.com/portal/view/" + "1" * 13)) == (
        ExtractError(ErrorCode.LINK_UNSUPPORTED, {"service": "newgrounds"})
    )
    assert extract(normalize_url("https://tumblr.com/post/" + "1" * 21)) == (
        ExtractError(ErrorCode.LINK_UNSUPPORTED, {"service": "tumblr"})
    )
