"""remux_args, audio_args and gif_args: pure, so no ffmpeg is needed here.

cobalt: stream/ffmpeg.js lines 99-153 (`remux`, which also serves `mute`). The
deviations are in ADR 0014 and 0040: a `-protocol_whitelist` per input and no
`-headers` (the internal tunnel adds the headers), `-map 0:a:0?`, no `faststart`,
and only three containers.

audio_args: cobalt's `convertAudio` (stream/ffmpeg.js lines 155-190). The deviations
are in ADR 0016: an explicit encoder for every format, and the m4a movflags that
cobalt's `'mp4a'` typo never adds.

gif_args: cobalt's `convertGif` (stream/ffmpeg.js lines 192-209), with our input
group in front (ADR 0014).
"""

from collections.abc import Mapping
from typing import Any, get_args

import pytest

from social_downloader.domain.options import AudioBitrate, OutputAudioFormat
from social_downloader.infra.ffmpeg_args import (
    AUDIO_ENCODERS,
    AUDIO_MUXERS,
    GIF_FILTER,
    MOVFLAGS,
    MUXERS,
    PROTOCOL_WHITELIST,
    audio_args,
    gif_args,
    remux_args,
)

VIDEO = "https://cdn.example/v.mp4"
AUDIO = "https://cdn.example/a.m4a"
SUBS = "https://cdn.example/s.vtt"

# One input group, as ffmpeg needs it: the input options come before their -i.
WL = ["-protocol_whitelist", "http,https,tcp,tls,crypto,data"]
IN_VIDEO = [*WL, "-i", VIDEO]
IN_AUDIO = [*WL, "-i", AUDIO]
IN_SUBS = [*WL, "-i", SUBS]

COPY = ["-c:v", "copy", "-c:a", "copy"]
FRAG = ["-movflags", "frag_keyframe+empty_moov"]


# --- constants ------------------------------------------------------------------------


def test_protocol_whitelist_has_no_local_protocols() -> None:
    # `file`, `pipe`, `concat`, `subfile`... would let a playlist read local data.
    assert PROTOCOL_WHITELIST == "http,https,tcp,tls,crypto,data"


def test_movflags_have_no_faststart() -> None:
    # faststart rewrites the finished file, which a pipe can't do (ADR 0014).
    assert MOVFLAGS == "frag_keyframe+empty_moov"


def test_muxers() -> None:
    assert dict(MUXERS) == {"mp4": "mp4", "webm": "webm", "mkv": "matroska"}


# --- remux_args: the arguments --------------------------------------------------------

