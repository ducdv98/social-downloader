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
    pytest.param(
        "https://ok.ru/video/123456789",
        "ok",
        {"id": "123456789"},
        id="ok video",
    ),
    pytest.param(
        "https://www.bilibili.com/video/BV1xx411c7mD?p=2&spm=1",
        "bilibili",
        {"comId": "BV1xx411c7mD", "partId": "2"},
        id="bilibili part, other query dropped",
    ),
    pytest.param(
        "https://www.bilibili.com/video/BV1xx411c7mD",
        "bilibili",
        {"comId": "BV1xx411c7mD"},
        id="bilibili video",
    ),
    pytest.param(
        "https://b23.tv/abcDEF",
        "bilibili",
        {"comShortLink": "abcDEF"},
        id="b23.tv short link",
    ),
    pytest.param(
        "https://www.bilibili.tv/en/video/4789",
        "bilibili",
        {"lang": "en", "tvId": "4789"},
        id="bilibili.tv with language",
    ),
    pytest.param(
        "https://www.bilibili.tv/video/4789",
        "bilibili",
        {"tvId": "4789"},
        id="bilibili.tv",
    ),
    pytest.param(
        "https://clips.twitch.tv/SomeClip-abc",
        "twitch",
        {"channel": "_", "clip": "SomeClip-abc"},
        id="clips.twitch.tv alias",
    ),
    pytest.param(
        "https://www.twitch.tv/streamer/clip/SomeClip-abc?filter=clips",
        "twitch",
        {"channel": "streamer", "clip": "SomeClip-abc"},
        id="twitch.tv clip",
    ),
    pytest.param(
        "https://www.loom.com/share/" + "a" * 32,
        "loom",
        {"id": "a" * 32},
        id="loom share",
    ),
    pytest.param(
        "https://www.loom.com/share/some-title-" + "b" * 32,
        "loom",
        {"id": "b" * 32},
        id="loom share with a title in front of the id",
    ),
    pytest.param(
        "https://www.snapchat.com/spotlight/W7_abc",
        "snapchat",
        {"spotlightId": "W7_abc"},
        id="snapchat spotlight",
    ),
    pytest.param(
        "https://www.snapchat.com/add/bob/story1",
        "snapchat",
        {"username": "bob", "storyId": "story1"},
        id="snapchat story",
    ),
    pytest.param(
        "https://t.snapchat.com/AbCd",
        "snapchat",
        {"shortLink": "AbCd"},
        id="snapchat short link",
    ),
    pytest.param(
        "https://www.reddit.com/r/Funny/comments/abc123/some_title/",
        "reddit",
        {"sub": "Funny", "id": "abc123", "title": "some_title"},
        id="reddit post with title",
    ),
    pytest.param(
        "https://old.reddit.com/comments/abc123",
        "reddit",
        {"id": "abc123"},
        id="reddit bare id on a subdomain",
    ),
    pytest.param(
        "https://www.reddit.com/user/bob/comments/abc123",
        "reddit",
        {"user": "bob", "id": "abc123"},
        id="reddit user post",
    ),
    pytest.param(
        "https://www.reddit.com/r/Funny/s/ShAre1",
        "reddit",
        {"sub": "Funny", "shareId": "ShAre1"},
        id="reddit share link",
    ),
    pytest.param(
        "https://v.redd.it/abc123",
        "reddit",
        {"shortId": "abc123"},
        id="v.redd.it alias",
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
