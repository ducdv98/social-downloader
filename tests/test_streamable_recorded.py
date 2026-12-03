"""Integration tests: real client, real extractor, a real recorded Streamable answer.

Recorded on 2026-11-30 with:
    curl -sS https://api.streamable.com/videos/p9cln4 -o p9cln4.json
    curl -sS https://api.streamable.com/videos/XXXXXX -o XXXXXX.txt   (a 404)

To re-record, run the same commands into tests/fixtures/streamable/. Expected values
are read from the fixture, so only the pinned sizes below may need an edit.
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
    FileMetadata,
)
from social_downloader.domain.options import VideoQuality
from social_downloader.extractors.streamable import StreamableExtractor
from social_downloader.infra.http import create_http_client

FIXTURES = Path(__file__).parent / "fixtures" / "streamable"
RECORDED: dict[str, Any] = json.loads((FIXTURES / "p9cln4.json").read_text())
NOT_FOUND_BODY = (FIXTURES / "XXXXXX.txt").read_text()
FILES: dict[str, Any] = RECORDED["files"]


def _run(
    video_id: str,
    response: httpx.Response,
    quality: VideoQuality = "1080",
    audio: bool = False,
) -> ExtractResult | ExtractError:
    """Run the real extractor and client, with respx answering for Streamable."""

    async def scenario() -> ExtractResult | ExtractError:
        async with create_http_client() as client:
            options = ExtractOptions(
                quality=quality,
                is_audio_only=audio,
                full_audio=False,
                allow_h265=False,
                subtitle_lang=None,
            )
            return await StreamableExtractor(client).extract({"id": video_id}, options)

    api = f"https://api.streamable.com/videos/{video_id}"
    # assert_all_called: fail if the extractor never asked for this URL.
    # assert_all_mocked (on by default): fail on any request without a route.
    with respx.mock(assert_all_called=True) as router:
        route = router.get(api).mock(return_value=response)
        result = asyncio.run(scenario())
    assert route.call_count == 1
    return result


# --- The recording still has the quirks the extractor relies on -------------------
#
# If Streamable changes its API and you re-record, these fail first and tell you why.


def test_recording_has_both_files_we_read() -> None:
    for key in ("mp4", "mp4-mobile"):
        assert {"url", "width", "height"} <= FILES[key].keys()


def test_recording_has_files_we_must_ignore() -> None:
    assert "mp4-high" in FILES  # exists, but cobalt never picks it
    assert "url" not in FILES["original"]  # would break a dict[str, _File] model


# --- Success rows --------------------------------------------------------------------


def _expected(key: str, size: str) -> ExtractResult:
    return ExtractResult(
        url=FILES[key]["url"],
        # sizes are pinned on purpose: they prove the right file was chosen
        filename=f"streamable_p9cln4_{size}.mp4",
        audio_filename="streamable_p9cln4_audio",
        metadata=FileMetadata(title=RECORDED["title"]),
    )


# (quality, audio only, expected)
RECORDED_CASES = [
    pytest.param("1080", False, _expected("mp4", "1157x720"), id="1080 → mp4"),
    pytest.param("max", False, _expected("mp4", "1157x720"), id="max → mp4"),
    pytest.param("720", False, _expected("mp4", "1157x720"), id="720 → mp4"),
    pytest.param("480", False, _expected("mp4-mobile", "579x360"), id="480 → mobile"),
    pytest.param("144", True, _expected("mp4", "1157x720"), id="audio only → mp4"),
]


@pytest.mark.parametrize(("quality", "audio", "expected"), RECORDED_CASES)
def test_recorded_video(
    quality: VideoQuality, audio: bool, expected: ExtractResult
) -> None:
    response = httpx.Response(200, json=RECORDED)
    assert _run("p9cln4", response, quality=quality, audio=audio) == expected


# --- Failure rows --------------------------------------------------------------------


def test_recorded_not_found() -> None:
    response = httpx.Response(404, text=NOT_FOUND_BODY)
    assert _run("XXXXXX", response) == ExtractError(ErrorCode.FETCH_EMPTY)


def test_unmocked_request_never_reaches_the_internet() -> None:
    # Only p9cln4 has a route. Asking for another id must fail loudly inside the
    # test, not quietly call the real API.
    async def scenario() -> ExtractResult | ExtractError:
        async with create_http_client() as client:
            options = ExtractOptions(
                quality="1080",
                is_audio_only=False,
                full_audio=False,
                allow_h265=False,
                subtitle_lang=None,
            )
            return await StreamableExtractor(client).extract({"id": "abc123"}, options)

    with respx.mock(assert_all_called=False) as router:
        router.get("https://api.streamable.com/videos/p9cln4").mock(
            return_value=httpx.Response(200, json=RECORDED)
        )
        with pytest.raises(AssertionError):
            asyncio.run(scenario())
