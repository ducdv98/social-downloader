import html
import json
from pathlib import Path

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from support import options, run_extractor

from social_downloader.api.app import app
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult
from social_downloader.domain.filename import FilenameAttributes
from social_downloader.extractors.ok import VIDEO_URL, OkExtractor

VIDEOS: list[dict[str, object]] = [
    {"name": "mobile", "url": "https://vd.example/144.mp4"},
    {"name": "sd", "url": "https://vd.example/480.mp4"},
    {"name": "hd", "url": "https://vd.example/720.mp4"},
    {"name": "full", "url": "https://vd.example/1080.mp4", "disallowed": True},
]


def _page(
    *,
    as_object: bool = False,
    provider: str = "UPLOADED_ODKL",
    duration: float = 60,
    live: bool = False,
    videos: list[dict[str, object]] = VIDEOS,
    author: dict[str, str] | None = None,
    compilation: str | None = None,
) -> str:
    metadata: dict[str, object] = {
        "provider": provider,
        "movie": {"title": " My Clip ", "duration": duration, "is_live": live},
        "videos": videos,
        "author": author,
    }
    if compilation:
        metadata["compilationTitle"] = compilation
    # The current ok.ru sends the metadata as an object, older pages as a string.
    data_options = {
        "flashvars": {"metadata": metadata if as_object else json.dumps(metadata)}
    }
    escaped = html.escape(json.dumps(data_options), quote=True)
    return f'<div data-module="OKVideo" id="x" data-options="{escaped}" data-y="1">'


def _run(
    page: str | httpx.Response, **option_overrides: object
) -> ExtractResult | ExtractError:
    response = (
        page if isinstance(page, httpx.Response) else httpx.Response(200, text=page)
    )
    with respx.mock(assert_all_called=True) as router:
        router.get(VIDEO_URL.format(id="77")).mock(return_value=response)
        return run_extractor(OkExtractor, {"id": "77"}, options(**option_overrides))


def test_requested_quality_is_used() -> None:
    result = _run(_page(author={"name": "bob"}), quality="480")
    assert isinstance(result, ExtractResult)
    assert result.url.endswith("480.mp4")
    assert result.needs_proxy
    assert result.filename_attributes == FilenameAttributes(
        service="ok",
        id="77",
        title="My Clip",
        author="bob",
        resolution="480p",
        quality_label="480p",
    )


def test_missing_quality_takes_the_last_allowed_one() -> None:
    # 1080 is disallowed, so "max" (2160) and 1080 both fall back to 720.
    for quality in ("max", "1080"):
        result = _run(_page(), quality=quality)
        assert isinstance(result, ExtractResult)
        assert result.url.endswith("720.mp4")


def test_compilation_title_is_the_author_fallback() -> None:
    result = _run(_page(compilation="Playlist"))
    assert isinstance(result, ExtractResult)
    assert result.filename_attributes is not None
    assert result.filename_attributes.author == "Playlist"


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        pytest.param(_page(live=True), ErrorCode.CONTENT_VIDEO_LIVE, id="live"),
        pytest.param(
            _page(provider="USER_YOUTUBE"), ErrorCode.LINK_UNSUPPORTED, id="provider"
        ),
        pytest.param(_page(duration=10801), ErrorCode.CONTENT_TOO_LONG, id="too long"),
        pytest.param(_page(videos=[]), ErrorCode.FETCH_EMPTY, id="no videos"),
        pytest.param("<html>no player</html>", ErrorCode.FETCH_EMPTY, id="no player"),
        pytest.param("", ErrorCode.FETCH_FAIL, id="empty body"),
    ],
)
def test_errors(page: str, expected: ErrorCode) -> None:
    assert _run(page) == ExtractError(expected)


def test_duration_at_the_limit_is_fine() -> None:
    assert isinstance(_run(_page(duration=10800)), ExtractResult)


def test_audio_is_not_supported() -> None:
    assert _run(_page(), is_audio_only=True) == ExtractError(
        ErrorCode.AUDIO_NOT_SUPPORTED
    )


def test_network_failure_is_fetch_fail() -> None:
    with respx.mock() as router:
        router.get(VIDEO_URL.format(id="77")).mock(side_effect=httpx.ConnectError("x"))
        result = run_extractor(OkExtractor, {"id": "77"})
    assert result == ExtractError(ErrorCode.FETCH_FAIL)


# --- through POST /: the error context carries the limit in minutes ---


def test_too_long_answers_with_the_limit_in_minutes() -> None:
    with respx.mock() as router, TestClient(app) as client:
        router.get(VIDEO_URL.format(id="77")).mock(
            return_value=httpx.Response(200, text=_page(duration=99999))
        )
        response = client.post(
            "/",
            content=json.dumps({"url": "https://ok.ru/video/77"}).encode(),
            headers={"accept": "application/json", "content-type": "application/json"},
        )
    assert response.json() == {
        "status": "error",
        "error": {"code": "error.api.content.too_long", "context": {"limit": 180}},
    }


def test_metadata_as_an_object_and_a_null_is_live() -> None:
    page = _page(as_object=True).replace('"is_live": false', '"is_live": null')
    result = _run(page)
    assert isinstance(result, ExtractResult)
    assert result.url.endswith("720.mp4")


def test_video_page_works_after_an_empty_redirect() -> None:
    video_id = "7204071410346"
    url = VIDEO_URL.format(id=video_id)
    page = (Path(__file__).parent / "fixtures" / "ok" / f"{video_id}.html").read_text(
        encoding="utf-8"
    )
    redirected_url = f"{url}?redirected=1"
    media_url = "https://media.example/full.mp4"
    headers = {"accept": "application/json", "content-type": "application/json"}
    with respx.mock() as router, TestClient(app) as client:
        router.get(redirected_url).mock(return_value=httpx.Response(200, text=page))
        router.get(url).mock(
            side_effect=[
                httpx.Response(200, text=page),
                httpx.Response(302, headers={"location": redirected_url}),
            ]
        )
        router.get(media_url).mock(return_value=httpx.Response(200, content=b"video"))

        assert client.post("/", json={"url": url}, headers=headers).status_code == 200
        result = client.post("/", json={"url": url}, headers=headers).json()
        assert result["status"] == "tunnel", result
        assert client.get(result["url"]).content == b"video"
