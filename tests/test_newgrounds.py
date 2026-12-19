import json

import httpx
import pytest
import respx
from support import options, run_extractor

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult
from social_downloader.domain.filename import FilenameAttributes
from social_downloader.extractors.newgrounds import (
    AUDIO_URL,
    VIDEO_URL,
    NewgroundsExtractor,
)

SOURCES = {
    "720p": [{"src": "https://uploads.ungrounded.net/720.mp4", "type": "video/mp4"}],
    "360p": [{"src": "https://uploads.ungrounded.net/360.mp4", "type": "video/mp4"}],
}


def _video(
    sources: object = SOURCES, quality: str = "1080"
) -> ExtractResult | ExtractError:
    body = {"title": "My%20Movie", "author": "bob", "sources": sources}
    with respx.mock(assert_all_called=True) as router:
        route = router.get(VIDEO_URL.format(id="5")).mock(
            return_value=httpx.Response(200, json=body)
        )
        result = run_extractor(
            NewgroundsExtractor, {"id": "5"}, options(quality=quality)
        )
    assert route.calls[0].request.headers["x-requested-with"] == "XMLHttpRequest"
    return result


def test_video_takes_the_first_quality_when_the_wanted_one_is_missing() -> None:
    result = _video()
    assert isinstance(result, ExtractResult)
    assert result.url.endswith("720.mp4")
    assert result.needs_proxy
    assert result.filename_attributes == FilenameAttributes(
        service="newgrounds",
        id="5",
        title="My Movie",
        author="bob",
        resolution="720p",
        quality_label="720p",
    )


def test_video_takes_the_requested_quality() -> None:
    result = _video(quality="360")
    assert isinstance(result, ExtractResult)
    assert result.url.endswith("360.mp4")


def test_4k_is_asked_as_4k() -> None:
    sources = {"4k": [{"src": "https://u/4k.mp4", "type": "video/mp4"}], **SOURCES}
    result = _video(sources, quality="2160")
    assert isinstance(result, ExtractResult)
    assert result.url.endswith("4k.mp4")


@pytest.mark.parametrize(
    "sources",
    [
        pytest.param({}, id="no sources"),
        pytest.param(
            {"720p": [{"src": "https://u/a.flv", "type": "video/x-flv"}]},
            id="not mp4",
        ),
    ],
)
def test_video_without_a_usable_source_is_empty(sources: object) -> None:
    assert _video(sources) == ExtractError(ErrorCode.FETCH_EMPTY)


def test_missing_video_page_is_empty() -> None:
    with respx.mock() as router:
        router.get(VIDEO_URL.format(id="5")).mock(
            return_value=httpx.Response(404, text="<html>")
        )
        result = run_extractor(NewgroundsExtractor, {"id": "5"})
    assert result == ExtractError(ErrorCode.FETCH_EMPTY)


def _audio_page(params: dict[str, str]) -> str:
    inner = json.dumps(params)[1:-1]
    return f'<script>x({{"a":1,"params":{{{inner},"images":[]}});</script>'


def test_audio_is_audio_only_with_attributes() -> None:
    page = _audio_page(
        {
            "name": "Song%20One",
            "artist": "Band",
            "filename": "https://audio.ngfiles.com/a.mp3",
            "icon": "https://img/i.png?1",
        }
    )
    with respx.mock(assert_all_called=True) as router:
        router.get(AUDIO_URL.format(id="9")).mock(
            return_value=httpx.Response(200, text=page)
        )
        result = run_extractor(NewgroundsExtractor, {"audioId": "9"})
    assert isinstance(result, ExtractResult)
    assert result.url == "https://audio.ngfiles.com/a.mp3"
    assert result.is_audio_only
    assert result.best_audio == "mp3"
    assert result.filename_attributes == FilenameAttributes(
        service="newgrounds", id="9", title="Song One", author="Band"
    )


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        pytest.param("", ErrorCode.FETCH_FAIL, id="empty page"),
        pytest.param("<html>nothing</html>", ErrorCode.FETCH_EMPTY, id="no params"),
        pytest.param(
            _audio_page({"name": "x", "artist": "", "filename": "u", "icon": "i"}),
            ErrorCode.FETCH_EMPTY,
            id="missing artist",
        ),
    ],
)
def test_audio_errors(page: str, expected: ErrorCode) -> None:
    with respx.mock() as router:
        router.get(AUDIO_URL.format(id="9")).mock(
            return_value=httpx.Response(200, text=page)
        )
        result = run_extractor(NewgroundsExtractor, {"audioId": "9"})
    assert result == ExtractError(expected)
