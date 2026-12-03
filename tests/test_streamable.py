import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import (
    ExtractOptions,
    Extractor,
    ExtractResult,
    FileMetadata,
)
from social_downloader.domain.options import VideoQuality
from social_downloader.domain.url import Extracted, extract, normalize_url
from social_downloader.extractors.streamable import StreamableExtractor

type Handler = Callable[[httpx.Request], httpx.Response]

# --- Routing: link → Extracted ------------------------------------------------------
#
# cobalt: service-config.js `patterns: [":id", "o/:id", "e/:id", "s/:id"]`
#         service-patterns.js `pattern.id?.length <= 6`


def _ok(video_id: str) -> Extracted:
    return Extracted("streamable", {"id": video_id})


_UNSUPPORTED = ExtractError(ErrorCode.LINK_UNSUPPORTED, {"service": "streamable"})

ROUTING_CASES = [
    # real links from cobalt's util/tests/streamable.json
    pytest.param("https://streamable.com/p9cln4", _ok("p9cln4"), id="regular"),
    pytest.param("https://streamable.com/e/rsmo56", _ok("rsmo56"), id="embed"),
    pytest.param("https://streamable.com/XXXXXX", _ok("XXXXXX"), id="dead id routes"),
    pytest.param("https://streamable.com/o/p9cln4", _ok("p9cln4"), id="o/ prefix"),
    pytest.param("https://streamable.com/s/p9cln4", _ok("p9cln4"), id="s/ prefix"),
    pytest.param("https://www.streamable.com/p9cln4", _ok("p9cln4"), id="www"),
    pytest.param(
        "https://streamable.com/p9cln4?t=5", _ok("p9cln4"), id="query dropped"
    ),
    pytest.param("https://streamable.com/p9cln4/", _ok("p9cln4"), id="trailing slash"),
    pytest.param("https://streamable.com/abc", _ok("abc"), id="short id"),
    pytest.param("https://streamable.com/abcdef", _ok("abcdef"), id="6 chars, the max"),
    pytest.param(
        "https://streamable.com/abcdefg", _UNSUPPORTED, id="7 chars fails tester"
    ),
    pytest.param("https://streamable.com/x/abc", _UNSUPPORTED, id="unknown prefix"),
    pytest.param("https://streamable.com/", _UNSUPPORTED, id="no id"),
    pytest.param(
        "https://cdn.streamable.com/p9cln4",
        ExtractError(ErrorCode.LINK_INVALID),
        id="subdomain not allowed",
    ),
    pytest.param(
        "https://streamable.net/p9cln4",
        ExtractError(ErrorCode.LINK_INVALID),
        id="wrong tld",
    ),
]


@pytest.mark.parametrize(("url", "expected"), ROUTING_CASES)
def test_routing(url: str, expected: Extracted | ExtractError) -> None:
    assert extract(normalize_url(url)) == expected


# --- Fake Streamable API -----------------------------------------------------------

VIDEO_ID = "p9cln4"
API = f"https://api.streamable.com/videos/{VIDEO_ID}"

# Shapes copied from a real api.streamable.com/videos/p9cln4 answer (2026-11-30),
# with the long signed CDN URLs shortened.
MP4 = {"url": "https://cdn.example/hd.mp4", "width": 1280, "height": 720}
MOBILE = {"url": "https://cdn.example/sd.mp4", "width": 640, "height": 360}
# Real answers also have these two. cobalt never reads them.
HIGH = {"url": "https://cdn.example/fhd.mp4", "width": 1920, "height": 1080}
ORIGINAL = {"width": 1920, "height": 1080}  # no "url" at all in the real answer


def _video(files: dict[str, Any], title: str | None = "A title") -> dict[str, Any]:
    # `status`, `percent` and `source` are real fields we don't model: they must
    # be ignored.
    return {"status": 2, "percent": 100, "source": None, "title": title, "files": files}


BOTH = _video(
    {"mp4": MP4, "mp4-high": HIGH, "mp4-mobile": MOBILE, "original": ORIGINAL}
)


def _json(body: object, status: int = 200) -> Handler:
    return lambda request: httpx.Response(status, json=body)


def _text(body: str, status: int = 200) -> Handler:
    return lambda request: httpx.Response(status, text=body)


def _raise(error: type[httpx.TransportError]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error("simulated", request=request)

    return handler


def _run(
    handler: Handler,
    quality: VideoQuality = "1080",
    audio: bool = False,
    video_id: str = VIDEO_ID,
) -> ExtractResult | ExtractError:
    async def scenario() -> ExtractResult | ExtractError:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            extractor = StreamableExtractor(client)
            options = ExtractOptions(
                quality=quality,
                is_audio_only=audio,
                full_audio=False,
                allow_h265=False,
                subtitle_lang=None,
            )
            return await extractor.extract({"id": video_id}, options)

    return asyncio.run(scenario())


def _result(file: dict[str, Any], title: str | None = "A title") -> ExtractResult:
    return ExtractResult(
        url=file["url"],
        filename=f"streamable_{VIDEO_ID}_{file['width']}x{file['height']}.mp4",
        audio_filename=f"streamable_{VIDEO_ID}_audio",
        metadata=FileMetadata(title=title),
    )


# --- Request ---------------------------------------------------------------------


def test_calls_streamable_api() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=BOTH)

    _run(handler)
    assert len(seen) == 1
    assert seen[0].method == "GET"
    assert str(seen[0].url) == API