# (urls, container, subtitles_url, expected args)
REMUX_CASES = [
    pytest.param(
        [VIDEO],
        "mp4",
        None,
        [
            *IN_VIDEO,
            "-map", "0:v:0", "-map", "0:a:0?",
            *COPY, *FRAG,
            "-f", "mp4", "pipe:1",
        ],
        id="remux mp4",
    ),
    pytest.param(
        [VIDEO, AUDIO],
        "mp4",
        None,
        [
            *IN_VIDEO, *IN_AUDIO,
            "-map", "0:v", "-map", "1:a",
            *COPY, *FRAG,
            "-f", "mp4", "pipe:1",
        ],
        id="merge mp4",
    ),
    pytest.param(
        [VIDEO],
        "mp4",
        SUBS,
        [
            *IN_VIDEO, *IN_SUBS,
            "-map", "1:s", "-c:s", "mov_text",
            "-map", "0:v:0", "-map", "0:a:0?",
            *COPY, *FRAG,
            "-f", "mp4", "pipe:1",
        ],
        id="remux mp4 with subtitles: input 1, mov_text",
    ),
    pytest.param(
        [VIDEO, AUDIO],
        "mp4",
        SUBS,
        [
            *IN_VIDEO, *IN_AUDIO, *IN_SUBS,
            "-map", "2:s", "-c:s", "mov_text",
            "-map", "0:v", "-map", "1:a",
            *COPY, *FRAG,
            "-f", "mp4", "pipe:1",
        ],
        id="merge mp4 with subtitles: input 2",
    ),
    pytest.param(
        [VIDEO],
        "webm",
        None,
        [
            *IN_VIDEO,
            "-map", "0:v:0", "-map", "0:a:0?",
            *COPY,
            "-f", "webm", "pipe:1",
        ],
        id="webm: no movflags",
    ),
    pytest.param(
        [VIDEO],
        "webm",
        SUBS,
        [
            *IN_VIDEO, *IN_SUBS,
            "-map", "1:s", "-c:s", "webvtt",
            "-map", "0:v:0", "-map", "0:a:0?",
            *COPY,
            "-f", "webm", "pipe:1",
        ],
        id="webm with subtitles: webvtt",
    ),
    pytest.param(
        [VIDEO, AUDIO],
        "mkv",
        None,
        [
            *IN_VIDEO, *IN_AUDIO,
            "-map", "0:v", "-map", "1:a",
            *COPY,
            "-f", "matroska", "pipe:1",
        ],
        id="mkv: the muxer is called matroska, no movflags",
    ),
    pytest.param(
        [VIDEO],
        "mkv",
        SUBS,
        [
            *IN_VIDEO, *IN_SUBS,
            "-map", "1:s", "-c:s", "webvtt",
            "-map", "0:v:0", "-map", "0:a:0?",
            *COPY,
            "-f", "matroska", "pipe:1",
        ],
        id="mkv with subtitles: webvtt",
    ),
]  # fmt: skip


@pytest.mark.parametrize(
    ("urls", "container", "subtitles_url", "expected"), REMUX_CASES
)
def test_remux_args(
    urls: list[str],
    container: str,
    subtitles_url: str | None,
    expected: list[str],
) -> None:
    args = remux_args(urls, container=container, subtitles_url=subtitles_url)
    assert args == expected


@pytest.mark.parametrize(
    ("urls", "container", "subtitles_url", "expected"), REMUX_CASES
)
def test_every_input_has_its_own_whitelist(
    urls: list[str],
    container: str,
    subtitles_url: str | None,
    expected: list[str],
) -> None:
    # Input options apply only to the next -i, so one whitelist per -i, and it
    # must come before that -i.
    args = remux_args(urls, container=container, subtitles_url=subtitles_url)
    assert args is not None
    assert args.count("-protocol_whitelist") == args.count("-i")
    positions = [i for i, arg in enumerate(args) if arg == "-i"]
    for i in positions:
        assert "-protocol_whitelist" in args[max(0, i - 4) : i]


def test_remux_args_accepts_a_tuple() -> None:
    # TunnelPlan.urls is a tuple; the parameter is a Sequence.
    assert remux_args((VIDEO,), container="mp4", subtitles_url=None) == remux_args(
        [VIDEO], container="mp4", subtitles_url=None
    )


def test_remux_args_returns_a_new_list_each_time() -> None:
    first = remux_args([VIDEO], container="mp4", subtitles_url=None)
    assert first is not None
    first.append("garbage")
    second = remux_args([VIDEO], container="mp4", subtitles_url=None)
    assert second is not None
    assert "garbage" not in second


# --- remux_args: refused inputs give None ---------------------------------------------

# (urls, container, subtitles_url)
REFUSED_CASES = [
    pytest.param([], "mp4", None, id="no urls"),
    pytest.param([VIDEO, AUDIO, VIDEO], "mp4", None, id="three urls"),
    pytest.param([VIDEO], "mov", None, id="unknown container"),
    pytest.param([VIDEO], "gif", None, id="gif is not a remux container"),
    pytest.param([VIDEO], "", None, id="empty container"),
    pytest.param([VIDEO], "MP4", None, id="container is case-sensitive"),
    pytest.param([VIDEO], "matroska", None, id="muxer name is not a container"),
]


@pytest.mark.parametrize(("urls", "container", "subtitles_url"), REFUSED_CASES)
def test_remux_args_refuses(
    urls: list[str], container: str, subtitles_url: str | None
) -> None:
    assert remux_args(urls, container=container, subtitles_url=subtitles_url) is None


