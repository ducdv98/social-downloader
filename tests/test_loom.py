import httpx
import pytest
import respx
from support import options, run_extractor

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult
from social_downloader.extractors.loom import (
    GRAPHQL_URL,
    RAW_URL,
    TRANSCODED_URL,
    LoomExtractor,
)

ID = "a" * 32
TRANSCODED = TRANSCODED_URL.format(id=ID)
RAW = RAW_URL.format(id=ID)
MP4 = "https://cdn.loom.example/v.mp4?sig=1"
VTT = "https://cdn.loom.example/t.vtt?sig=1"


def test_transcoded_url_is_used_first() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.post(TRANSCODED).mock(
            return_value=httpx.Response(200, json={"url": MP4})
        )
        result = run_extractor(LoomExtractor, {"id": ID})
    assert result == ExtractResult(
        url=MP4, filename=f"loom_{ID}.mp4", audio_filename=f"loom_{ID}_audio"
    )


def test_raw_url_is_the_fallback() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.post(TRANSCODED).mock(
            return_value=httpx.Response(200, json={"url": "x.m3u8"})
        )
        raw = router.post(RAW).mock(return_value=httpx.Response(200, json={"url": MP4}))
        result = run_extractor(LoomExtractor, {"id": ID})
    assert isinstance(result, ExtractResult)
    assert result.url == MP4
    assert raw.calls[0].request.headers["referer"] == f"https://www.loom.com/share/{ID}"


def test_no_url_anywhere_is_empty() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.post(TRANSCODED).mock(return_value=httpx.Response(404))
        router.post(RAW).mock(side_effect=httpx.ConnectError("x"))
        result = run_extractor(LoomExtractor, {"id": ID})
    assert result == ExtractError(ErrorCode.FETCH_EMPTY)


def test_subtitles_are_fetched_only_when_asked() -> None:
    transcript = {"data": {"fetchVideoTranscript": {"captions_source_url": VTT}}}
    with respx.mock(assert_all_called=True) as router:
        router.post(TRANSCODED).mock(
            return_value=httpx.Response(200, json={"url": MP4})
        )
        router.post(GRAPHQL_URL).mock(return_value=httpx.Response(200, json=transcript))
        result = run_extractor(LoomExtractor, {"id": ID}, options(subtitle_lang="en"))
    assert isinstance(result, ExtractResult)
    assert result.subtitles_url == VTT


def test_a_missing_transcript_only_drops_the_subtitles() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.post(TRANSCODED).mock(
            return_value=httpx.Response(200, json={"url": MP4})
        )
        router.post(GRAPHQL_URL).mock(
            return_value=httpx.Response(200, json={"data": None})
        )
        result = run_extractor(LoomExtractor, {"id": ID}, options(subtitle_lang="en"))
    assert isinstance(result, ExtractResult)
    assert result.subtitles_url is None


@pytest.mark.parametrize("flag", [True])
def test_audio_is_not_supported(flag: bool) -> None:
    with respx.mock() as router:
        router.post(TRANSCODED).mock(
            return_value=httpx.Response(200, json={"url": MP4})
        )
        result = run_extractor(LoomExtractor, {"id": ID}, options(is_audio_only=flag))
    assert result == ExtractError(ErrorCode.AUDIO_NOT_SUPPORTED)
