"""Integration tests: real client, real extractor, real recorded syndication answers.

4b-2: the media list. 4c: the ExtractResult. 5b: the picker result.

Recorded on 2026-12-03 from
https://cdn.syndication.twimg.com/tweet-result?id=<id>&token=<token> with
cobalt's User-Agent. Stored as received: the answers hold only public tweet
data. The ids are cobalt's own test links (api/src/util/tests/twitter.json):

    syndication-1697304622749086011.json   "regular video"
    syndication-1815960083475423235.json   "post with 1 image"
    syndication-1897839691212202479.json   "gif"
    syndication-1807756010712428565.json   "mixed media (image + gif)"
    syndication-1604617643973124097.json   "post with no media content"
    syndication-9487653.html               "inexistent post" (a 404 HTML page)

To re-record, request the URL above (the token comes from _syndication_token)
and save the body as it is. Most expected values are read from the fixtures;
the pinned ones (bitrates, types) say what the recording looked like.
"""

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import (
    ExtractOptions,
    ExtractResult,
    MediaItem,
)
from social_downloader.extractors.twitter import (
    SYNDICATION_URL,
    TOKEN_URL,
    TwitterExtractor,
    _Media,
    _syndication_token,
)
from social_downloader.infra.http import create_http_client

FIXTURES = Path(__file__).parent / "fixtures" / "twitter"

VIDEO_ID = "1697304622749086011"
PHOTO_ID = "1815960083475423235"
GIF_ID = "1897839691212202479"
MIXED_ID = "1807756010712428565"
NO_MEDIA_ID = "1604617643973124097"
MISSING_ID = "9487653"


def _body(tweet_id: str) -> bytes:
    if tweet_id == MISSING_ID:
        return (FIXTURES / f"syndication-{tweet_id}.html").read_bytes()
    return (FIXTURES / f"syndication-{tweet_id}.json").read_bytes()