def test_remux_args_options_are_keyword_only() -> None:
    call: Any = remux_args
    with pytest.raises(TypeError):
        call([VIDEO], "mp4", None)


# --- remux_args: mute (Phase 6, item 3a) ----------------------------------------------
#
# cobalt: stream/ffmpeg.js lines 129-132. A mute is a remux whose audio is dropped
# with `-an` instead of copied with `-c:a copy`. The maps stay: `-an` wins over
# `-map 0:a:0?` (checked with ffprobe: the output has only a video stream).

MUTE = ["-c:v", "copy", "-an"]

# (container, subtitles_url, expected args)
MUTE_CASES = [
    pytest.param(
        "mp4",
        None,
        [
            *IN_VIDEO,
            "-map", "0:v:0", "-map", "0:a:0?",
            *MUTE, *FRAG,
            "-f", "mp4", "pipe:1",
        ],
        id="mute mp4",
    ),
    pytest.param(
        "mp4",
        SUBS,
        [
            *IN_VIDEO, *IN_SUBS,
            "-map", "1:s", "-c:s", "mov_text",
            "-map", "0:v:0", "-map", "0:a:0?",
            *MUTE, *FRAG,
            "-f", "mp4", "pipe:1",
        ],
        id="mute mp4 keeps the subtitles",
    ),
    pytest.param(
        "webm",
        None,
        [
            *IN_VIDEO,
            "-map", "0:v:0", "-map", "0:a:0?",
            *MUTE,
            "-f", "webm", "pipe:1",
        ],
        id="mute webm: no movflags",
    ),
    pytest.param(
        "mkv",
        SUBS,
        [
            *IN_VIDEO, *IN_SUBS,
            "-map", "1:s", "-c:s", "webvtt",
            "-map", "0:v:0", "-map", "0:a:0?",
            *MUTE,
            "-f", "matroska", "pipe:1",
        ],
        id="mute mkv with subtitles: webvtt, matroska",
    ),
]  # fmt: skip


@pytest.mark.parametrize(("container", "subtitles_url", "expected"), MUTE_CASES)
def test_mute_args(
    container: str, subtitles_url: str | None, expected: list[str]
) -> None:
    args = remux_args(
        [VIDEO],
        container=container,
        subtitles_url=subtitles_url,
        mute=True,
    )
    assert args == expected


@pytest.mark.parametrize(("container", "subtitles_url", "expected"), MUTE_CASES)
def test_mute_never_copies_audio(
    container: str, subtitles_url: str | None, expected: list[str]
) -> None:
    # `-an` and `-c:a copy` together would be a contradiction; only `-an` belongs.
    args = remux_args(
        [VIDEO],
        container=container,
        subtitles_url=subtitles_url,
        mute=True,
    )
    assert args is not None
    assert args.count("-an") == 1
    assert "-c:a" not in args
    assert args[args.index("-c:v") + 1] == "copy"  # the video is still copied


def test_mute_false_is_the_same_as_leaving_it_out() -> None:
    # The default keeps every merge and remux caller unchanged.
    assert remux_args(
        [VIDEO], container="mp4", subtitles_url=None, mute=False
    ) == remux_args([VIDEO], container="mp4", subtitles_url=None)


@pytest.mark.parametrize(
    ("urls", "container", "subtitles_url", "expected"), REMUX_CASES
)
def test_no_remux_case_drops_the_audio(
    urls: list[str],
    container: str,
    subtitles_url: str | None,
    expected: list[str],
) -> None:
    args = remux_args(urls, container=container, subtitles_url=subtitles_url)
    assert args is not None
    assert "-an" not in args


# (urls, container)
MUTE_REFUSED_CASES = [
    pytest.param(
        [VIDEO, AUDIO],
        "mp4",
        id="two urls: the audio input would be downloaded for nothing",
    ),
    pytest.param([], "mp4", id="no urls"),
    pytest.param([VIDEO], "mov", id="unknown container"),
]


