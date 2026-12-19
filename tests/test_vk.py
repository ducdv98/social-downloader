import asyncio
import time
from typing import Any

import httpx
import pytest
import respx
from support import options

from social_downloader.domain.action import DecideOptions, TunnelPlan, decide
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult
from social_downloader.extractors.vk import AUTH_URL, VIDEO_API_URL, VkExtractor
from social_downloader.infra.http import VK_CLIENT_AGENT, upstream_headers

PARAMS = {"ownerId": "-123", "videoId": "456"}


def _video(**overrides: Any) -> dict[str, Any]:
    video: dict[str, Any] = {
        "title": " A clip ",
        "duration": 90,
        "files": {
            "mp4_1080": "https://vk.cdn/1080.mp4",
            "mp4_720": "https://vk.cdn/720.mp4",
            "mp4_360": "https://vk.cdn/360.mp4",
        },
        "subtitles": [
            {"title": "en.vtt", "lang": "en", "url": "https://vk.cdn/en.vtt"},
            {"title": "ru.srt", "lang": "ru", "url": "https://vk.cdn/ru.srt"},
        ],
    }
    video.update(overrides)
    return video


def _answer(video: dict[str, Any] | None = None) -> httpx.Response:
    items = [] if video is None else [video]
    return httpx.Response(200, json={"response": {"items": items}})


def _run(
    answer: httpx.Response,
    params: dict[str, str] | None = None,
    *,
    auth: httpx.Response | None = None,
    **option_overrides: Any,
) -> tuple[ExtractResult | ExtractError, list[httpx.Request]]:
    default_auth = httpx.Response(
        200,
        json={"response": {"token": "tok", "expired_at": int(time.time()) + 3600}},
    )

    async def scenario() -> tuple[ExtractResult | ExtractError, list[httpx.Request]]:
        with respx.mock(assert_all_called=False) as router:
            router.get(url__startswith=AUTH_URL).mock(return_value=auth or default_auth)
            router.post(VIDEO_API_URL).mock(return_value=answer)
            async with httpx.AsyncClient() as client:
                result = await VkExtractor(client).extract(
                    params or PARAMS, options(**option_overrides)
                )
            return result, [c.request for c in router.calls]

    return asyncio.run(scenario())


def test_the_best_quality_under_the_requested_one() -> None:
    result, _ = _run(_answer(_video()), quality="720")
    assert isinstance(result, ExtractResult)
    assert result.url == "https://vk.cdn/720.mp4"
    assert result.filename == "vk_-123_456_720p.mp4"
    assert result.needs_proxy is True


def test_max_takes_the_biggest_and_a_missing_quality_falls_down() -> None:
    biggest, _ = _run(_answer(_video()), quality="max")
    between, _ = _run(_answer(_video()), quality="480")
    assert isinstance(biggest, ExtractResult) and biggest.url.endswith("1080.mp4")
    assert isinstance(between, ExtractResult) and between.url.endswith("360.mp4")


def test_nothing_small_enough_is_fetch_fail() -> None:
    result, _ = _run(
        _answer(_video(files={"mp4_1080": "https://x/1080.mp4"})), quality="144"
    )
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_FAIL


def test_the_api_gets_the_app_agent_token_and_video_id() -> None:
    _, requests = _run(_answer(_video()), {**PARAMS, "accessKey": "k1"})
    auth, api = requests
    assert auth.headers["user-agent"] == VK_CLIENT_AGENT
    assert api.headers["user-agent"] == VK_CLIENT_AGENT
    body = api.content.decode()
    assert "anonymous_token=tok" in body
    assert "videos=-123_456_k1" in body


