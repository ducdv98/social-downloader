import httpx
import pytest
import respx
from support import run_extractor

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult
from social_downloader.extractors.pinterest import (
    PIN_URL,
    SHORT_URL,
    PinterestExtractor,
)

VIDEO = "https://v1.pinimg.com/videos/mc/720p/ab/cd.mp4"
JPG = "https://i.pinimg.com/originals/ab/cd.jpg"
GIF = "https://i.pinimg.com/originals/ab/cd.gif"


def _video_page() -> str:
    # An HLS playlist comes first in real pages; only the .mp4 counts.
    return (
        '{"url":"https://v1.pinimg.com/videos/mc/hls/ab.m3u8"},'
        f'{{"url":"{VIDEO}"}} <img src="{JPG}">'
    )


def _run(
    params: dict[str, str], page_id: str, response: httpx.Response
) -> ExtractResult | ExtractError:
    with respx.mock(assert_all_called=True) as router:
        router.get(PIN_URL.format(id=page_id)).mock(return_value=response)
        return run_extractor(PinterestExtractor, params)


def test_video_pin() -> None:
    result = _run({"id": "1"}, "1", httpx.Response(200, text=_video_page()))
    assert result == ExtractResult(
        url=VIDEO, filename="pinterest_1.mp4", audio_filename="pinterest_1_audio"
    )


def test_photo_pin() -> None:
    result = _run({"id": "1"}, "1", httpx.Response(200, text=f'<img src="{JPG}">'))
    assert result == ExtractResult(
        url=JPG,
        filename="pinterest_1.jpg",
        audio_filename="pinterest_1_audio",
        is_photo=True,
    )


def test_gif_pin() -> None:
    result = _run({"id": "1"}, "1", httpx.Response(200, text=f'<img src="{GIF}">'))
    assert isinstance(result, ExtractResult)
    assert result.url == GIF
    assert result.filename == "pinterest_1.gif"
    assert result.is_photo


def test_name_id_form_uses_the_part_after_the_dashes() -> None:
    result = _run({"id": "a-title--99"}, "99", httpx.Response(200, text=_video_page()))
    assert isinstance(result, ExtractResult)
    assert result.filename == "pinterest_99.mp4"


def test_short_link_is_resolved_through_its_redirect() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(SHORT_URL.format(short_link="abc")).mock(
            return_value=httpx.Response(
                302, headers={"location": "https://www.pinterest.com/pin/555/"}
            )
        )
        router.get(PIN_URL.format(id="555")).mock(
            return_value=httpx.Response(200, text=_video_page())
        )
        result = run_extractor(PinterestExtractor, {"shortLink": "abc"})
    assert isinstance(result, ExtractResult)
    assert result.filename == "pinterest_555.mp4"


def test_short_link_without_a_redirect_fails() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(SHORT_URL.format(short_link="abc")).mock(
            return_value=httpx.Response(404)
        )
        result = run_extractor(PinterestExtractor, {"shortLink": "abc"})
    assert result == ExtractError(ErrorCode.FETCH_FAIL)


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        pytest.param(
            httpx.Response(200, text='{"__typename": "PinNotFound"}'),
            ErrorCode.FETCH_EMPTY,
            id="not found",
        ),
        pytest.param(httpx.Response(200, text=""), ErrorCode.FETCH_FAIL, id="empty"),
        pytest.param(
            httpx.Response(200, text="<html>nothing</html>"),
            ErrorCode.FETCH_EMPTY,
            id="no media",
        ),
        pytest.param(
            httpx.ConnectError("boom"), ErrorCode.FETCH_FAIL, id="network failure"
        ),
    ],
)
def test_errors(response: httpx.Response | Exception, expected: ErrorCode) -> None:
    with respx.mock(assert_all_called=True) as router:
        route = router.get(PIN_URL.format(id="1"))
        if isinstance(response, Exception):
            route.mock(side_effect=response)
        else:
            route.mock(return_value=response)
        result = run_extractor(PinterestExtractor, {"id": "1"})
    assert result == ExtractError(expected)
