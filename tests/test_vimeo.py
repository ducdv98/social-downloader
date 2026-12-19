import asyncio
from typing import Any

import httpx
import pytest
import respx
from support import options

from social_downloader.domain.action import DecideOptions, TunnelPlan, decide
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult
from social_downloader.extractors.vimeo import TOKEN_URL, VIDEO_URL, VimeoExtractor

CONFIG = "https://player.vimeo.com/video/123/config?h=abc"
MASTER_URL = "https://cdn.vimeo.example/hls/master.m3u8"
MASTER = """#EXTM3U
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio-hi",NAME="a",URI="audio/hi.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=900000,RESOLUTION=640x360,AUDIO="audio-hi"
360/v.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=4000000,RESOLUTION=1920x1080,AUDIO="audio-hi"
1080/v.m3u8
"""


def _info(**overrides: Any) -> dict[str, Any]:
    info: dict[str, Any] = {
        "name": "A film",
        "duration": 120,
        "user": {"name": "Someone"},
        "config_url": CONFIG,
        "files": [
            {
                "rendition": "360p",
                "link": "https://v/360.mp4",
                "width": 640,
                "height": 360,
            },
            {
                "rendition": "720p",
                "link": "https://v/720.mp4",
                "width": 1280,
                "height": 720,
            },
            {
                "rendition": "1080p",
                "link": "https://v/1080.mp4",
                "width": 1920,
                "height": 1080,
            },
            {"rendition": "hls", "link": "https://v/x.m3u8"},
        ],
    }
    info.update(overrides)
    return info


def _config(**overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "video": {"duration": 120},
        "request": {
            "files": {
                "hls": {"cdns": {"akfire_interconnect_quic": {"url": MASTER_URL}}}
            },
            "text_tracks": [
                {"lang": "en", "url": "/texttrack/1.vtt"},
                {"lang": "fr-FR", "url": "/texttrack/2.vtt"},
            ],
        },
    }
    config.update(overrides)
    return config


def _run(
    info: httpx.Response | list[httpx.Response],
    params: dict[str, str] | None = None,
    **option_overrides: Any,
) -> tuple[ExtractResult | ExtractError, list[httpx.Request]]:
    async def scenario() -> tuple[ExtractResult | ExtractError, list[httpx.Request]]:
        with respx.mock(assert_all_called=False) as router:
            router.post(TOKEN_URL).mock(
                return_value=httpx.Response(200, json={"access_token": "tok"})
            )
            router.get(url__startswith="https://api.vimeo.com/videos/").mock(
                side_effect=info if isinstance(info, list) else [info]
            )
            router.get(CONFIG).mock(return_value=httpx.Response(200, json=_config()))
            router.get(MASTER_URL).mock(return_value=httpx.Response(200, text=MASTER))
            async with httpx.AsyncClient() as client:
                result = await VimeoExtractor(client).extract(
                    params or {"id": "123"}, options(**option_overrides)
                )
            return result, [c.request for c in router.calls]

    return asyncio.run(scenario())


def test_the_rendition_closest_to_the_quality() -> None:
    result, requests = _run(httpx.Response(200, json=_info()), quality="720")
    assert isinstance(result, ExtractResult)
    assert result.url == "https://v/720.mp4"
    assert result.is_hls is False
    assert result.filename == "vimeo_123.mp4"
    assert result.filename_attributes is not None
    assert result.filename_attributes.resolution == "1280x720"
    assert result.filename_attributes.quality_label == "720p"
    assert result.filename_attributes.author == "Someone"
    api = next(
        r for r in requests if r.url.host == "api.vimeo.com" and r.method == "GET"
    )
    assert api.headers["authorization"] == "Bearer tok"
    assert str(api.url) == VIDEO_URL.format(id="123")


def test_max_and_a_tiny_quality() -> None:
    biggest, _ = _run(httpx.Response(200, json=_info()), quality="max")
    smallest, _ = _run(httpx.Response(200, json=_info()), quality="144")
    assert isinstance(biggest, ExtractResult) and biggest.url == "https://v/1080.mp4"
    # 144 becomes 240, and the nearest to 240 is 360
    assert isinstance(smallest, ExtractResult) and smallest.url == "https://v/360.mp4"


