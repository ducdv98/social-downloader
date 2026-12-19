import json
from typing import Any

import httpx
import pytest
import respx
from support import options, run_extractor

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult
from social_downloader.domain.filename import FilenameAttributes
from social_downloader.extractors.twitch import GQL_URL, TwitchExtractor

QUALITIES = [
    {"quality": "1080", "sourceURL": "https://clips.example/1080.mp4"},
    {"quality": "720", "sourceURL": "https://clips.example/720.mp4"},
]


def _metadata(**overrides: Any) -> dict[str, Any]:
    clip: dict[str, Any] = {
        "broadcaster": {"login": "streamer"},
        "curator": {"login": "fan"},
        "durationSeconds": 30,
        "id": "ClipId",
        "title": " Nice play ",
        "videoQualities": QUALITIES,
    }
    clip.update(overrides)
    return {"data": {"clip": clip}}


TOKEN = [
    {"data": {"clip": {"playbackAccessToken": {"signature": "s1", "value": "v1"}}}}
]


def _run(
    metadata: httpx.Response,
    token: httpx.Response | None = None,
    **option_overrides: object,
) -> ExtractResult | ExtractError:
    answers = [metadata] + ([token] if token else [])
    with respx.mock(assert_all_called=True) as router:
        route = router.post(GQL_URL).mock(side_effect=answers)
        result = run_extractor(
            TwitchExtractor,
            {"channel": "streamer", "clip": "ClipId"},
            options(**option_overrides),
        )
    assert route.call_count == len(answers)
    return result


def test_first_quality_with_a_signed_url_and_attributes() -> None:
    result = _run(
        httpx.Response(200, json=_metadata()), httpx.Response(200, json=TOKEN)
    )
    assert isinstance(result, ExtractResult)
    assert result.url == "https://clips.example/1080.mp4?sig=s1&token=v1"
    assert result.filename == "twitchclip_ClipId_1080p.mp4"
    assert result.filename_attributes == FilenameAttributes(
        service="twitch",
        id="ClipId",
        title="Nice play",
        author="streamer, clipped by fan",
        quality_label="1080p",
    )


def test_requested_quality_is_used() -> None:
    result = _run(
        httpx.Response(200, json=_metadata()),
        httpx.Response(200, json=TOKEN),
        quality="720",
    )
    assert isinstance(result, ExtractResult)
    assert result.url.startswith("https://clips.example/720.mp4?")


def test_token_value_is_url_encoded() -> None:
    token = [
        {
            "data": {
                "clip": {
                    "playbackAccessToken": {"signature": "s", "value": '{"a":"b c"}'}
                }
            }
        }
    ]
    result = _run(
        httpx.Response(200, json=_metadata()), httpx.Response(200, json=token)
    )
    assert isinstance(result, ExtractResult)
    assert "token=%7B%22a%22%3A%22b+c%22%7D" in result.url


def test_the_queries_carry_the_slug() -> None:
    with respx.mock() as router:
        route = router.post(GQL_URL).mock(
            side_effect=[
                httpx.Response(200, json=_metadata()),
                httpx.Response(200, json=TOKEN),
            ]
        )
        run_extractor(TwitchExtractor, {"channel": "c", "clip": "MySlug"})
    first = json.loads(route.calls[0].request.read())["query"]
    second = json.loads(route.calls[1].request.read())
    assert 'clip(slug: "MySlug")' in first
    assert second[0]["variables"] == {"slug": "MySlug"}
    assert route.calls[0].request.headers["client-id"]


def test_over_the_limit_is_too_long_and_asks_nothing_more() -> None:
    result = _run(
        httpx.Response(200, json=_metadata(durationSeconds=601)), duration_limit=600
    )
    assert result == ExtractError(ErrorCode.CONTENT_TOO_LONG)


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        pytest.param(httpx.Response(500), ErrorCode.FETCH_FAIL, id="metadata status"),
        pytest.param(
            httpx.Response(200, text="nope"), ErrorCode.FETCH_FAIL, id="not json"
        ),
        pytest.param(
            httpx.Response(200, json={"data": {"clip": None}}),
            ErrorCode.FETCH_EMPTY,
            id="no clip",
        ),
        pytest.param(
            httpx.Response(200, json=_metadata(videoQualities=None)),
            ErrorCode.FETCH_EMPTY,
            id="no qualities",
        ),
        pytest.param(
            httpx.Response(200, json=_metadata(broadcaster=None)),
            ErrorCode.FETCH_EMPTY,
            id="no broadcaster",
        ),
    ],
)
def test_metadata_errors(metadata: httpx.Response, expected: ErrorCode) -> None:
    assert _run(metadata) == ExtractError(expected)


def test_token_failure_is_fetch_fail() -> None:
    result = _run(httpx.Response(200, json=_metadata()), httpx.Response(401))
    assert result == ExtractError(ErrorCode.FETCH_FAIL)
