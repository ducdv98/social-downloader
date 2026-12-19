import json
from typing import Any

import httpx
import pytest
import respx
from support import options, run_extractor

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult
from social_downloader.extractors.bilibili import (
    SHORT_URL,
    TV_URL,
    VIDEO_URL,
    BilibiliExtractor,
)

VIDEOS = [
    {"baseUrl": "https://cdn/v-low.m4s", "bandwidth": 100, "width": 640, "height": 360},
    {
        "base_url": "https://cdn/v-high.m4s",
        "bandwidth": 900,
        "width": 1920,
        "height": 1080,
    },
    {
        "baseUrl": "https://cdn/v-mid.m4s",
        "bandwidth": 500,
        "width": 1280,
        "height": 720,
    },
]
AUDIOS = [
    {"baseUrl": "https://cdn/a-low.m4s", "bandwidth": 30},
    {"baseUrl": "https://cdn/a-high.m4s", "bandwidth": 192},
]


def _page(
    *,
    timelength: int = 60_000,
    video: list[dict[str, Any]] = VIDEOS,
    audio: list[dict[str, Any]] = AUDIOS,
) -> str:
    info = {
        "data": {"timelength": timelength, "dash": {"video": video, "audio": audio}}
    }
    return (
        f"<html><script>window.__playinfo__={json.dumps(info)}</script>"
        '<script>{"video_codecid":7}</script>'
    )


def _run(
    page: str,
    params: dict[str, str] | None = None,
    url: str | None = None,
    **opts: object,
) -> ExtractResult | ExtractError:
    with respx.mock(assert_all_called=True) as router:
        router.get(url or VIDEO_URL.format(id="BV1")).mock(
            return_value=httpx.Response(200, text=page)
        )
        return run_extractor(
            BilibiliExtractor, params or {"comId": "BV1"}, options(**opts)
        )


def test_best_video_and_best_audio_by_bandwidth() -> None:
    result = _run(_page())
    assert result == ExtractResult(
        url="https://cdn/v-high.m4s",
        audio_url="https://cdn/a-high.m4s",
        filename="bilibili_BV1_1920x1080.mp4",
        audio_filename="bilibili_BV1_audio",
    )


def test_on_a_tie_the_later_track_wins_like_cobalt() -> None:
    tied = [
        {"baseUrl": "https://cdn/first.m4s", "bandwidth": 5},
        {"baseUrl": "https://cdn/second.m4s", "bandwidth": 5},
    ]
    result = _run(_page(audio=tied))
    assert isinstance(result, ExtractResult)
    assert result.audio_url == "https://cdn/second.m4s"


def test_part_selects_the_page_and_names_the_file() -> None:
    with respx.mock(assert_all_called=True) as router:
        route = router.get(VIDEO_URL.format(id="BV1") + "?p=2").mock(
            return_value=httpx.Response(200, text=_page())
        )
        result = run_extractor(BilibiliExtractor, {"comId": "BV1", "partId": "2"})
    assert isinstance(result, ExtractResult)
    assert result.filename == "bilibili_BV1_2_1920x1080.mp4"
    assert result.audio_filename == "bilibili_BV1_2_audio"
    assert "facebookexternalhit" in route.calls[0].request.headers["user-agent"]


def test_short_link_is_resolved() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(SHORT_URL.format(short_link="xyz")).mock(
            return_value=httpx.Response(
                302, headers={"location": "https://www.bilibili.com/video/BV1?p=3"}
            )
        )
        router.get(VIDEO_URL.format(id="BV1") + "?p=3").mock(
            return_value=httpx.Response(200, text=_page())
        )
        result = run_extractor(BilibiliExtractor, {"comShortLink": "xyz"})
    assert isinstance(result, ExtractResult)
    assert result.filename.startswith("bilibili_BV1_3_")


def test_duration_is_in_milliseconds() -> None:
    assert isinstance(
        _run(_page(timelength=600_000), duration_limit=600), ExtractResult
    )
    assert _run(_page(timelength=600_001), duration_limit=600) == ExtractError(
        ErrorCode.CONTENT_TOO_LONG
    )


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        pytest.param("<html>login</html>", ErrorCode.FETCH_EMPTY, id="no play info"),
        pytest.param(_page(audio=[]), ErrorCode.FETCH_EMPTY, id="no audio"),
        pytest.param(_page(video=[]), ErrorCode.FETCH_EMPTY, id="no video"),
        pytest.param("", ErrorCode.FETCH_FAIL, id="empty"),
    ],
)
def test_errors(page: str, expected: ErrorCode) -> None:
    assert _run(page) == ExtractError(expected)


def test_tv_picks_avc1_and_checks_the_duration() -> None:
    body = {
        "data": {
            "playurl": {
                "video": [
                    {
                        "video_resource": {
                            "url": "https://tv/hevc.m4s",
                            "bandwidth": 999,
                            "codecs": "hev1",
                            "duration": 1000,
                        }
                    },
                    {
                        "video_resource": {
                            "url": "https://tv/avc.m4s",
                            "bandwidth": 10,
                            "codecs": "avc1.64",
                            "duration": 1000,
                        }
                    },
                ],
                "audio_resource": [{"url": "https://tv/a.m4s", "bandwidth": 5}],
            }
        }
    }
    with respx.mock(assert_all_called=True) as router:
        router.get(TV_URL.format(id="123")).mock(
            return_value=httpx.Response(200, json=body)
        )
        result = run_extractor(BilibiliExtractor, {"tvId": "123"})
    assert result == ExtractResult(
        url="https://tv/avc.m4s",
        audio_url="https://tv/a.m4s",
        filename="bilibili_tv_123.mp4",
        audio_filename="bilibili_tv_123_audio",
    )
    with respx.mock() as router:
        router.get(TV_URL.format(id="123")).mock(
            return_value=httpx.Response(200, json=body)
        )
        too_long = run_extractor(
            BilibiliExtractor, {"tvId": "123"}, options(duration_limit=0)
        )
    assert too_long == ExtractError(ErrorCode.CONTENT_TOO_LONG)


def test_tv_without_video_is_empty() -> None:
    with respx.mock() as router:
        router.get(TV_URL.format(id="123")).mock(
            return_value=httpx.Response(200, json={"data": None})
        )
        result = run_extractor(BilibiliExtractor, {"tvId": "123"})
    assert result == ExtractError(ErrorCode.FETCH_EMPTY)


def test_the_cookie_from_a_redirect_is_sent_to_the_next_hop() -> None:
    # bilibili.com -> www.bilibili.com sets a cookie; the page needs it.
    with respx.mock(assert_all_called=True) as router:
        router.get(VIDEO_URL.format(id="BV1")).mock(
            return_value=httpx.Response(
                301,
                headers={
                    "location": "https://www.bilibili.com/video/BV1/",
                    "set-cookie": "buvid3=abc; Path=/; Domain=.bilibili.com",
                },
            )
        )
        second = router.get("https://www.bilibili.com/video/BV1/").mock(
            return_value=httpx.Response(200, text=_page())
        )
        result = run_extractor(BilibiliExtractor, {"comId": "BV1"})
    assert isinstance(result, ExtractResult)
    assert second.calls[0].request.headers["cookie"] == "buvid3=abc"