def _recorded(tweet_id: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(_body(tweet_id))
    return data


def _answer(tweet_id: str) -> httpx.Response:
    if tweet_id == MISSING_ID:
        return httpx.Response(
            404, content=_body(tweet_id), headers={"content-type": "text/html"}
        )
    return httpx.Response(
        200,
        content=_body(tweet_id),
        headers={"content-type": "application/json; charset=utf-8"},
    )


def _syndication(tweet_id: str) -> list[_Media] | None:
    async def scenario() -> list[_Media] | None:
        with respx.mock(assert_all_called=True) as router:
            route = router.get(SYNDICATION_URL).mock(return_value=_answer(tweet_id))
            async with create_http_client() as client:
                media = await TwitterExtractor(client)._syndication_media(tweet_id)
            params = route.calls.last.request.url.params
            assert params["id"] == tweet_id
            assert params["token"] == _syndication_token(tweet_id)
            return media

    return asyncio.run(scenario())


# --- The recordings themselves --------------------------------------------------
#
# If Twitter changes the shape, these fail first and say what changed.


def test_recorded_no_media_tweet_has_a_card_instead() -> None:
    data = _recorded(NO_MEDIA_ID)
    assert "mediaDetails" not in data
    assert "card" in data


def test_recorded_missing_tweet_is_an_html_page() -> None:
    assert _body(MISSING_ID).lstrip().startswith(b"<!DOCTYPE html>")


# --- _syndication_media on the recordings (4b-2) --------------------------------


def test_recorded_video() -> None:
    media = _syndication(VIDEO_ID)
    assert media is not None
    assert len(media) == 1
    video = media[0]
    assert video.type == "video"

    recorded = _recorded(VIDEO_ID)["mediaDetails"][0]
    assert video.media_url_https == recorded["media_url_https"]
    assert video.video_info is not None
    variants = video.video_info.variants
    assert [v.url for v in variants] == [
        v["url"] for v in recorded["video_info"]["variants"]
    ]
    assert [v.content_type for v in variants] == [
        "application/x-mpegURL",
        "video/mp4",
        "video/mp4",
        "video/mp4",
    ]
    # the HLS playlist has no bitrate
    assert [v.bitrate for v in variants] == [None, 432000, 832000, 1280000]


def test_recorded_video_urls_carry_the_tag_param() -> None:
    # What 4c's stripVideoURL (cobalt twitter.js:47-53) removes.
    media = _syndication(VIDEO_ID)
    assert media is not None
    assert media[0].video_info is not None
    mp4_urls = [
        v.url for v in media[0].video_info.variants if v.content_type == "video/mp4"
    ]
    assert mp4_urls
    assert all("?tag=" in url for url in mp4_urls)


def test_recorded_photo() -> None:
    media = _syndication(PHOTO_ID)
    assert media is not None
    assert len(media) == 1
    photo = media[0]
    assert photo.type == "photo"
    assert photo.video_info is None
    recorded = _recorded(PHOTO_ID)["mediaDetails"][0]
    assert photo.media_url_https == recorded["media_url_https"]
    assert photo.media_url_https.startswith("https://pbs.twimg.com/media/")


def test_recorded_gif() -> None:
    media = _syndication(GIF_ID)
    assert media is not None
    assert len(media) == 1
    gif = media[0]
    assert gif.type == "animated_gif"
    assert gif.video_info is not None
    # a GIF is one silent mp4, and Twitter reports its bitrate as 0
    assert [(v.content_type, v.bitrate) for v in gif.video_info.variants] == [
        ("video/mp4", 0)
    ]
    recorded = _recorded(GIF_ID)["mediaDetails"][0]
    assert (
        gif.video_info.variants[0].url == recorded["video_info"]["variants"][0]["url"]
    )


def test_recorded_mixed_keeps_the_order() -> None:
    # The order matters: /video/<n> in a link picks the n-th item (4c).
    media = _syndication(MIXED_ID)
    assert media is not None
    assert [m.type for m in media] == ["video", "photo", "animated_gif", "animated_gif"]


def test_recorded_no_media_tweet_gives_none() -> None:
    assert _syndication(NO_MEDIA_ID) is None


def test_recorded_missing_tweet_gives_none() -> None:
    assert _syndication(MISSING_ID) is None


# --- extract on the recordings (4b-2) -------------------------------------------


def _extract(tweet_id: str, index: str | None = None) -> ExtractResult | ExtractError:
    params = {"id": tweet_id} if index is None else {"id": tweet_id, "index": index}

    async def scenario() -> ExtractResult | ExtractError:
        with respx.mock(assert_all_called=True) as router:
            router.post(TOKEN_URL).mock(
                return_value=httpx.Response(200, json={"guest_token": "1"})
            )
            router.get(SYNDICATION_URL).mock(return_value=_answer(tweet_id))
            async with create_http_client() as client:
                options = ExtractOptions(
                    quality="1080",
                    is_audio_only=False,
                    full_audio=False,
                    allow_h265=False,
                    subtitle_lang=None,
                )
                return await TwitterExtractor(client).extract(params, options)

    return asyncio.run(scenario())


def test_extract_recorded_no_media_tweet() -> None:
    # cobalt's test expects error 400 for "post with no media content"
    assert _extract(NO_MEDIA_ID) == ExtractError(ErrorCode.FETCH_EMPTY)


def test_extract_recorded_missing_tweet() -> None:
    # cobalt's test expects error 400 for "inexistent post"
    assert _extract(MISSING_ID) == ExtractError(ErrorCode.FETCH_EMPTY)


# --- extract on the recordings (4c) ---------------------------------------------


def _variant_urls(tweet_id: str, item: int = 0) -> dict[int, str]:
    """bitrate -> url of the recorded mp4 variants of one media item."""
    variants = _recorded(tweet_id)["mediaDetails"][item]["video_info"]["variants"]
    return {
        v["bitrate"]: v["url"] for v in variants if v["content_type"] == "video/mp4"
    }


def test_extract_recorded_video() -> None:
    recorded = _variant_urls(VIDEO_ID)[1280000]  # the highest of 432k, 832k, 1280k
    assert recorded.endswith("/vid/720x720/KyQlZA9zaf0kqY9Z.mp4?tag=14")
    assert _extract(VIDEO_ID) == ExtractResult(
        url=recorded.removesuffix("?tag=14"),
        filename=f"twitter_{VIDEO_ID}.mp4",
        audio_filename=f"twitter_{VIDEO_ID}_audio",
    )


def test_extract_recorded_photo() -> None:
    recorded = _recorded(PHOTO_ID)["mediaDetails"][0]["media_url_https"]
    assert recorded.endswith(".jpg")
    assert _extract(PHOTO_ID) == ExtractResult(
        url=f"{recorded}?name=4096x4096",
        filename=f"twitter_{PHOTO_ID}.jpg",
        audio_filename=f"twitter_{PHOTO_ID}_audio",
        is_photo=True,
    )


def test_extract_recorded_gif() -> None:
    recorded = _variant_urls(GIF_ID)[0]
    assert "?" not in recorded  # GIF urls carry no tag
    assert _extract(GIF_ID) == ExtractResult(
        url=recorded,
        filename=f"twitter_{GIF_ID}.mp4",
        audio_filename=f"twitter_{GIF_ID}_audio",
        is_gif=True,
    )


def test_extract_recorded_mixed_is_a_picker() -> None:
    # cobalt's test "mixed media (image + gif)" expects a picker.
    video = _variant_urls(MIXED_ID, 0)[950000]  # the higher of 632k, 950k
    photo = _recorded(MIXED_ID)["mediaDetails"][1]["media_url_https"]
    first_gif = _variant_urls(MIXED_ID, 2)[0]
    second_gif = _variant_urls(MIXED_ID, 3)[0]
    details = _recorded(MIXED_ID)["mediaDetails"]
    thumbs = [d["media_url_https"] for d in details]
    assert _extract(MIXED_ID) == ExtractResult(
        url="",
        filename=f"twitter_{MIXED_ID}",
        audio_filename=f"twitter_{MIXED_ID}_audio",
        items=(
            MediaItem(type="video", url=video.removesuffix("?tag=16"), thumb=thumbs[0]),
            MediaItem(type="photo", url=f"{photo}?name=4096x4096"),
            MediaItem(type="gif", url=first_gif, thumb=thumbs[2]),
            MediaItem(type="gif", url=second_gif, thumb=thumbs[3]),
        ),
    )


def test_extract_recorded_mixed_pinned_urls() -> None:
    # What the recording looked like, so a re-recording that changes it shows up.
    result = _extract(MIXED_ID)
    assert isinstance(result, ExtractResult)
    assert [item.url for item in result.items] == [
        # the 950000 bps variant, its ?tag=16 stripped
        "https://video.twimg.com/amplify_video/1807755992496496640/vid/avc1/484x588/"
        "U43qK2mXwgYZZph5.mp4",
        "https://pbs.twimg.com/media/GRZwf0tXUAA2jaZ.jpg?name=4096x4096",
        "https://video.twimg.com/tweet_video/GRZwf1WaYAAI8HK.mp4",
        "https://video.twimg.com/tweet_video/GRZwf1YawAAcGwJ.mp4",
    ]


def test_extract_recorded_mixed_out_of_range_index_is_a_picker() -> None:
    result = _extract(MIXED_ID, index="9")
    assert isinstance(result, ExtractResult)
    assert [item.type for item in result.items] == ["video", "photo", "gif", "gif"]


def test_extract_recorded_mixed_index_1_is_the_video() -> None:
    recorded = _variant_urls(MIXED_ID, 0)[950000]  # the higher of 632k, 950k
    result = _extract(MIXED_ID, index="1")
    assert isinstance(result, ExtractResult)
    assert result.url == recorded.removesuffix("?tag=16")
    assert not result.is_gif
    assert not result.is_photo


def test_extract_recorded_mixed_index_2_is_the_photo() -> None:
    recorded = _recorded(MIXED_ID)["mediaDetails"][1]["media_url_https"]
    result = _extract(MIXED_ID, index="2")
    assert isinstance(result, ExtractResult)
    assert result.is_photo
    assert result.url == f"{recorded}?name=4096x4096"


@pytest.mark.parametrize("index", ["3", "4"])
def test_extract_recorded_mixed_gifs(index: str) -> None:
    recorded = _variant_urls(MIXED_ID, int(index) - 1)[0]
    result = _extract(MIXED_ID, index=index)
    assert isinstance(result, ExtractResult)
    assert result.is_gif
    assert result.url == recorded


def test_extract_recorded_mixed_gifs_are_different_files() -> None:
    third = _extract(MIXED_ID, index="3")
    fourth = _extract(MIXED_ID, index="4")
    assert isinstance(third, ExtractResult)
    assert isinstance(fourth, ExtractResult)
    assert third.url != fourth.url