def test_satisfies_extractor_protocol() -> None:
    # Checked by mypy: assigning to an `Extractor` variable fails if the shape is wrong.
    extractor: Extractor = StreamableExtractor(httpx.AsyncClient())
    assert extractor is not None


# --- File choice -----------------------------------------------------------------
#
# cobalt: start with mp4-mobile; take mp4 if it exists AND
#         (isAudioOnly || quality === "max" || quality >= 720)

# (body, quality, audio only, expected)
CHOICE_CASES = [
    pytest.param(BOTH, "1080", False, _result(MP4), id="1080 → mp4"),
    pytest.param(BOTH, "720", False, _result(MP4), id="720 is the boundary → mp4"),
    pytest.param(BOTH, "480", False, _result(MOBILE), id="480 → mobile"),
    pytest.param(BOTH, "144", False, _result(MOBILE), id="144 → mobile"),
    pytest.param(BOTH, "max", False, _result(MP4), id="max → mp4"),
    pytest.param(BOTH, "144", True, _result(MP4), id="audio only forces mp4"),
    pytest.param(
        _video({"mp4-mobile": MOBILE}),
        "1080",
        False,
        _result(MOBILE),
        id="no mp4 → mobile",
    ),
    pytest.param(
        _video({"mp4": MP4}),
        "1080",
        False,
        _result(MP4),
        id="no mobile, high quality → mp4",
    ),
    pytest.param(
        _video({"mp4": MP4}),
        "480",
        False,
        ExtractError(ErrorCode.FETCH_FAIL),
        # Same as cobalt: best = files["mp4-mobile"] is undefined, and the mp4
        # condition is false, so nothing is chosen even though mp4 exists.
        id="no mobile, low quality → fetch.fail",
    ),
    pytest.param(
        _video({}),
        "1080",
        False,
        ExtractError(ErrorCode.FETCH_FAIL),
        id="no files → fetch.fail",
    ),
    pytest.param(
        _video({"mp4": MP4, "mp4-mobile": MOBILE}, title=None),
        "1080",
        False,
        _result(MP4, title=None),
        id="null title",
    ),
    pytest.param(
        {"files": {"mp4": MP4}},
        "1080",
        False,
        _result(MP4, title=None),
        id="missing title",
    ),
]


@pytest.mark.parametrize(("body", "quality", "audio", "expected"), CHOICE_CASES)
def test_file_choice(
    body: dict[str, Any],
    quality: VideoQuality,
    audio: bool,
    expected: ExtractResult | ExtractError,
) -> None:
    assert _run(_json(body), quality=quality, audio=audio) == expected


# --- Failures --------------------------------------------------------------------
#
# Network error, status ≠ 200, or a body that isn't JSON → fetch.empty (cobalt's
# `.then(r => r.status === 200 ? r.json() : false).catch(() => {})`).
# JSON with the wrong shape → fetch.fail (cobalt would crash into fetch.critical).

_EMPTY = ExtractError(ErrorCode.FETCH_EMPTY)
_FAIL = ExtractError(ErrorCode.FETCH_FAIL)

FAILURE_CASES = [
    # the real 404 body is plain text, not JSON
    pytest.param(_text("Video does not exist", status=404), _EMPTY, id="404"),
    pytest.param(_json(BOTH, status=500), _EMPTY, id="500 even with a body"),
    pytest.param(_json(BOTH, status=201), _EMPTY, id="only 200 counts"),
    pytest.param(_text("<html>oops</html>"), _EMPTY, id="200 but not JSON"),
    pytest.param(_text(""), _EMPTY, id="200 empty body"),
    pytest.param(_raise(httpx.ConnectError), _EMPTY, id="connect error"),
    pytest.param(_raise(httpx.ReadTimeout), _EMPTY, id="timeout"),
    pytest.param(_json({"title": "x"}), _FAIL, id="no files key"),
    pytest.param(_json([1, 2]), _FAIL, id="JSON list, not object"),
    pytest.param(
        _json(_video({"mp4": {"url": "https://cdn.example/hd.mp4"}})),
        _FAIL,
        id="file without width/height",
    ),
]


@pytest.mark.parametrize(("handler", "expected"), FAILURE_CASES)
def test_failures(handler: Handler, expected: ExtractError) -> None:
    assert _run(handler) == expected
