# ruff: noqa: E501
import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
from support import options
from test_internal_ffmpeg import (  # noqa: F401  (fixtures are used by name)
    Cdn,
    _run,
    _streams,
    cdn,
    fresh,
    needs_ffmpeg,
)

from social_downloader.domain.action import DecideOptions, TunnelPlan, decide
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult
from social_downloader.domain.filename import FilenameAttributes
from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.extractors.youtube import (
    YoutubeExtractor,
    YoutubeFetchError,
)
from social_downloader.infra.cookies import CookieStore

VIDEO_ID = "jNQXAC9IVRw"


def _fmt(itag: str, **fields: Any) -> dict[str, Any]:
    return {
        "format_id": itag,
        "url": f"https://gv.example/{itag}",
        "protocol": "https",
        "vcodec": "none",
        "acodec": "none",
        **fields,
    }


def _info(**overrides: Any) -> dict[str, Any]:
    info: dict[str, Any] = {
        "id": VIDEO_ID,
        "title": " Me at the zoo ",
        "channel": "jawed",
        "duration": 19,
        "is_live": False,
        "formats": [
            _fmt("137", vcodec="avc1.640028", height=1080, width=1920, tbr=4000),
            _fmt("136", vcodec="avc1.4d401f", height=720, width=1280, tbr=2000),
            _fmt("248", vcodec="vp9", height=1080, width=1920, tbr=3000),
            _fmt(
                "140",
                acodec="mp4a.40.2",
                tbr=128,
                language="en",
                format_note="original",
            ),
            _fmt(
                "140-de",
                acodec="mp4a.40.2",
                tbr=135,
                language="de",
                format_note="German",
            ),
            _fmt("251", acodec="opus", tbr=130),
        ],
        "subtitles": {
            "en": [
                {"ext": "srv3", "url": "https://s/en.srv3"},
                {"ext": "vtt", "url": "https://s/en.vtt"},
            ],
            "en-GB": [{"ext": "vtt", "url": "https://s/gb.vtt"}],
            "de": [{"ext": "vtt", "url": "https://s/de.vtt"}],
        },
    }
    info.update(overrides)
    return info


def _run_extract(
    info: dict[str, Any] | str,
    params: dict[str, str] | None = None,
    cookies: CookieStore | None = None,
    seen: list[tuple[str, str | None]] | None = None,
    **option_overrides: Any,
) -> ExtractResult | ExtractError:
    def fetch(video_id: str, cookie: str | None) -> dict[str, Any]:
        if seen is not None:
            seen.append((video_id, cookie))
        if isinstance(info, str):
            raise YoutubeFetchError(info)
        return info

    async def scenario() -> ExtractResult | ExtractError:
        async with httpx.AsyncClient() as client:
            extractor = YoutubeExtractor(client, cookies or CookieStore(), fetch)
            return await extractor.extract(
                params or {"id": VIDEO_ID}, options(**option_overrides)
            )

    return asyncio.run(scenario())


def test_a_video_is_two_urls_to_merge() -> None:
    result = _run_extract(_info())
    assert isinstance(result, ExtractResult)
    assert result.url == "https://gv.example/137"
    assert result.audio_url == "https://gv.example/140"
    assert result.filename == f"youtube_{VIDEO_ID}.mp4"
    assert result.is_hls is False
    assert result.filename_attributes == FilenameAttributes(
        service="youtube",
        id=VIDEO_ID,
        title="Me at the zoo",
        author="jawed",
        resolution="1920x1080",
        quality_label="1080p",
        extension="mp4",
        youtube_format="h264",
        youtube_dub_name=None,
    )


def test_codec_and_container_options() -> None:
    result = _run_extract(_info(), youtube_codec="vp9", youtube_container="auto")
    assert isinstance(result, ExtractResult)
    assert result.url == "https://gv.example/248"
    assert result.audio_url == "https://gv.example/251"
    assert result.filename.endswith(".webm")
    result = _run_extract(_info(), youtube_container="mkv")
    assert isinstance(result, ExtractResult)
    assert result.filename.endswith(".mkv")


def test_quality_option() -> None:
    result = _run_extract(_info(), quality="720")
    assert isinstance(result, ExtractResult)
    assert result.url == "https://gv.example/136"
    assert result.filename_attributes is not None
    assert result.filename_attributes.quality_label == "720p"