@pytest.mark.parametrize(("urls", "container"), MUTE_REFUSED_CASES)
def test_mute_refuses(urls: list[str], container: str) -> None:
    assert remux_args(urls, container=container, subtitles_url=None, mute=True) is None


def test_mute_is_keyword_only() -> None:
    call: Any = remux_args
    with pytest.raises(TypeError):
        call([VIDEO], "mp4", None, True)


# --- audio: the format tables (Phase 6, item 3b, ADR 0016) ----------------------------

ALL_AUDIO_FORMATS = set(get_args(OutputAudioFormat.__value__))
ALL_BITRATES: list[AudioBitrate] = list(get_args(AudioBitrate.__value__))


def test_audio_muxers() -> None:
    # m4a is written by ffmpeg's `ipod` muxer; every other muxer has the format's name.
    assert dict(AUDIO_MUXERS) == {
        "mp3": "mp3",
        "ogg": "ogg",
        "wav": "wav",
        "opus": "opus",
        "m4a": "ipod",
    }


def test_audio_encoders() -> None:
    # Named on purpose: without libvorbis, `-f ogg` would silently pick FLAC.
    assert dict(AUDIO_ENCODERS) == {
        "mp3": "libmp3lame",
        "ogg": "libvorbis",
        "wav": "pcm_s16le",
        "opus": "libopus",
        "m4a": "aac",
    }


@pytest.mark.parametrize("table", [AUDIO_MUXERS, AUDIO_ENCODERS])
def test_audio_tables_cover_every_output_format(table: Mapping[str, str]) -> None:
    # Indexing them can't fail: TypeAdapter checks the Literal when a record is read.
    assert set(table) == ALL_AUDIO_FORMATS


# --- audio_args: the arguments --------------------------------------------------------

AUDIO_IN = [*IN_VIDEO, "-vn"]

# (fmt, bitrate, copy, expected args)
AUDIO_CASES = [
    pytest.param(
        "mp3", "128", False,
        [*AUDIO_IN, "-c:a", "libmp3lame", "-b:a", "128k", "-f", "mp3", "pipe:1"],
        id="mp3 128",
    ),
    pytest.param(
        "mp3", "320", False,
        [*AUDIO_IN, "-c:a", "libmp3lame", "-b:a", "320k", "-f", "mp3", "pipe:1"],
        id="mp3 320",
    ),
    pytest.param(
        "mp3", "8", False,
        [
            *AUDIO_IN, "-c:a", "libmp3lame", "-b:a", "8k", "-ar", "12000",
            "-f", "mp3", "pipe:1",
        ],
        id="mp3 8: lower sample rate, or lame can't reach 8 kbps",
    ),
    pytest.param(
        "ogg", "128", False,
        [*AUDIO_IN, "-c:a", "libvorbis", "-b:a", "128k", "-f", "ogg", "pipe:1"],
        id="ogg: libvorbis, never the FLAC fallback",
    ),
    pytest.param(
        "ogg", "8", False,
        [*AUDIO_IN, "-c:a", "libvorbis", "-b:a", "8k", "-f", "ogg", "pipe:1"],
        id="ogg 8: the sample-rate rule is mp3 only",
    ),
    pytest.param(
        "opus", "96", False,
        [
            *AUDIO_IN, "-c:a", "libopus", "-b:a", "96k", "-vbr", "off",
            "-f", "opus", "pipe:1",
        ],
        id="opus: constant bitrate",
    ),
    pytest.param(
        "opus", "8", False,
        [
            *AUDIO_IN, "-c:a", "libopus", "-b:a", "8k", "-vbr", "off",
            "-f", "opus", "pipe:1",
        ],
        id="opus 8: no -ar",
    ),
    pytest.param(
        "wav", "128", False,
        [*AUDIO_IN, "-c:a", "pcm_s16le", "-b:a", "128k", "-f", "wav", "pipe:1"],
        id="wav: -b:a is passed as in cobalt (pcm ignores it)",
    ),
    pytest.param(
        "m4a", "128", True,
        [*AUDIO_IN, "-c:a", "copy", *FRAG, "-f", "ipod", "pipe:1"],
        id="m4a copy: the best-without-hint case, movflags, ipod",
    ),
    pytest.param(
        "m4a", "64", False,
        [*AUDIO_IN, "-c:a", "aac", "-b:a", "64k", *FRAG, "-f", "ipod", "pipe:1"],
        id="m4a re-encode (HLS): aac, movflags",
    ),
    pytest.param(
        "mp3", "8", True,
        [*AUDIO_IN, "-c:a", "copy", "-f", "mp3", "pipe:1"],
        id="copy: no -b:a and no encoder options, even for mp3 8",
    ),
    pytest.param(
        "opus", "128", True,
        [*AUDIO_IN, "-c:a", "copy", "-f", "opus", "pipe:1"],
        id="copy: no -vbr",
    ),
]  # fmt: skip


