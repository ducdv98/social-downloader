from typing import Any

import httpx
import pytest
import respx
from support import options, run_extractor

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult
from social_downloader.domain.filename import FilenameAttributes
from social_downloader.extractors.rutube import PLAY_URL, YAPPY_URL, RutubeExtractor

ID = "a" * 32
BALANCER = "https://bl.rutube.ru/route/master.m3u8?s=1"
MASTER = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=500000,RESOLUTION=640x360
360p/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=1500000,RESOLUTION=1280x720
720p/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=3000000,RESOLUTION=1920x1080
1080p/index.m3u8
"""


def _play(**overrides: object) -> dict[str, object]:
    play: dict[str, object] = {
        "video_balancer": {"m3u8": BALANCER},
        "duration": 60_000,
        "title": " A title ",
        "author": {"name": " Someone "},
        "captions": [],
    }
    play.update(overrides)
    return play


def _run(
    play: httpx.Response,
    manifest: httpx.Response | None = None,
    params: dict[str, str] | None = None,
    **option_overrides: Any,
) -> ExtractResult | ExtractError:
    with respx.mock() as router:
        router.get(PLAY_URL.format(id=ID)).mock(return_value=play)
        if manifest is not None:
            router.get(BALANCER).mock(return_value=manifest)
        return run_extractor(
            RutubeExtractor, params or {"id": ID}, options(**option_overrides)
        )


def _ok(**option_overrides: Any) -> ExtractResult:
    result = _run(
        httpx.Response(200, json=_play()),
        httpx.Response(200, text=MASTER),
        **option_overrides,
    )
    assert isinstance(result, ExtractResult)
    return result


def test_the_variant_closest_to_the_quality_is_chosen() -> None:
    result = _ok(quality="720")
    assert result.url == "https://bl.rutube.ru/route/720p/index.m3u8"
    assert result.is_hls is True
    assert result.filename == f"rutube_{ID}_1280x720.mp4"


def test_max_takes_the_biggest() -> None:
    assert _ok(quality="max").url.endswith("1080p/index.m3u8")


def test_filename_attributes_and_metadata() -> None:
    result = _ok(quality="360")
    assert result.filename_attributes == FilenameAttributes(
        service="rutube",
        id=ID,
        title="A title",
        author="Someone",
        resolution="640x360",
        quality_label="360p",
    )
    assert result.metadata.title == "A title"


def test_the_play_request_asks_for_no_404() -> None:
    with respx.mock() as router:
        route = router.get(PLAY_URL.format(id=ID)).mock(
            return_value=httpx.Response(200, json=_play())
        )
        router.get(BALANCER).mock(return_value=httpx.Response(200, text=MASTER))
        run_extractor(RutubeExtractor, {"id": ID, "key": "k"}, options())
    query = route.calls.last.request.url.params
    assert query["no_404"] == "true"
    assert query["pver"] == "v2"
    assert query["p"] == "k"  # the key of a private video


def test_subtitles_are_chosen_by_language_prefix() -> None:
    captions = [
        {"format": "ass", "code": "en", "file": "https://c/a.ass"},
        {"format": "webvtt", "code": "en-US", "file": "https://c/en.vtt"},
    ]
    result = _run(
        httpx.Response(200, json=_play(captions=captions)),
        httpx.Response(200, text=MASTER),
        subtitle_lang="en",
    )
    assert isinstance(result, ExtractResult)
    assert result.subtitles_url == "https://c/en.vtt"
    assert result.metadata.sublanguage == "en"


def test_no_subtitles_without_a_language() -> None:
    captions = [{"format": "webvtt", "code": "en", "file": "https://c/en.vtt"}]
    result = _run(
        httpx.Response(200, json=_play(captions=captions)),
        httpx.Response(200, text=MASTER),
    )
    assert isinstance(result, ExtractResult)
    assert result.subtitles_url is None


@pytest.mark.parametrize(
    ("play", "code"),
    [
        (httpx.Response(200, text="not json"), ErrorCode.FETCH_FAIL),
        (httpx.Response(200, json=_play(video_balancer=None)), ErrorCode.FETCH_EMPTY),
        (
            httpx.Response(200, json={"detail": "Not found"}),
            ErrorCode.FETCH_EMPTY,
        ),
        (
            httpx.Response(200, json={"detail": {"type": "blocking_rule"}}),
            ErrorCode.CONTENT_VIDEO_REGION,
        ),
        (
            httpx.Response(200, json=_play(live_streams={"hls": "x"})),
            ErrorCode.CONTENT_VIDEO_LIVE,
        ),
        (
            httpx.Response(200, json=_play(duration=10_800_001)),
            ErrorCode.CONTENT_TOO_LONG,
        ),
    ],
    ids=["not json", "no balancer", "detail", "region", "live", "too long"],
)
def test_errors(play: httpx.Response, code: ErrorCode) -> None:
    result = _run(play)
    assert isinstance(result, ExtractError)
    assert result.code == code


def test_a_duration_at_the_limit_is_fine() -> None:
    assert isinstance(_ok(duration_limit=60), ExtractResult)


def test_an_empty_or_failing_manifest_is_fetch_fail() -> None:
    result = _run(httpx.Response(200, json=_play()), httpx.Response(200, text=""))
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_FAIL


def test_a_manifest_without_variants_is_fetch_empty() -> None:
    result = _run(
        httpx.Response(200, json=_play()),
        httpx.Response(200, text="#EXTM3U\n#EXTINF:1,\ns.ts\n"),
    )
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_EMPTY


# --- Yappy (short clips) ---


def test_yappy_gives_a_plain_mp4_link() -> None:
    yappy_id = "b" * 32
    answer = {
        "results": [
            {"id": "other", "link": "x"},
            {"id": yappy_id, "link": "https://y/v.mp4"},
        ]
    }
    with respx.mock() as router:
        router.get(YAPPY_URL.format(id=yappy_id)).mock(
            return_value=httpx.Response(200, json=answer)
        )
        result = run_extractor(RutubeExtractor, {"yappyId": yappy_id}, options())
    assert isinstance(result, ExtractResult)
    assert result.url == "https://y/v.mp4"
    assert result.is_hls is False
    assert result.filename == f"rutube_yappy_{yappy_id}.mp4"


def test_yappy_without_a_matching_result_is_empty() -> None:
    yappy_id = "b" * 32
    with respx.mock() as router:
        router.get(YAPPY_URL.format(id=yappy_id)).mock(
            return_value=httpx.Response(200, json={"results": []})
        )
        result = run_extractor(RutubeExtractor, {"yappyId": yappy_id}, options())
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_EMPTY
