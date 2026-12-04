"""Integration tests: real client, real extractor, real recorded TikTok pages.

Recorded on 2026-12-02 from https://www.tiktok.com/@i/video/<id> with cobalt's
User-Agent, then trimmed by tests/fixtures/tiktok/trim.py (which says how to
re-record). The ids are cobalt's own test links (api/src/util/tests/tiktok.json):

    video.html            7195741644585454894   "long link video"
    photo.html            7231234675476532526   "images"
    deleted.html          7120851458451417478   "long link inexistent"
    age_restricted.html   7415757181145877793   "age restricted video"

Expected values are read from the fixtures, so re-recording needs no edits
unless TikTok changes the shape (the quirk tests below fail first if it does).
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
from social_downloader.extractors.tiktok import TikTokExtractor
from social_downloader.infra.http import create_http_client

FIXTURES = Path(__file__).parent / "fixtures" / "tiktok"

_START = '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'

VIDEO_ID = "7195741644585454894"
PHOTO_ID = "7231234675476532526"
DELETED_ID = "7120851458451417478"
AGE_ID = "7415757181145877793"


def _html(name: str) -> str:
    return (FIXTURES / f"{name}.html").read_text(encoding="utf-8")


def _detail(name: str) -> dict[str, Any]:
    # json.loads decodes /, so values here are the real URLs.
    raw = _html(name).split(_START, 1)[1].split("</script>", 1)[0]
    detail: dict[str, Any] = json.loads(raw)["__DEFAULT_SCOPE__"]["webapp.video-detail"]
    return detail


def _item(name: str) -> dict[str, Any]:
    item: dict[str, Any] = _detail(name)["itemInfo"]["itemStruct"]
    return item


def _run(
    post_id: str,
    html: str,
    audio: bool = False,
    full_audio: bool = False,
    h265: bool = False,
    subtitle_lang: str | None = None,
) -> ExtractResult | ExtractError:
    """Run the real extractor and client, with respx answering for TikTok."""

    async def scenario() -> ExtractResult | ExtractError:
        async with create_http_client() as client:
            options = ExtractOptions(
                quality="1080",
                is_audio_only=audio,
                full_audio=full_audio,
                allow_h265=h265,
                subtitle_lang=subtitle_lang,
            )
            return await TikTokExtractor(client).extract({"postId": post_id}, options)

    page = f"https://www.tiktok.com/@i/video/{post_id}"
    # assert_all_called: fail if the extractor never asked for this URL.
    # assert_all_mocked (on by default): fail on any request without a route.
    with respx.mock(assert_all_called=True) as router:
        route = router.get(page).mock(return_value=httpx.Response(200, text=html))
        result = asyncio.run(scenario())
    assert route.call_count == 1
    return result


# --- The recordings still have the quirks the extractor relies on ----------------


def test_every_recording_has_the_exact_script_tag() -> None:
    for name in ("video", "photo", "deleted", "age_restricted"):
        assert _START in _html(name), name


def test_recording_escapes_slashes_like_the_real_page() -> None:
    html = _html("video")
    assert "https://" not in html
    assert "https:\\u002F\\u002F" in html
    assert _item("video")["video"]["playAddr"].startswith("https://")


def test_video_recording_has_what_we_read() -> None:
    detail = _detail("video")
    assert detail["statusMsg"] == ""
    item = detail["itemInfo"]["itemStruct"]
    assert item["author"]["uniqueId"] == "fatfatmillycat"
    assert item["video"]["playAddr"]
    assert "imagePost" not in item
    assert "isContentClassified" not in item  # missing must mean False


def test_photo_recording_has_images_and_no_play_addr() -> None:
    item = _item("photo")
    assert "imagePost" in item
    assert item["video"]["playAddr"] == ""


def test_deleted_and_age_restricted_look_the_same() -> None:
    # cobalt's "age restricted video" test link no longer reaches the
    # isContentClassified branch for an anonymous visitor: it looks deleted.
    expected = {"statusCode": 10204, "statusMsg": "item doesn't exist"}
    assert _detail("deleted") == expected
    assert _detail("age_restricted") == expected


# --- Results ---------------------------------------------------------------------


def test_recorded_video() -> None:
    assert _run(VIDEO_ID, _html("video")) == ExtractResult(
        url=_item("video")["video"]["playAddr"],
        filename=f"tiktok_fatfatmillycat_{VIDEO_ID}.mp4",
        audio_filename=f"tiktok_fatfatmillycat_{VIDEO_ID}_audio",
        needs_proxy=True,
    )


# (post id, fixture, expected)
RECORDED_ERROR_CASES = [
    pytest.param(
        DELETED_ID,
        "deleted",
        ExtractError(ErrorCode.CONTENT_POST_UNAVAILABLE),
        id="deleted",
    ),
    pytest.param(
        AGE_ID,
        "age_restricted",
        ExtractError(ErrorCode.CONTENT_POST_UNAVAILABLE),
        id="age restricted looks deleted",
    ),
]


@pytest.mark.parametrize(("post_id", "fixture", "expected"), RECORDED_ERROR_CASES)
def test_recorded_errors(post_id: str, fixture: str, expected: ExtractError) -> None:
    assert _run(post_id, _html(fixture)) == expected


# --- Audio (3e-1) ------------------------------------------------------------------


def test_recordings_have_no_music_url() -> None:
    # An anonymous visitor gets "music": {"playUrl": ""} on both pages, so the
    # original-sound path has nothing to download today.
    assert _item("video")["music"]["playUrl"] == ""
    assert _item("photo")["music"]["playUrl"] == ""


def test_recorded_video_audio_uses_play_addr() -> None:
    play = _item("video")["video"]["playAddr"]
    assert "mime_type=video_mp4" in play  # so no mp3 hint: the plan copies to m4a
    assert _run(VIDEO_ID, _html("video"), audio=True) == ExtractResult(
        url=play,
        filename=f"tiktok_fatfatmillycat_{VIDEO_ID}.mp4",
        audio_filename=f"tiktok_fatfatmillycat_{VIDEO_ID}_audio",
        is_audio_only=True,
    )


# (post id, fixture, full_audio)
RECORDED_AUDIO_EMPTY_CASES = [
    pytest.param(VIDEO_ID, "video", True, id="video, full_audio, empty music"),
    pytest.param(PHOTO_ID, "photo", False, id="photo, no playAddr, empty music"),
]


@pytest.mark.parametrize(
    ("post_id", "fixture", "full_audio"), RECORDED_AUDIO_EMPTY_CASES
)
def test_recorded_audio_without_a_url(
    post_id: str, fixture: str, full_audio: bool
) -> None:
    # Deviation: cobalt would return urls "" here; we return fetch.empty.
    result = _run(post_id, _html(fixture), audio=True, full_audio=full_audio)
    assert result == ExtractError(ErrorCode.FETCH_EMPTY)


# --- h265 (3e-2) ------------------------------------------------------------------


def _first_h265_url(name: str) -> str:
    entries: list[dict[str, Any]] = _item(name)["video"]["bitrateInfo"]
    first = next(e for e in entries if "h265" in e["CodecType"])
    url: str = first["PlayAddr"]["UrlList"][0]
    return url


def test_video_recording_has_a_better_h265_file() -> None:
    # Why the option exists: playAddr is H.264 at 540p, while the first h265
    # entry is 1080p. An h264 entry comes first, so "take entry 0" would be wrong.
    video = _item("video")["video"]
    assert video["codecType"] == "h264"
    assert video["definition"] == "540p"
    entries = video["bitrateInfo"]
    assert entries[0]["CodecType"] == "h264"
    assert entries[1]["CodecType"] == "h265_hvc1"
    assert "1080" in entries[1]["GearName"]
    assert _first_h265_url("video") != video["playAddr"]


def test_photo_recording_has_no_bitrate_info() -> None:
    # So allow_h265 can't change a photo post's audio: it stays music / fetch.empty.
    assert "bitrateInfo" not in _item("photo")["video"]


def test_recorded_video_h265() -> None:
    assert _run(VIDEO_ID, _html("video"), h265=True) == ExtractResult(
        url=_first_h265_url("video"),
        filename=f"tiktok_fatfatmillycat_{VIDEO_ID}.mp4",
        audio_filename=f"tiktok_fatfatmillycat_{VIDEO_ID}_audio",
        needs_proxy=True,
    )


def test_recorded_video_h265_audio() -> None:
    assert _run(VIDEO_ID, _html("video"), audio=True, h265=True) == ExtractResult(
        url=_first_h265_url("video"),
        filename=f"tiktok_fatfatmillycat_{VIDEO_ID}.mp4",
        audio_filename=f"tiktok_fatfatmillycat_{VIDEO_ID}_audio",
        is_audio_only=True,
    )


# --- Subtitles (3e-3) -------------------------------------------------------------


def test_video_recording_has_no_subtitles() -> None:
    # An anonymous visitor got no captions for this video (noCaptionReason 3),
    # so the subtitle path is only covered by the hand-made pages.
    video = _item("video")["video"]
    assert video["subtitleInfos"] == []
    assert video["claInfo"]["captionInfos"] == []


def test_recorded_video_asking_for_subtitles_gets_none() -> None:
    assert _run(VIDEO_ID, _html("video"), subtitle_lang="en") == ExtractResult(
        url=_item("video")["video"]["playAddr"],
        filename=f"tiktok_fatfatmillycat_{VIDEO_ID}.mp4",
        audio_filename=f"tiktok_fatfatmillycat_{VIDEO_ID}_audio",
        needs_proxy=True,
    )


def test_unmocked_request_never_reaches_the_internet() -> None:
    # Only the video page has a route. Asking for another id must fail loudly
    # inside the test, not quietly call the real site.
    async def scenario() -> ExtractResult | ExtractError:
        async with create_http_client() as client:
            options = ExtractOptions(
                quality="1080",
                is_audio_only=False,
                full_audio=False,
                allow_h265=False,
                subtitle_lang=None,
            )
            return await TikTokExtractor(client).extract({"postId": "1"}, options)

    with respx.mock(assert_all_called=False) as router:
        router.get(f"https://www.tiktok.com/@i/video/{VIDEO_ID}").mock(
            return_value=httpx.Response(200, text=_html("video"))
        )
        with pytest.raises(AssertionError):
            asyncio.run(scenario())


# --- Photo post as a picker (5c) ---------------------------------------------------


def _first_jpeg_urls() -> list[str]:
    # cobalt tiktok.js:137: the first URL in each urlList that contains ".jpeg?".
    images = _item("photo")["imagePost"]["images"]
    return [
        next(url for url in image["imageURL"]["urlList"] if ".jpeg?" in url)
        for image in images
    ]


def test_recorded_photo_is_a_picker() -> None:
    # cobalt's test "images" expects a picker. Both audio URLs are empty for an
    # anonymous visitor (test_recordings_have_no_music_url), so the picker has
    # no background track, and the photos still go out.
    author = _item("photo")["author"]["uniqueId"]
    assert _run(PHOTO_ID, _html("photo")) == ExtractResult(
        url="",
        filename="",
        audio_filename=f"tiktok_{author}_{PHOTO_ID}_audio_original",
        items=tuple(MediaItem(type="photo", url=url) for url in _first_jpeg_urls()),
    )


def test_recorded_photo_pinned_shape() -> None:
    # What the recording looked like: 10 images, each with two .jpeg? mirrors.
    images = _item("photo")["imagePost"]["images"]
    assert len(images) == 10
    for image in images:
        urls = image["imageURL"]["urlList"]
        assert len(urls) == 2
        assert all("~tplv-photomode-image.jpeg?" in url for url in urls)
    result = _run(PHOTO_ID, _html("photo"))
    assert isinstance(result, ExtractResult)
    assert len(result.items) == 10
    assert not result.is_audio_only


def test_recorded_photo_full_audio_is_still_a_picker() -> None:
    # tiktokFullAudio only changes the (empty) background track.
    result = _run(PHOTO_ID, _html("photo"), full_audio=True)
    assert isinstance(result, ExtractResult)
    assert len(result.items) == 10
    assert result.url == ""