def test_an_unlisted_video_sends_its_hash_after_the_id() -> None:
    _, requests = _run(
        httpx.Response(200, json=_info()), {"id": "123", "password": "abcdef"}
    )
    api = next(
        r for r in requests if r.url.host == "api.vimeo.com" and r.method == "GET"
    )
    assert str(api.url) == VIDEO_URL.format(id="123:abcdef")


def test_subtitles_use_the_player_config() -> None:
    result, _ = _run(httpx.Response(200, json=_info()), subtitle_lang="fr")
    assert isinstance(result, ExtractResult)
    assert result.subtitles_url == "https://player.vimeo.com/texttrack/2.vtt"
    assert result.metadata.sublanguage == "fr"


def test_a_missing_language_gives_no_subtitles() -> None:
    result, _ = _run(httpx.Response(200, json=_info()), subtitle_lang="de")
    assert isinstance(result, ExtractResult)
    assert result.subtitles_url is None
    assert result.metadata.sublanguage is None


def test_audio_reads_the_hls_master_with_its_audio_track() -> None:
    result, _ = _run(httpx.Response(200, json=_info()), is_audio_only=True)
    assert isinstance(result, ExtractResult)
    assert result.is_hls is True
    assert result.url == "https://cdn.vimeo.example/hls/1080/v.m3u8"
    assert result.audio_url == "https://cdn.vimeo.example/hls/audio/hi.m3u8"
    assert result.best_audio == "mp3"
    assert result.best_audio_mode == "encode"


def test_audio_is_always_re_encoded_by_the_decider() -> None:
    result, _ = _run(httpx.Response(200, json=_info()), is_audio_only=True)
    assert isinstance(result, ExtractResult)
    plan = decide(
        result,
        DecideOptions(
            convert_gif=True,
            download_mode="audio",
            audio_format="best",
            audio_bitrate="128",
            always_proxy=False,
            local_processing="disabled",
        ),
    )
    assert isinstance(plan, TunnelPlan)
    assert plan.processing == "audio"
    assert plan.urls == ("https://cdn.vimeo.example/hls/audio/hi.m3u8",)
    assert plan.audio is not None and plan.audio.copy is False


def test_a_progressive_vimeo_audio_is_encoded_too() -> None:
    result, _ = _run(httpx.Response(200, json=_info(config_url=None)), quality="720")
    assert isinstance(result, ExtractResult)
    plan = decide(
        result,
        DecideOptions(
            convert_gif=True,
            download_mode="audio",
            audio_format="best",
            audio_bitrate="128",
            always_proxy=False,
            local_processing="disabled",
        ),
    )
    assert isinstance(plan, TunnelPlan)
    assert plan.audio is not None and plan.audio.copy is False
    assert plan.audio.format == "mp3"


def test_an_expired_token_is_refreshed_once() -> None:
    result, requests = _run(
        [
            httpx.Response(200, json={"error_code": 8003}),
            httpx.Response(200, json=_info()),
        ]
    )
    assert isinstance(result, ExtractResult)
    assert len([r for r in requests if r.url.path == "/oauth/authorize/client"]) == 2


@pytest.mark.parametrize(
    ("info", "code"),
    [
        (httpx.Response(200, json={"error_code": 2222}), ErrorCode.FETCH_EMPTY),
        (httpx.Response(200, text="not json"), ErrorCode.FETCH_EMPTY),
        (httpx.Response(200, json=_info(files=None)), ErrorCode.FETCH_EMPTY),
        (httpx.Response(200, json=_info(files=[])), ErrorCode.FETCH_EMPTY),
        (httpx.Response(200, json=_info(duration=10_801)), ErrorCode.CONTENT_TOO_LONG),
    ],
    ids=["api error", "not json", "no files", "no renditions", "too long"],
)
def test_errors(info: httpx.Response, code: ErrorCode) -> None:
    result, _ = _run(info)
    assert isinstance(result, ExtractError)
    assert result.code == code


def test_no_token_is_fetch_fail() -> None:
    async def scenario() -> ExtractResult | ExtractError:
        with respx.mock(assert_all_called=False) as router:
            router.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={}))
            async with httpx.AsyncClient() as client:
                return await VimeoExtractor(client).extract({"id": "1"}, options())

    result = asyncio.run(scenario())
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_FAIL