@pytest.mark.parametrize(("fmt", "bitrate", "copy", "expected"), AUDIO_CASES)
def test_audio_args(
    fmt: OutputAudioFormat, bitrate: AudioBitrate, copy: bool, expected: list[str]
) -> None:
    args = audio_args(VIDEO, fmt=fmt, bitrate=bitrate, copy=copy)
    assert args == expected


@pytest.mark.parametrize(("fmt", "bitrate", "copy", "expected"), AUDIO_CASES)
def test_audio_args_never_keep_video_or_map_streams(
    fmt: OutputAudioFormat, bitrate: AudioBitrate, copy: bool, expected: list[str]
) -> None:
    args = audio_args(VIDEO, fmt=fmt, bitrate=bitrate, copy=copy)
    assert args is not None
    assert args.count("-vn") == 1
    assert "-c:v" not in args
    assert "-map" not in args  # one input: ffmpeg picks its best audio stream
    assert args.count("-i") == 1
    assert args[-1] == "pipe:1"


@pytest.mark.parametrize("fmt", sorted(ALL_AUDIO_FORMATS))
@pytest.mark.parametrize("bitrate", ALL_BITRATES)
def test_reencode_uses_the_named_encoder_and_bitrate(
    fmt: OutputAudioFormat, bitrate: AudioBitrate
) -> None:
    args = audio_args(VIDEO, fmt=fmt, bitrate=bitrate, copy=False)
    assert args is not None
    assert args[args.index("-c:a") + 1] == AUDIO_ENCODERS[fmt]
    assert args[args.index("-b:a") + 1] == f"{bitrate}k"
    assert args[-3:] == ["-f", AUDIO_MUXERS[fmt], "pipe:1"]
    assert ("-ar" in args) == (fmt == "mp3" and bitrate == "8")
    assert ("-vbr" in args) == (fmt == "opus")
    assert ("-movflags" in args) == (fmt == "m4a")


@pytest.mark.parametrize("copy", [True, False])
def test_m4a_always_gets_the_movflags(copy: bool) -> None:
    # cobalt checks `'mp4a'`, a format no plan has, so its m4a to a pipe fails with
    # "muxer does not support non seekable output" (ADR 0016).
    args = audio_args(VIDEO, fmt="m4a", bitrate="128", copy=copy)
    assert args is not None
    assert args[args.index("-movflags") + 1] == MOVFLAGS
    assert args.index("-movflags") < args.index("-f")  # an output option: before it


def test_audio_args_start_with_the_input() -> None:
    args = audio_args(VIDEO, fmt="mp3", bitrate="128", copy=False)
    assert args[:5] == [*WL, "-i", VIDEO, "-vn"][:5]
    assert "-headers" not in args


def test_audio_args_returns_a_new_list_each_time() -> None:
    first = audio_args(VIDEO, fmt="mp3", bitrate="128", copy=False)
    assert first is not None
    first.append("garbage")
    second = audio_args(VIDEO, fmt="mp3", bitrate="128", copy=False)
    assert second is not None
    assert "garbage" not in second


