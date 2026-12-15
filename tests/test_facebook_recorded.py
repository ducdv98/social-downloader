"""Integration tests: real client, real extractor, real recorded Facebook pages.

Recorded on 2026-12-15 with cobalt's headers (anonymous, no cookies), then
trimmed by tests/fixtures/facebook/trim_facebook.py (which says how to re-record).
The links are cobalt's own test links (api/src/util/tests/facebook.json):

    reel.html    https://www.facebook.com/reel/730293269054758      "reel video"
    video.html   https://www.facebook.com/reel/588631943886661      "direct video
                 with username and id", fetched through /reel/ like the extractor
    login.html   https://www.facebook.com/share/r/JFZfPVgLkiJQmWrr  "shared video
                 link"; Facebook answered a login page with no video fields
    short.html   https://www.facebook.com/reel/437788611187099, the video behind
                 https://fb.watch/dKiwp3Km3F/ (cobalt has no fb.watch test link;
                 this public one is quoted in a Discord support thread). Its first
                 redirect is SHORT_LOCATION below, recorded the same day.

Expected values are read from the fixtures, so re-recording needs no edits unless
Facebook changes the shape (the quirk tests below fail first if it does).
"""

import asyncio
import json
import re
from pathlib import Path

import httpx
import respx

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractOptions, ExtractResult
from social_downloader.extractors.facebook import (
    REEL_URL,
    SHARE_URL,
    SHORT_URL,
    FacebookExtractor,
)
from social_downloader.infra.http import create_http_client

FIXTURES = Path(__file__).parent / "fixtures" / "facebook"

REEL_ID = "730293269054758"
VIDEO_ID = "588631943886661"
SHARE_TYPE, SHARE_ID = "r", "JFZfPVgLkiJQmWrr"
SHORT_CODE = "dKiwp3Km3F"
SHORT_VIDEO_ID = "437788611187099"
# The Location of https://fb.watch/dKiwp3Km3F/ (302), recorded on 2026-12-15.
SHORT_LOCATION = (
    "https://www.facebook.com/watch/?v=437788611187099&ref=sharing"
    "&share_url=https%3A%2F%2Ffb.watch%2FdKiwp3Km3F%2F"
)

_FIELD = re.compile(r'"browser_native_(hd|sd)_url":(".*?"|null)')


def _html(name: str) -> str:
    return (FIXTURES / f"{name}.html").read_text(encoding="utf-8")


def _fields(name: str) -> list[tuple[str, str | None]]:
    """Every (kind, decoded value) in page order; json.loads decodes \\/ and \\u."""
    return [(m.group(1), json.loads(m.group(2))) for m in _FIELD.finditer(_html(name))]


def _first(name: str, kind: str) -> str | None:
    return next(value for k, value in _fields(name) if k == kind)


def _run(params: dict[str, str], page: str, html: str) -> ExtractResult | ExtractError:
    async def scenario() -> ExtractResult | ExtractError:
        async with create_http_client() as client:
            options = ExtractOptions(
                quality="1080",
                is_audio_only=False,
                full_audio=False,
                allow_h265=False,
                subtitle_lang=None,
            )
            return await FacebookExtractor(client).extract(params, options)

    with respx.mock(assert_all_called=True) as router:
        route = router.get(page).mock(return_value=httpx.Response(200, text=html))
        result = asyncio.run(scenario())
    assert route.call_count == 1
    return result


# --- The recordings still have the quirks the extractor relies on ----------------


def test_recordings_escape_slashes_like_the_real_page() -> None:
    # The reason for json.loads: the raw text is not a usable URL.
    for name in ("reel", "video"):
        assert r"https:\/\/video" in _html(name)


def test_recordings_hold_unicode_escapes_too() -> None:
    # Not only "\/": signed URLs carry "%" ("%"), which json.loads decodes.
    assert "\\u0025" in _html("video")


def test_reel_recording_holds_several_videos() -> None:
    # A reel page also carries the next reels, so "the first field" matters.
    hd_urls = [value for kind, value in _fields("reel") if kind == "hd" and value]
    assert len(set(hd_urls)) > 1


def test_reel_recording_has_a_null_hd_after_the_first() -> None:
    # The trap ADR 0030 avoids: cobalt's regex skips null and would take the
    # next reel's HD URL if the first video had none.
    hd_values = [value for kind, value in _fields("reel") if kind == "hd"]
    assert hd_values[0] is not None
    assert None in hd_values[1:]


def test_login_recording_has_no_fields() -> None:
    assert _fields("login") == []


# --- Recorded results ----------------------------------------------------------------


def test_recorded_reel() -> None:
    hd = _first("reel", "hd")
    assert hd is not None
    assert _run({"id": REEL_ID}, REEL_URL.format(id=REEL_ID), _html("reel")) == (
        ExtractResult(
            url=hd,
            filename=f"facebook_{REEL_ID}.mp4",
            audio_filename=f"facebook_{REEL_ID}_audio",
        )
    )


def test_recorded_video_through_its_username_link() -> None:
    # facebook.com/100071784061914/videos/588631943886661 gives these params.
    params = {"username": "100071784061914", "id": VIDEO_ID}
    hd = _first("video", "hd")
    assert hd is not None
    assert _run(params, REEL_URL.format(id=VIDEO_ID), _html("video")) == (
        ExtractResult(
            url=hd,
            filename=f"facebook_{VIDEO_ID}.mp4",
            audio_filename=f"facebook_{VIDEO_ID}_audio",
        )
    )


def test_recorded_login_wall_is_fetch_empty() -> None:
    page = SHARE_URL.format(share_type=SHARE_TYPE, id=SHARE_ID)
    params = {"shareType": SHARE_TYPE, "id": SHARE_ID}
    assert _run(params, page, _html("login")) == ExtractError(ErrorCode.FETCH_EMPTY)


def test_recorded_short_link() -> None:
    async def scenario() -> ExtractResult | ExtractError:
        async with create_http_client() as client:
            options = ExtractOptions(
                quality="1080",
                is_audio_only=False,
                full_audio=False,
                allow_h265=False,
                subtitle_lang=None,
            )
            return await FacebookExtractor(client).extract(
                {"shortLink": SHORT_CODE}, options
            )

    short_page = SHORT_URL.format(short_link=SHORT_CODE)
    video_page = REEL_URL.format(id=SHORT_VIDEO_ID)
    with respx.mock(assert_all_called=True) as router:
        short = router.get(short_page).mock(
            return_value=httpx.Response(302, headers={"location": SHORT_LOCATION})
        )
        page = router.get(video_page).mock(
            return_value=httpx.Response(200, text=_html("short"))
        )
        result = asyncio.run(scenario())
    assert short.call_count == 1
    assert page.call_count == 1

    hd = _first("short", "hd")
    assert hd is not None
    assert result == ExtractResult(
        url=hd,
        filename=f"facebook_{SHORT_CODE}.mp4",
        audio_filename=f"facebook_{SHORT_CODE}_audio",
    )