def test_audio_only_takes_opus() -> None:
    result = _run_extract(_info(), is_audio_only=True)
    assert isinstance(result, ExtractResult)
    assert result.is_audio_only is True
    assert result.url == "https://gv.example/251"
    assert result.best_audio == "opus"
    assert result.audio_url is None


def test_the_id_is_cut_to_eleven_characters() -> None:
    seen: list[tuple[str, str | None]] = []
    _run_extract(_info(), {"id": VIDEO_ID + "garbage"}, seen=seen)
    assert seen == [(VIDEO_ID, None)]


def test_the_cookie_of_the_store_is_handed_to_yt_dlp(tmp_path: Path) -> None:
    import json

    path = tmp_path / "cookies.json"
    path.write_text(json.dumps({"youtube": ["SID=abc; HSID=def"]}))
    seen: list[tuple[str, str | None]] = []
    _run_extract(_info(), cookies=CookieStore.load(path), seen=seen)
    assert seen == [(VIDEO_ID, "SID=abc; HSID=def")]


def test_yt_dlp_is_limited_to_the_visionos_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR 0051: yt-dlp's default client mix returns TVHTML5 URLs that YouTube rejects
    with 403 from a datacenter IP, and they shadow the working VisionOS URLs."""
    import http.cookiejar

    import yt_dlp

    from social_downloader.extractors.youtube import ytdlp_fetch

    seen: list[dict[str, Any]] = []

    class FakeYoutubeDL:
        def __init__(self, params: dict[str, Any]) -> None:
            seen.append(params)
            self.cookiejar = http.cookiejar.CookieJar()

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *exc: object) -> None:
            return None

        def extract_info(self, url: str, download: bool) -> dict[str, Any]:
            return _info()

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYoutubeDL)

    assert ytdlp_fetch(VIDEO_ID, None)["id"] == VIDEO_ID
    assert seen[0]["extractor_args"] == {"youtube": {"player_client": ["visionos"]}}


# --- subtitles and dubs (ticket 13) -------------------------------------------------


def test_subtitles_are_the_manual_vtt_track_of_the_language() -> None:
    result = _run_extract(_info(), subtitle_lang="en")
    assert isinstance(result, ExtractResult)
    assert result.subtitles_url == "https://s/en.vtt"
    assert result.metadata.sublanguage == "en"


def test_a_region_language_matches_by_prefix() -> None:
    result = _run_extract(_info(), subtitle_lang="en-GB")
    assert isinstance(result, ExtractResult)
    assert result.subtitles_url == "https://s/gb.vtt"
    assert result.metadata.sublanguage == "en-GB"


def test_no_subtitles_for_a_missing_language_or_when_not_asked() -> None:
    for lang in ("ja", None):
        result = _run_extract(_info(), subtitle_lang=lang)
        assert isinstance(result, ExtractResult)
        assert result.subtitles_url is None
        assert result.metadata.sublanguage is None


def test_a_dub_language_changes_the_audio_and_the_filename() -> None:
    result = _run_extract(_info(), youtube_dub_lang="de")
    assert isinstance(result, ExtractResult)
    assert result.audio_url == "https://gv.example/140-de"
    assert result.filename_attributes is not None
    assert result.filename_attributes.youtube_dub_name == "de"


def test_the_filename_carries_the_codec_and_the_dub() -> None:
    from social_downloader.domain.filename import create_filename

    result = _run_extract(_info(), youtube_dub_lang="de")
    assert isinstance(result, ExtractResult) and result.filename_attributes
    classic = create_filename(
        result.filename_attributes, "classic", is_audio_only=False, is_audio_muted=False
    )
    assert classic == f"youtube_{VIDEO_ID}_1920x1080_h264_de.mp4"
    muted = create_filename(
        result.filename_attributes, "classic", is_audio_only=False, is_audio_muted=True
    )
    assert muted == f"youtube_{VIDEO_ID}_1920x1080_h264_mute.mp4"  # no dub when muted


# --- errors ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("info", "code"),
    [
        (_info(is_live=True), ErrorCode.CONTENT_VIDEO_LIVE),
        (_info(live_status="is_upcoming"), ErrorCode.CONTENT_VIDEO_LIVE),
        (_info(duration=10_801), ErrorCode.CONTENT_TOO_LONG),
        (_info(id="otherVideoId"), ErrorCode.FETCH_FAIL),
        (_info(formats=[]), ErrorCode.YOUTUBE_NO_MATCHING_FORMAT),
        (
            _info(formats=[_fmt("137", vcodec="avc1", height=720, width=1280, has_drm=True), _fmt("140", acodec="mp4a.40.2", tbr=1)]),
            ErrorCode.YOUTUBE_DRM,
        ),
        ("Sign in to confirm you’re not a bot", ErrorCode.YOUTUBE_LOGIN),
        ("Sign in to confirm your age", ErrorCode.CONTENT_VIDEO_AGE),
        ("Private video", ErrorCode.CONTENT_VIDEO_PRIVATE),
        ("not made this video available in your country", ErrorCode.CONTENT_VIDEO_REGION),
        ("Video unavailable", ErrorCode.CONTENT_VIDEO_UNAVAILABLE),
        ("HTTP Error 429: Too Many Requests", ErrorCode.FETCH_RATE),
        ("who knows", ErrorCode.FETCH_FAIL),
    ],
    ids=[
        "live", "upcoming", "too long", "stub video", "no formats", "drm", "bot",
        "age", "private", "region", "unavailable", "rate", "unknown",
    ],
)  # fmt: skip
def test_errors(info: dict[str, Any] | str, code: ErrorCode) -> None:
    result = _run_extract(info)
    assert isinstance(result, ExtractError)
    assert result.code == code


def test_a_slow_extraction_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    from social_downloader.extractors import youtube as module

    monkeypatch.setattr(module, "EXTRACT_TIMEOUT_SECONDS", 0.05)

    def slow(video_id: str, cookie: str | None) -> dict[str, Any]:
        time.sleep(0.3)
        return _info()

    async def scenario() -> ExtractResult | ExtractError:
        async with httpx.AsyncClient() as client:
            return await YoutubeExtractor(client, CookieStore(), slow).extract(
                {"id": VIDEO_ID}, options()
            )

    result = asyncio.run(scenario())
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_FAIL


# --- the decider and the real tunnel ------------------------------------------------


def _decide(result: ExtractResult, **overrides: Any) -> Any:
    values: dict[str, Any] = {
        "convert_gif": True,
        "download_mode": "auto",
        "audio_format": "mp3",
        "audio_bitrate": "128",
        "always_proxy": False,
        "local_processing": "disabled",
    }
    values.update(overrides)
    return decide(result, DecideOptions(**values))


def test_a_youtube_video_is_a_merge_plan_and_audio_a_proxy_plan() -> None:
    video = _run_extract(_info())
    assert isinstance(video, ExtractResult)
    plan = _decide(video)
    assert isinstance(plan, TunnelPlan)
    assert plan.processing == "merge"
    assert plan.urls == ("https://gv.example/137", "https://gv.example/140")

    audio = _run_extract(_info(), is_audio_only=True)
    assert isinstance(audio, ExtractResult)
    plan = _decide(audio, download_mode="audio", audio_format="best")
    assert isinstance(plan, TunnelPlan)
    assert plan.processing == "proxy"
    assert plan.filename == f"youtube_{VIDEO_ID}_audio.opus"


def test_mute_mode_takes_only_the_video() -> None:
    video = _run_extract(_info())
    assert isinstance(video, ExtractResult)
    plan = _decide(video, download_mode="mute")
    assert isinstance(plan, TunnelPlan)
    assert plan.processing == "proxy"  # cobalt: two urls and not HLS means proxy
    assert plan.urls == ("https://gv.example/137",)


@needs_ffmpeg
def test_a_youtube_merge_is_read_in_chunks_and_played(
    fresh: Cdn,  # noqa: F811
    tmp_path: Path,
) -> None:
    info = _info(
        formats=[
            _fmt("137", vcodec="avc1.640028", height=48, width=64, tbr=1000,
                 url=f"{fresh.base}/v.mp4"),
            _fmt("140", acodec="mp4a.40.2", tbr=100, url=f"{fresh.base}/a.m4a"),
        ]
    )  # fmt: skip
    result = _run_extract(info)
    assert isinstance(result, ExtractResult)
    plan = _decide(result)
    assert isinstance(plan, TunnelPlan)
    record = TunnelRecord(
        plan=plan, service="youtube", headers={"cookie": "session=abc"}
    )
    response, body, left = _run(record)
    assert response.status_code == 200
    assert _streams(body, tmp_path) == ["audio:aac", "video:mpeg4"]
    assert left == 0
    heads = [h for _, h in fresh.requests if h.get("method") == "HEAD"]
    assert len(heads) >= 2  # both tracks were sized first: the chunked path
