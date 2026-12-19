# ruff: noqa: E501
"""cobalt's YouTube format selection on made-up yt-dlp formats."""

from typing import Any

import pytest

from social_downloader.domain.errors import ErrorCode
from social_downloader.domain.youtube import (
    YtFormat,
    choose,
    error_for_message,
    normalize_formats,
    normalize_quality,
    quality_number,
)


def _raw(
    itag: str,
    *,
    video: str | None = None,
    audio: str | None = None,
    height: int = 0,
    width: int = 0,
    tbr: float = 100,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "format_id": itag,
        "url": f"https://gv.example/{itag}",
        "protocol": "https",
        "vcodec": video or "none",
        "acodec": audio or "none",
        "height": height or None,
        "width": width or None,
        "tbr": tbr,
        **extra,
    }


def _video(itag: str, codec: str, height: int, tbr: float) -> dict[str, Any]:
    return _raw(itag, video=codec, height=height, width=height * 16 // 9, tbr=tbr)


def _audio(itag: str, codec: str, tbr: float, **extra: Any) -> dict[str, Any]:
    return _raw(itag, audio=codec, tbr=tbr, **extra)


FORMATS = normalize_formats(
    [
        _video("137", "avc1.640028", 1080, 4000),
        _video("136", "avc1.4d401f", 720, 2000),
        _video("135", "avc1.4d401e", 480, 1000),
        _video("248", "vp9", 1080, 3000),
        _video("247", "vp9", 720, 1500),
        _video("399", "av01.0.08M.08", 1080, 2500),
        _audio("140", "mp4a.40.2", 128),
        _audio("251", "opus", 130),
    ]
)


def _ids(selection: object) -> tuple[str | None, str]:
    from social_downloader.domain.youtube import Selection

    assert isinstance(selection, Selection)
    return (selection.video.itag if selection.video else None, selection.audio.itag)


# --- normalising -------------------------------------------------------------------


def test_normalize_keeps_only_https_files_with_a_codec() -> None:
    formats = normalize_formats(
        [
            _video("a", "avc1.1", 720, 1),
            {**_video("b", "avc1.1", 720, 1), "protocol": "m3u8_native"},
            {**_video("c", "avc1.1", 720, 1), "protocol": "http_dash_segments"},
            {
                "format_id": "d",
                "protocol": "https",
                "vcodec": "none",
                "acodec": "none",
                "url": "x",
            },
            {"format_id": "e", "protocol": "https", "vcodec": "avc1", "acodec": "none"},
        ]
    )
    assert [f.itag for f in formats] == ["a"]


def test_normalize_reads_language_original_and_drm() -> None:
    (fmt,) = normalize_formats(
        [
            _audio(
                "140",
                "mp4a.40.2",
                128,
                language="en",
                format_note="English original (default), medium",
                has_drm=True,
            )
        ]
    )
    assert fmt.language == "en"
    assert fmt.original is True
    assert fmt.drm is True


@pytest.mark.parametrize(
    ("width", "height", "expected"),
    [
        (1920, 1080, 1080),
        (1280, 720, 720),
        (1080, 1920, 1080),
        (854, 480, 480),
        (1000, 562, 720),
        (7680, 4320, 4320),
        (100, 100, 144),
    ],
)
def test_normalize_quality_uses_the_short_side(
    width: int, height: int, expected: int
) -> None:
    assert normalize_quality(width, height) == expected


def test_quality_number() -> None:
    assert quality_number("max") == 9000
    assert quality_number("720") == 720


# --- choosing ----------------------------------------------------------------------


def test_h264_gets_the_best_h264_video_and_m4a_audio() -> None:
    selection = choose(
        FORMATS, quality=1080, codec="h264", audio_only=False, dub_lang=None
    )
    assert _ids(selection) == ("137", "140")


def test_vp9_and_av1_pair_with_opus() -> None:
    assert _ids(
        choose(FORMATS, quality=1080, codec="vp9", audio_only=False, dub_lang=None)
    ) == ("248", "251")
    assert _ids(
        choose(FORMATS, quality=1080, codec="av1", audio_only=False, dub_lang=None)
    ) == ("399", "251")


def test_a_smaller_quality_picks_that_class() -> None:
    assert _ids(
        choose(FORMATS, quality=720, codec="h264", audio_only=False, dub_lang=None)
    ) == ("136", "140")
    assert _ids(
        choose(FORMATS, quality=480, codec="h264", audio_only=False, dub_lang=None)
    ) == ("135", "140")


def test_a_quality_nobody_has_falls_back_to_the_best() -> None:
    assert _ids(
        choose(FORMATS, quality=360, codec="h264", audio_only=False, dub_lang=None)
    ) == ("137", "140")


def test_a_bigger_quality_than_the_best_gives_the_best() -> None:
    assert _ids(
        choose(FORMATS, quality=2160, codec="vp9", audio_only=False, dub_lang=None)
    ) == ("248", "251")
    assert _ids(
        choose(FORMATS, quality=9000, codec="h264", audio_only=False, dub_lang=None)
    ) == ("137", "140")


def test_a_missing_av1_falls_to_vp9_then_h264() -> None:
    no_av1 = [f for f in FORMATS if not (f.video_codec or "").startswith("av01")]
    assert _ids(
        choose(no_av1, quality=1080, codec="av1", audio_only=False, dub_lang=None)
    ) == ("248", "251")
    only_h264 = [f for f in FORMATS if f.itag in {"137", "136", "135", "140"}]
    selection = choose(
        only_h264, quality=1080, codec="av1", audio_only=False, dub_lang=None
    )
    assert selection is not None and selection.codec == "h264"


def test_a_missing_vp9_falls_to_av1() -> None:
    no_vp9 = [f for f in FORMATS if not (f.video_codec or "").startswith("vp9")]
    selection = choose(
        no_vp9, quality=1080, codec="vp9", audio_only=False, dub_lang=None
    )
    assert selection is not None and selection.codec == "av1"


def test_no_video_at_all_is_no_match() -> None:
    audio_only = [f for f in FORMATS if f.video_codec is None]
    assert (
        choose(audio_only, quality=1080, codec="h264", audio_only=False, dub_lang=None)
        is None
    )
    assert (
        choose([], quality=1080, codec="h264", audio_only=True, dub_lang=None) is None
    )


def test_audio_only_needs_no_video() -> None:
    audio_only = [f for f in FORMATS if f.video_codec is None]
    selection = choose(
        audio_only, quality=1080, codec="vp9", audio_only=True, dub_lang=None
    )
    assert selection is not None
    assert selection.video is None
    assert selection.audio.itag == "251"


def test_formats_with_both_video_and_audio_are_ignored() -> None:
    muxed = normalize_formats(
        [_raw("18", video="avc1.42", audio="mp4a.40.2", height=360, width=640)]
    )
    assert (
        choose(muxed, quality=360, codec="h264", audio_only=False, dub_lang=None)
        is None
    )


# --- dubbed audio ------------------------------------------------------------------

DUBS = normalize_formats(
    [
        _video("137", "avc1.640028", 1080, 4000),
        _audio(
            "140-en",
            "mp4a.40.2",
            130,
            language="en",
            format_note="English original (default)",
        ),
        _audio("140-de", "mp4a.40.2", 135, language="de", format_note="German"),
        _audio("140-fr", "mp4a.40.2", 120, language="fr", format_note="French"),
    ]
)


def test_a_louder_dub_does_not_replace_the_original_track() -> None:
    selection = choose(
        DUBS, quality=1080, codec="h264", audio_only=False, dub_lang=None
    )
    assert selection is not None
    assert selection.audio.itag == "140-en"
    assert selection.dub_language is None


def test_a_dub_is_used_when_the_language_is_asked_for() -> None:
    selection = choose(
        DUBS, quality=1080, codec="h264", audio_only=False, dub_lang="fr"
    )
    assert selection is not None
    assert selection.audio.itag == "140-fr"
    assert selection.dub_language == "fr"


def test_asking_for_the_original_language_gives_no_dub() -> None:
    selection = choose(
        DUBS, quality=1080, codec="h264", audio_only=False, dub_lang="en"
    )
    assert selection is not None
    assert selection.audio.itag == "140-en"
    assert selection.dub_language is None


def test_an_unknown_dub_language_is_ignored() -> None:
    selection = choose(
        DUBS, quality=1080, codec="h264", audio_only=False, dub_lang="ja"
    )
    assert selection is not None
    assert selection.audio.itag == "140-en"


# --- error messages ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "code"),
    [
        (
            "ERROR: [youtube] x: Sign in to confirm you’re not a bot. This helps",
            ErrorCode.YOUTUBE_LOGIN,
        ),
        (
            "Sign in to confirm your age. This video may be inappropriate",
            ErrorCode.CONTENT_VIDEO_AGE,
        ),
        (
            "[youtube] x: Private video. Sign in if you've been granted access",
            ErrorCode.CONTENT_VIDEO_PRIVATE,
        ),
        (
            "The uploader has not made this video available in your country",
            ErrorCode.CONTENT_VIDEO_REGION,
        ),
        (
            "Video unavailable. This video contains content from X, who has blocked it",
            ErrorCode.CONTENT_VIDEO_REGION,
        ),
        ("This live event will begin in 2 hours.", ErrorCode.CONTENT_VIDEO_LIVE),
        ("HTTP Error 429: Too Many Requests", ErrorCode.FETCH_RATE),
        ("Video unavailable", ErrorCode.CONTENT_VIDEO_UNAVAILABLE),
        (
            "This video has been removed by the uploader",
            ErrorCode.CONTENT_VIDEO_UNAVAILABLE,
        ),
        ("something nobody expected", ErrorCode.FETCH_FAIL),
        ("", ErrorCode.FETCH_FAIL),
    ],
)
def test_error_for_message(message: str, code: ErrorCode) -> None:
    assert error_for_message(message) == code


def test_ytformat_is_hashable_and_frozen() -> None:
    fmt = YtFormat("1", "u", "avc1", None, 1, 1, 1.0, None, False, False)
    assert hash(fmt) == hash(fmt)
