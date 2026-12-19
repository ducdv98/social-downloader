"""URL pipeline rows for the Phase 12 services (patterns, aliases, testers)."""

import pytest

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.url import Extracted, extract, normalize_url

ID32 = "a" * 32

# (raw url, service, params)
OK_CASES = [
    pytest.param(
        f"https://rutube.ru/video/{ID32}/",
        "rutube",
        {"id": ID32},
        id="rutube video",
    ),
    pytest.param(
        f"https://rutube.ru/play/embed/{ID32}",
        "rutube",
        {"id": ID32},
        id="rutube embed",
    ),
    pytest.param(
        f"https://rutube.ru/shorts/{ID32}",
        "rutube",
        {"id": ID32},
        id="rutube shorts",
    ),
    pytest.param(
        f"https://rutube.ru/yappy/{ID32}",
        "rutube",
        {"yappyId": ID32},
        id="rutube yappy",
    ),
    pytest.param(
        f"https://rutube.ru/video/private/{ID32}/?p=secretkey&utm=x",
        "rutube",
        {"id": ID32, "key": "secretkey"},
        id="rutube private with its key, other query dropped",
    ),
    pytest.param(
        f"https://rutube.ru/video/private/{ID32}",
        "rutube",
        {"id": ID32},
        id="rutube private without a key",
    ),
    pytest.param(
        "https://www.dailymotion.com/video/x8abcde",
        "dailymotion",
        {"id": "x8abcde"},
        id="dailymotion video",
    ),
    pytest.param(
        "https://soundcloud.com/artist/some-song",
        "soundcloud",
        {"author": "artist", "song": "some-song"},
        id="soundcloud track",
    ),
    pytest.param(
        "https://m.soundcloud.com/artist/some-song/s-AbC123?si=1",
        "soundcloud",
        {"author": "artist", "song": "some-song", "accessKey": "AbC123"},
        id="soundcloud private track, query dropped",
    ),
    pytest.param(
        "https://on.soundcloud.com/AbCdEf",
        "soundcloud",
        {"shortLink": "AbCdEf"},
        id="soundcloud short link",
    ),
    pytest.param(
        "https://vimeo.com/123456789", "vimeo", {"id": "123456789"}, id="vimeo id"
    ),
    pytest.param(
        "https://player.vimeo.com/video/123456789?h=abc",
        "vimeo",
        {"id": "123456789"},
        id="vimeo player link",
    ),
    pytest.param(
        "https://vimeo.com/123456789/abcdef0123",
        "vimeo",
        {"id": "123456789", "password": "abcdef0123"},
        id="vimeo unlisted hash",
    ),
    pytest.param(
        "https://vimeo.com/channels/staffpicks/123456789",
        "vimeo",
        {"user": "staffpicks", "id": "123456789"},
        id="vimeo channel",
    ),
    pytest.param(
        "https://vimeo.com/groups/g1/videos/123456789",
        "vimeo",
        {"groupId": "g1", "id": "123456789"},
        id="vimeo group",
    ),
    pytest.param(
        "https://vk.com/video-2000_456",
        "vk",
        {"ownerId": "-2000", "videoId": "456"},
        id="vk video with a group owner",
    ),
    pytest.param(
        "https://vk.com/video-2000_456_abcdef",
        "vk",
        {"ownerId": "-2000", "videoId": "456", "accessKey": "abcdef"},
        id="vk video with an access key (cobalt's order never reached this)",
    ),
    pytest.param(
        "https://m.vk.com/clip-2000_456",
        "vk",
        {"ownerId": "-2000", "videoId": "456"},
        id="vk clip on the mobile site",
    ),
    pytest.param(
        "https://vkvideo.ru/video-2000_456",
        "vk",
        {"ownerId": "-2000", "videoId": "456"},
        id="vkvideo.ru is aliased to vk.com",
    ),
    pytest.param(
        "https://vk.ru/video12_34",
        "vk",
        {"ownerId": "12", "videoId": "34"},
        id="vk.ru is aliased to vk.com",
    ),
    pytest.param(
        "https://vk.com/some_page?z=video-2000_456%2Fpl_1",
        "vk",
        {"ownerId": "-2000", "videoId": "456"},
        id="the z parameter holds the real link, its playlist is cut",
    ),
    pytest.param(
        "https://bsky.app/profile/alice.bsky.social/post/3kabc",
        "bsky",
        {"user": "alice.bsky.social", "post": "3kabc"},
        id="bluesky post",
    ),
    pytest.param(
        "https://www.instagram.com/p/Cabc123/?igsh=x",
        "instagram",
        {"postId": "Cabc123"},
        id="instagram post",
    ),
    pytest.param(
        "https://www.instagram.com/reel/Cabc123/",
        "instagram",
        {"postId": "Cabc123"},
        id="instagram reel",
    ),
    pytest.param(
        "https://www.instagram.com/someone/reel/Cabc123/",
        "instagram",
        {"username": "someone", "postId": "Cabc123"},
        id="instagram reel with a username",
    ),
    pytest.param(
        "https://www.instagram.com/stories/someone/3456789/",
        "instagram",
        {"username": "someone", "storyId": "3456789"},
        id="instagram story",
    ),
    pytest.param(
        "https://www.instagram.com/share/reel/AbCdEfGh/",
        "instagram",
        {"shareId": "AbCdEfGh"},
        id="instagram share reel",
    ),
    pytest.param(
        "https://www.instagram.com/share/AbCdEfGh",
        "instagram",
        {"shareId": "AbCdEfGh"},
        id="instagram share",
    ),
    pytest.param(
        "https://ddinstagram.com/p/Cabc123",
        "instagram",
        {"postId": "Cabc123"},
        id="ddinstagram is aliased",
    ),
    pytest.param(
        "https://d.ddinstagram.com/p/Cabc123",
        "instagram",
        {"postId": "Cabc123"},
        id="d.ddinstagram is aliased",
    ),
    pytest.param(
        "https://dai.ly/x8abcde",
        "dailymotion",
        {"id": "x8abcde"},
        id="dai.ly short link",
    ),
]


@pytest.mark.parametrize(("url", "service", "params"), OK_CASES)
def test_phase12_links(url: str, service: str, params: dict[str, str]) -> None:
    assert extract(normalize_url(url)) == Extracted(service, params)


# (raw url, expected error code)
BAD_CASES = [
    pytest.param(
        "https://vk.com/videos-2000_456",
        ErrorCode.LINK_UNSUPPORTED,
        id="vk duplicate-id link is recognised and refused",
    ),
    pytest.param(
        "https://vk.com/clips-2000_456",
        ErrorCode.LINK_UNSUPPORTED,
        id="vk clips duplicate-id link",
    ),
    pytest.param(
        "https://rutube.ru/video/short",
        ErrorCode.LINK_UNSUPPORTED,
        id="rutube id must be 32",
    ),
    pytest.param(
        "https://rutube.com/video/" + ID32, ErrorCode.LINK_INVALID, id="rutube is .ru"
    ),
    pytest.param(
        "https://dailymotion.com/video/" + "x" * 33,
        ErrorCode.LINK_UNSUPPORTED,
        id="dailymotion id too long",
    ),
    pytest.param(
        "https://dailymotion.com/other/x1",
        ErrorCode.LINK_UNSUPPORTED,
        id="dailymotion unknown path",
    ),
]


@pytest.mark.parametrize(("url", "code"), BAD_CASES)
def test_phase12_bad_links(url: str, code: ErrorCode) -> None:
    result = extract(normalize_url(url))
    assert isinstance(result, ExtractError)
    assert result.code == code