def test_audio_args_options_are_keyword_only() -> None:
    call: Any = audio_args
    with pytest.raises(TypeError):
        call(VIDEO, "mp3", "128", False)


# --- gif_args (Phase 6, item 4) -------------------------------------------------------


def test_gif_filter_is_cobalts() -> None:
    # stream/ffmpeg.js line 197, character for character.
    assert GIF_FILTER == (
        "scale=-1:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse"
    )


def test_gif_args() -> None:
    assert gif_args(VIDEO) == [
        *IN_VIDEO,
        "-vf", GIF_FILTER,
        "-loop", "0",
        "-f", "gif", "pipe:1",
    ]  # fmt: skip


def test_gif_args_have_no_codec_map_or_movflags() -> None:
    # The gif muxer picks the gif encoder, and a gif has no audio to drop or map.
    args = gif_args(VIDEO)
    assert args is not None
    for option in ("-c:v", "-c:a", "-map", "-an", "-vn", "-movflags"):
        assert option not in args
    assert args.count("-i") == 1


def test_gif_args_output_options_come_after_the_input() -> None:
    # An option after pipe:1 would be ignored; one before -i would apply to the input.
    args = gif_args(VIDEO)
    assert args is not None
    assert args.index("-i") < args.index("-vf") < args.index("-f")
    assert args.index("-loop") < args.index("-f")
    assert args[-1] == "pipe:1"


def test_gif_args_start_with_the_input() -> None:
    args = gif_args(VIDEO)
    assert args[:3] == [*WL, "-i", VIDEO][:3]
    assert "-headers" not in args


def test_gif_args_returns_a_new_list_each_time() -> None:
    first = gif_args(VIDEO)
    assert first is not None
    first.append("garbage")
    second = gif_args(VIDEO)
    assert second is not None
    assert "garbage" not in second


# --- HLS inputs (ADR 0040) ---

HLS_AUDIO = ["-c:a", "aac", "-bsf:a", "aac_adtstoasc"]


def test_an_hls_exception_service_re_encodes_its_audio() -> None:
    # cobalt stream/ffmpeg.js: aac plus the adts-to-asc filter, or libopus for webm.
    args = remux_args(
        [VIDEO], container="mp4", subtitles_url=None, is_hls=True, service="rutube"
    )
    assert args is not None
    assert args[args.index("-c:a") : args.index("-c:a") + 4] == HLS_AUDIO
    assert args.count("-c:a") == 1  # one choice, not a copy followed by an override


def test_youtube_hls_webm_uses_opus() -> None:
    args = remux_args(
        [VIDEO], container="webm", subtitles_url=None, is_hls=True, service="youtube"
    )
    assert args is not None
    assert args[args.index("-c:a") + 1] == "libopus"
    assert "-bsf:a" not in args


def test_an_hls_service_outside_the_list_copies_its_audio() -> None:
    args = remux_args(
        [VIDEO], container="mp4", subtitles_url=None, is_hls=True, service="twitter"
    )
    assert args is not None
    assert args[args.index("-c:a") + 1] == "copy"


def test_a_non_hls_input_of_an_exception_service_copies_its_audio() -> None:
    args = remux_args(
        [VIDEO], container="mp4", subtitles_url=None, is_hls=False, service="vimeo"
    )
    assert args is not None
    assert args[args.index("-c:a") + 1] == "copy"


def test_mute_keeps_no_audio_even_for_hls() -> None:
    args = remux_args(
        [VIDEO],
        container="mp4",
        subtitles_url=None,
        mute=True,
        is_hls=True,
        service="rutube",
    )
    assert args is not None
    assert "-an" in args
    assert "-c:a" not in args


def test_the_whitelist_allows_encrypted_segments_but_no_local_files() -> None:
    allowed = PROTOCOL_WHITELIST.split(",")
    assert "crypto" in allowed
    for local in ("file", "pipe", "concat", "subfile", "ftp"):
        assert local not in allowed
