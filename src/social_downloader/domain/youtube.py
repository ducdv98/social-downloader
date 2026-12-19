"""YouTube format selection, ported from cobalt's `youtube.js` (pure, no I/O).

yt-dlp gives a list of "formats": one file each, video only, audio only or both.
cobalt's rules decide which video file and which audio file to merge (ADR 0042).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from social_downloader.domain.errors import ErrorCode
from social_downloader.domain.options import (
    OutputAudioFormat,
    VideoQuality,
    YoutubeVideoCodec,
)

VIDEO_QUALITIES: Final = (144, 240, 360, 480, 720, 1080, 1440, 2160, 4320)
MAX_QUALITY: Final = 9000


@dataclass(frozen=True)
class CodecFamily:
    video_prefixes: tuple[str, ...]
    audio_prefix: str
    container: str
    best_audio: OutputAudioFormat


# cobalt `codecList`; yt-dlp spells VP9 `vp9` (WebM) or `vp09.xx` (MP4).
CODEC_FAMILIES: Final[Mapping[YoutubeVideoCodec, CodecFamily]] = {
    "h264": CodecFamily(("avc1",), "mp4a", "mp4", "m4a"),
    "av1": CodecFamily(("av01",), "opus", "webm", "opus"),
    "vp9": CodecFamily(("vp9", "vp09"), "opus", "webm", "opus"),
}


@dataclass(frozen=True)
class YtFormat:
    itag: str
    url: str
    video_codec: str | None
    audio_codec: str | None
    width: int
    height: int
    bitrate: float
    language: str | None
    original: bool
    drm: bool


@dataclass(frozen=True)
class Selection:
    codec: YoutubeVideoCodec
    video: YtFormat | None
    audio: YtFormat
    dub_language: str | None


def _codec(value: object) -> str | None:
    return value if isinstance(value, str) and value not in ("", "none") else None


def _number(value: object) -> float:
    return float(value) if isinstance(value, int | float) else 0.0


def normalize_formats(raw: Iterable[Mapping[str, Any]]) -> list[YtFormat]:
    """yt-dlp's format dicts as `YtFormat`s; only plain https files are kept.

    HLS and DASH-fragment formats (`m3u8_native`, `http_dash_segments`) are skipped:
    the internal tunnel reads whole files in `Range` chunks.
    """
    formats: list[YtFormat] = []
    for entry in raw:
        url = entry.get("url")
        if not isinstance(url, str) or entry.get("protocol") != "https":
            continue
        video, audio = _codec(entry.get("vcodec")), _codec(entry.get("acodec"))
        if video is None and audio is None:
            continue
        note = str(entry.get("format_note") or "").lower()
        formats.append(
            YtFormat(
                itag=str(entry.get("format_id", "")),
                url=url,
                video_codec=video,
                audio_codec=audio,
                width=int(_number(entry.get("width"))),
                height=int(_number(entry.get("height"))),
                bitrate=_number(entry.get("tbr")) or _number(entry.get("abr")),
                language=entry.get("language")
                if isinstance(entry.get("language"), str)
                else None,
                original="original" in note,
                drm=bool(entry.get("has_drm")),
            )
        )
    return formats


def normalize_quality(width: int, height: int) -> int:
    """The quality class of a size: the smallest ladder step above its short side."""
    shortest = min(width, height)
    return next((q for q in VIDEO_QUALITIES if q >= shortest), VIDEO_QUALITIES[-1])


def quality_number(quality: VideoQuality) -> int:
    return MAX_QUALITY if quality == "max" else int(quality)


def _matches(fmt: YtFormat, family: CodecFamily, *, video: bool) -> bool:
    if video:
        return (
            fmt.video_codec is not None
            and fmt.audio_codec is None
            and fmt.video_codec.startswith(family.video_prefixes)
        )
    return (
        fmt.audio_codec is not None
        and fmt.video_codec is None
        and fmt.audio_codec.startswith(family.audio_prefix)
    )


def choose(
    formats: Sequence[YtFormat],
    *,
    quality: int,
    codec: YoutubeVideoCodec,
    audio_only: bool,
    dub_lang: str | None,
) -> Selection | None:
    """cobalt's selection; None means `youtube.no_matching_format`.

    - Per codec family, video and audio files are sorted by bitrate, best first.
    - A family with no file gives way to the other modern one (av1, vp9), then h264.
    - Audio: the best file; a dubbed track's file gives way to the original track's
      best file, unless ``dub_lang`` names a dub.
    - Video: the best file when the asked quality is at least as big as the best one,
      else the first file of exactly that quality class, else the best file.
    """
    ordered = sorted(formats, key=lambda f: f.bitrate, reverse=True)
    videos = {
        c: [f for f in ordered if _matches(f, fam, video=True)]
        for c, fam in CODEC_FAMILIES.items()
    }
    audios = {
        c: [f for f in ordered if _matches(f, fam, video=False)]
        for c, fam in CODEC_FAMILIES.items()
    }

    def missing(c: YoutubeVideoCodec) -> bool:
        return (not audios[c]) if audio_only else (not videos[c] or not audios[c])

    # cobalt only asks for the best video and the best audio of a family, so a
    # family with a video but no audio would be "missing" for a merge as well.
    if missing(codec):
        if codec == "av1":
            codec = "vp9"
        elif codec == "vp9":
            codec = "av1"
        if missing(codec):
            codec = "h264"
    if missing(codec):
        return None

    candidates = audios[codec]
    audio = candidates[0]
    if audio.language and not audio.original and any(c.original for c in candidates):
        # the best file is a dub (a track with a language that is not the original)
        audio = next(c for c in candidates if c.original)

    dub_language: str | None = None
    if dub_lang:
        dub = next(
            (
                c
                for c in candidates
                if c.language and c.language.startswith(dub_lang) and not c.original
            ),
            None,
        )
        if dub is not None:
            audio, dub_language = dub, dub.language

    if audio_only:
        return Selection(codec, None, audio, dub_language)

    pool = videos[codec]
    best = pool[0]
    best_class = normalize_quality(best.width, best.height)
    if quality >= best_class:
        video = best
    else:
        video = next(
            (f for f in pool if normalize_quality(f.width, f.height) == quality), best
        )
    return Selection(codec, video, audio, dub_language)


# yt-dlp's message (lower-cased) -> our error. The first match wins, so the more
# specific texts come first.
_MESSAGE_ERRORS: Final[tuple[tuple[tuple[str, ...], ErrorCode], ...]] = (
    (("not a bot",), ErrorCode.YOUTUBE_LOGIN),
    (("drm",), ErrorCode.YOUTUBE_DRM),
    (
        ("confirm your age", "age-restricted", "inappropriate for some users"),
        ErrorCode.CONTENT_VIDEO_AGE,
    ),
    (("private video",), ErrorCode.CONTENT_VIDEO_PRIVATE),
    (
        ("in your country", "blocked it", "not made this video available"),
        ErrorCode.CONTENT_VIDEO_REGION,
    ),
    (
        ("live event will begin", "premieres in", "is live", "live stream"),
        ErrorCode.CONTENT_VIDEO_LIVE,
    ),
    (("429", "rate limit", "rate-limit", "too many requests"), ErrorCode.FETCH_RATE),
    (
        (
            "video unavailable",
            "this video is unavailable",
            "has been removed",
            "no longer available",
            "does not exist",
        ),
        ErrorCode.CONTENT_VIDEO_UNAVAILABLE,
    ),
)


def error_for_message(message: str) -> ErrorCode:
    text = message.lower()
    for needles, code in _MESSAGE_ERRORS:
        if any(needle in text for needle in needles):
            return code
    return ErrorCode.FETCH_FAIL
