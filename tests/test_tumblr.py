from typing import Any

import httpx
import respx
from support import run_extractor

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult
from social_downloader.domain.filename import FilenameAttributes
from social_downloader.extractors.tumblr import PERMALINK_URL, TumblrExtractor

MEDIA = "https://va.media.tumblr.com/x.mp4"


def _post(
    *content: dict[str, object], trail: list[object] | None = None
) -> dict[str, Any]:
    element = {"content": list(content), "trail": trail or []}
    return {"response": {"timeline": {"elements": [element]}}}


def _run(
    params: dict[str, str], domain: str, response: httpx.Response
) -> ExtractResult | ExtractError:
    with respx.mock(assert_all_called=True) as router:
        route = router.get(
            url__startswith=PERMALINK_URL.format(domain=domain, id=params["id"])
        ).mock(return_value=response)
        result = run_extractor(TumblrExtractor, params)
    assert route.call_count == 1
    assert route.calls[0].request.url.params["api_key"]
    return result


def test_video_post_keeps_the_plain_filename() -> None:
    body = _post({"type": "video", "provider": "tumblr", "media": {"url": MEDIA}})
    result = _run(
        {"id": "7", "user": "bob", "subdomain": "www"},
        "bob.tumblr.com",
        httpx.Response(200, json=body),
    )
    assert result == ExtractResult(
        url=MEDIA, filename="tumblr_7.mp4", audio_filename="tumblr_7_audio"
    )


def test_blog_subdomain_names_the_blog() -> None:
    body = _post({"type": "video", "provider": "tumblr", "media": {"url": MEDIA}})
    result = _run(
        {"id": "7", "subdomain": "alice"},
        "alice.tumblr.com",
        httpx.Response(200, json=body),
    )
    assert isinstance(result, ExtractResult)


def test_audio_post_carries_filename_attributes() -> None:
    body = _post(
        {
            "type": "audio",
            "provider": "tumblr",
            "media": {"url": "https://a.tumblr.com/s.mp3"},
            "title": "Song",
            "artist": "Band",
        }
    )
    result = _run(
        {"id": "7", "user": "bob", "subdomain": ""},
        "bob.tumblr.com",
        httpx.Response(200, json=body),
    )
    assert isinstance(result, ExtractResult)
    assert result.is_audio_only
    assert result.best_audio == "mp3"
    assert result.filename_attributes == FilenameAttributes(
        service="tumblr", id="7", title="Song", author="Band"
    )


def test_media_inside_the_reblog_trail_is_found() -> None:
    video = {"type": "video", "provider": "tumblr", "media": {"url": MEDIA}}
    body = _post({"type": "text"}, trail=[{"content": [video]}])
    result = _run(
        {"id": "7", "user": "bob", "subdomain": "www"},
        "bob.tumblr.com",
        httpx.Response(200, json=body),
    )
    assert isinstance(result, ExtractResult)
    assert result.url == MEDIA


def test_external_video_is_unsupported() -> None:
    body = _post({"type": "video", "provider": "youtube", "media": {"url": MEDIA}})
    result = _run(
        {"id": "7", "user": "bob", "subdomain": "www"},
        "bob.tumblr.com",
        httpx.Response(200, json=body),
    )
    assert result == ExtractError(ErrorCode.LINK_UNSUPPORTED)


def test_missing_post_is_empty() -> None:
    result = _run(
        {"id": "7", "user": "bob", "subdomain": "www"},
        "bob.tumblr.com",
        httpx.Response(404, json={"meta": {"status": 404}}),
    )
    assert result == ExtractError(ErrorCode.FETCH_EMPTY)


def test_nested_subdomain_is_unsupported_without_a_request() -> None:
    with respx.mock():
        result = run_extractor(TumblrExtractor, {"id": "7", "subdomain": "a.b"})
    assert result == ExtractError(ErrorCode.LINK_UNSUPPORTED)