def test_the_token_is_reused_until_it_is_about_to_expire() -> None:
    async def scenario(expires_in: int) -> int:
        calls = 0

        def auth(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(
                200,
                json={
                    "response": {
                        "token": "t",
                        "expired_at": int(time.time()) + expires_in,
                    }
                },
            )

        with respx.mock(assert_all_called=False) as router:
            router.get(url__startswith=AUTH_URL).mock(side_effect=auth)
            router.post(VIDEO_API_URL).mock(return_value=_answer(_video()))
            async with httpx.AsyncClient() as client:
                extractor = VkExtractor(client)
                for _ in range(2):
                    await extractor.extract(PARAMS, options())
        return calls

    assert asyncio.run(scenario(3600)) == 1
    assert asyncio.run(scenario(5)) == 2  # inside the 10 second margin


def test_vk_headers_reach_the_cdn() -> None:
    headers = upstream_headers({}, "vk", None)
    assert headers["user-agent"] == VK_CLIENT_AGENT


def test_subtitles_must_be_vtt_and_match_the_language() -> None:
    result, _ = _run(_answer(_video()), subtitle_lang="en")
    assert isinstance(result, ExtractResult)
    assert result.subtitles_url == "https://vk.cdn/en.vtt"
    assert result.metadata.sublanguage == "en"
    result, _ = _run(_answer(_video()), subtitle_lang="ru")  # .srt is not taken
    assert isinstance(result, ExtractResult)
    assert result.subtitles_url is None


def test_the_decider_proxies_and_remuxes_when_there_are_subtitles() -> None:
    decide_options = DecideOptions(
        convert_gif=True,
        download_mode="auto",
        audio_format="mp3",
        audio_bitrate="128",
        always_proxy=False,
        local_processing="disabled",
    )
    plain, _ = _run(_answer(_video()))
    assert isinstance(plain, ExtractResult)
    plan = decide(plain, decide_options)
    assert isinstance(plan, TunnelPlan) and plan.processing == "proxy"
    subs, _ = _run(_answer(_video()), subtitle_lang="en")
    assert isinstance(subs, ExtractResult)
    plan = decide(subs, decide_options)
    assert isinstance(plan, TunnelPlan) and plan.processing == "remux"


def test_audio_is_not_supported() -> None:
    result, requests = _run(_answer(_video()), is_audio_only=True)
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.AUDIO_NOT_SUPPORTED
    assert requests == []


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"answer": _answer(None)}, ErrorCode.FETCH_EMPTY),
        ({"answer": httpx.Response(500)}, ErrorCode.FETCH_EMPTY),
        (
            {"answer": _answer(_video(restriction={"title": "Not in your country"}))},
            ErrorCode.CONTENT_VIDEO_REGION,
        ),
        (
            {"answer": _answer(_video(restriction={"title": "Blocked in region."}))},
            ErrorCode.CONTENT_VIDEO_REGION,
        ),
        (
            {"answer": _answer(_video(restriction={"title": "Processing video"}))},
            ErrorCode.FETCH_EMPTY,
        ),
        (
            {"answer": _answer(_video(restriction={"title": "Private video"}))},
            ErrorCode.CONTENT_VIDEO_UNAVAILABLE,
        ),
        ({"answer": _answer(_video(files=None))}, ErrorCode.FETCH_FAIL),
        ({"answer": _answer(_video(duration=0))}, ErrorCode.FETCH_FAIL),
        ({"answer": _answer(_video(duration=10_801))}, ErrorCode.CONTENT_TOO_LONG),
        (
            {"answer": _answer(_video()), "auth": httpx.Response(500)},
            ErrorCode.FETCH_FAIL,
        ),
        (
            {"answer": _answer(_video()), "auth": httpx.Response(200, json={})},
            ErrorCode.FETCH_FAIL,
        ),
    ],
    ids=[
        "no items", "api error", "country", "region", "processing", "restricted",
        "no files", "no duration", "too long", "auth error", "no token",
    ],
)  # fmt: skip
def test_errors(kwargs: dict[str, httpx.Response], code: ErrorCode) -> None:
    answer = kwargs.pop("answer")
    result, _ = _run(answer, **kwargs)  # type: ignore[arg-type]
    assert isinstance(result, ExtractError)
    assert result.code == code
