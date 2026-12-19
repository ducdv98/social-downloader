from collections.abc import Mapping, Sequence
from typing import Final

from social_downloader.domain.options import AudioBitrate, OutputAudioFormat

# `crypto` reads AES-128 encrypted HLS segments and `data` reads inline keys. Every
# input is our own http://127.0.0.1 URL, so `file` and friends stay off (ADR 0040).
PROTOCOL_WHITELIST: Final = "http,https,tcp,tls,crypto,data"
# cobalt `hlsExceptions`: HLS audio that must be re-encoded to fit the container.
HLS_EXCEPTIONS: Final = frozenset({"dailymotion", "vimeo", "rutube", "bsky", "youtube"})
MOVFLAGS: Final = "frag_keyframe+empty_moov"
MUXERS: Final[Mapping[str, str]] = {"mp4": "mp4", "webm": "webm", "mkv": "matroska"}

AUDIO_MUXERS: Final[Mapping[OutputAudioFormat, str]] = {
    "mp3": "mp3",
    "ogg": "ogg",
    "wav": "wav",
    "opus": "opus",
    "m4a": "ipod",
}
AUDIO_ENCODERS: Final[Mapping[OutputAudioFormat, str]] = {
    "mp3": "libmp3lame",
    "ogg": "libvorbis",
    "wav": "pcm_s16le",
    "opus": "libopus",
    "m4a": "aac",
}
GIF_FILTER: Final = (
    "scale=-1:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse"
)


def _input(url: str) -> list[str]:
    """One input group. The option applies only to the next -i (ADR 0014)."""
    return ["-protocol_whitelist", PROTOCOL_WHITELIST, "-i", url]


def _hls_audio(service: str, container: str) -> list[str]:
    """cobalt: HLS audio of an exception service is re-encoded, not copied."""
    if container == "webm" and service == "youtube":
        return ["-c:a", "libopus"]
    return ["-c:a", "aac", "-bsf:a", "aac_adtstoasc"]


def remux_args(
    urls: Sequence[str],
    *,
    container: str,
    subtitles_url: str | None,
    mute: bool = False,
    is_hls: bool = False,
    service: str = "",
) -> list[str] | None:
    if len(urls) > 2 or len(urls) < 1:
        return None

    if mute and len(urls) > 1:
        return None

    muxer = MUXERS.get(container)
    if muxer is None:
        return None

    # Inputs: the media first, then the subtitles as the last input.
    inputs = list(urls)
    if subtitles_url is not None:
        inputs.append(subtitles_url)

    args: list[str] = []
    for url in inputs:
        args.extend(_input(url))

    # Choices: the subtitles are input number len(urls), right after the media.
    if subtitles_url is not None:
        args += ["-map", f"{len(urls)}:s"]
        args += ["-c:s", "mov_text" if container == "mp4" else "webvtt"]

    if len(urls) == 2:
        args += ["-map", "0:v", "-map", "1:a"]
    else:
        # `?`: a video with no audio track is remuxed instead of failing.
        args += ["-map", "0:v:0", "-map", "0:a:0?"]

    args += ["-c:v", "copy"]
    if mute:
        args += ["-an"]
    elif is_hls and service in HLS_EXCEPTIONS:
        args += _hls_audio(service, container)
    else:
        args += ["-c:a", "copy"]

    if container == "mp4":
        args += ["-movflags", MOVFLAGS]

    # Output: the muxer name (matroska for mkv), written to stdout.
    args += ["-f", muxer, "pipe:1"]
    return args


def audio_args(
    url: str,
    *,
    fmt: OutputAudioFormat,
    bitrate: AudioBitrate,
    copy: bool,
) -> list[str]:
    args = _input(url) + ["-vn"]
    if copy:
        args += ["-c:a", "copy"]
    else:
        args += ["-c:a", AUDIO_ENCODERS[fmt], "-b:a", f"{bitrate}k"]
        if fmt == "mp3" and bitrate == "8":
            args += ["-ar", "12000"]
        if fmt == "opus":
            args += ["-vbr", "off"]

    if fmt == "m4a":
        args += ["-movflags", MOVFLAGS]
    args += ["-f", AUDIO_MUXERS[fmt], "pipe:1"]
    return args


def gif_args(url: str) -> list[str]:
    args = _input(url)
    args += ["-vf", GIF_FILTER]
    args += ["-loop", "0"]
    args += ["-f", "gif", "pipe:1"]
    return args
