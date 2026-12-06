"""header_block and remux_args: pure, so no ffmpeg is needed here.

cobalt: stream/ffmpeg.js lines 99-153 (`remux`). The deviations are in ADR 0014:
per-input `-headers` and `-protocol_whitelist`, `-map 0:a:0?`, no `faststart`,
and only three containers.
"""

from collections.abc import Mapping
from typing import Any

import pytest

from social_downloader.infra.ffmpeg_args import (
    MOVFLAGS,
    MUXERS,
    PROTOCOL_WHITELIST,
    header_block,
    remux_args,
)

VIDEO = "https://cdn.example/v.mp4"
AUDIO = "https://cdn.example/a.m4a"
SUBS = "https://cdn.example/s.vtt"

HEADERS = {"user-agent": "UA", "cookie": "c=1"}
BLOCK = "user-agent: UA\r\ncookie: c=1\r\n"

# One input group, as ffmpeg needs it: the input options come before their -i.
WL = ["-protocol_whitelist", "http,https,tcp,tls"]
IN_VIDEO = [*WL, "-headers", BLOCK, "-i", VIDEO]
IN_AUDIO = [*WL, "-headers", BLOCK, "-i", AUDIO]
IN_SUBS = [*WL, "-headers", BLOCK, "-i", SUBS]

COPY = ["-c:v", "copy", "-c:a", "copy"]
FRAG = ["-movflags", "frag_keyframe+empty_moov"]


# --- constants ------------------------------------------------------------------------


def test_protocol_whitelist_has_no_local_protocols() -> None:
    # `file`, `pipe`, `concat`, `subfile`... would let an upstream URL read local data.
    assert PROTOCOL_WHITELIST == "http,https,tcp,tls"


def test_movflags_have_no_faststart() -> None:
    # faststart rewrites the finished file, which a pipe can't do (ADR 0014).
    assert MOVFLAGS == "frag_keyframe+empty_moov"


def test_muxers() -> None:
    assert dict(MUXERS) == {"mp4": "mp4", "webm": "webm", "mkv": "matroska"}


# --- header_block ---------------------------------------------------------------------

# (headers, expected block)
HEADER_BLOCK_CASES = [
    pytest.param({}, "", id="no headers -> empty block"),
    pytest.param({"cookie": "c=1"}, "cookie: c=1\r\n", id="one header"),
    pytest.param(HEADERS, BLOCK, id="two headers keep their order"),
    pytest.param(
        {"referer": "https://www.tiktok.com/"},
        "referer: https://www.tiktok.com/\r\n",
        id="colons and slashes in a value are fine",
    ),
    pytest.param(
        {"cookie": "a=1; b=2"},
        "cookie: a=1; b=2\r\n",
        id="spaces and semicolons in a value are fine",
    ),
    pytest.param({"x-empty": ""}, "x-empty: \r\n", id="empty value"),
    # A line break would end the header early and start a new one that the
    # upstream answer chose (header injection).
    pytest.param({"cookie": "c=1\r\nX-Evil: 1"}, None, id="CRLF in a value"),
    pytest.param({"cookie": "c=1\nX-Evil: 1"}, None, id="LF alone in a value"),
    pytest.param({"cookie": "c=1\rX-Evil: 1"}, None, id="CR alone in a value"),
    pytest.param({"x\r\nevil": "1"}, None, id="CRLF in a name"),
    pytest.param({"x\nevil": "1"}, None, id="LF alone in a name"),
    pytest.param(
        {"user-agent": "UA", "cookie": "c=1\r\nX-Evil: 1"},
        None,
        id="a bad header that is not the first one",
    ),
    pytest.param(
        {"user-agent": "UA", "cookie": "c=1", "x\nevil": "1"},
        None,
        id="a bad name that is the last one",
    ),
]


@pytest.mark.parametrize(("headers", "expected"), HEADER_BLOCK_CASES)
def test_header_block(headers: Mapping[str, str], expected: str | None) -> None:
    assert header_block(headers) == expected


# --- remux_args: the arguments --------------------------------------------------------

# (urls, container, headers, subtitles_url, expected args)
REMUX_CASES = [
    pytest.param(
        [VIDEO],
        "mp4",
        HEADERS,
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
        HEADERS,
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
        HEADERS,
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
        HEADERS,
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
        HEADERS,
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
        HEADERS,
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
        HEADERS,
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
        HEADERS,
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
    pytest.param(
        [VIDEO, AUDIO],
        "mp4",
        {},
        SUBS,
        [
            *WL, "-i", VIDEO,
            *WL, "-i", AUDIO,
            *WL, "-i", SUBS,
            "-map", "2:s", "-c:s", "mov_text",
            "-map", "0:v", "-map", "1:a",
            *COPY, *FRAG,
            "-f", "mp4", "pipe:1",
        ],
        id="no headers: no -headers pair, the whitelist stays",
    ),
]  # fmt: skip


@pytest.mark.parametrize(
    ("urls", "container", "headers", "subtitles_url", "expected"), REMUX_CASES
)
def test_remux_args(
    urls: list[str],
    container: str,
    headers: Mapping[str, str],
    subtitles_url: str | None,
    expected: list[str],
) -> None:
    args = remux_args(
        urls, container=container, headers=headers, subtitles_url=subtitles_url
    )
    assert args == expected


@pytest.mark.parametrize(
    ("urls", "container", "headers", "subtitles_url", "expected"), REMUX_CASES
)
def test_every_input_has_its_own_whitelist(
    urls: list[str],
    container: str,
    headers: Mapping[str, str],
    subtitles_url: str | None,
    expected: list[str],
) -> None:
    # Input options apply only to the next -i, so one whitelist per -i, and it
    # must come before that -i.
    args = remux_args(
        urls, container=container, headers=headers, subtitles_url=subtitles_url
    )
    assert args is not None
    assert args.count("-protocol_whitelist") == args.count("-i")
    positions = [i for i, arg in enumerate(args) if arg == "-i"]
    for i in positions:
        assert "-protocol_whitelist" in args[max(0, i - 4) : i]


def test_remux_args_accepts_a_tuple() -> None:
    # TunnelPlan.urls is a tuple; the parameter is a Sequence.
    assert remux_args(
        (VIDEO,), container="mp4", headers=HEADERS, subtitles_url=None
    ) == remux_args([VIDEO], container="mp4", headers=HEADERS, subtitles_url=None)


def test_remux_args_returns_a_new_list_each_time() -> None:
    first = remux_args([VIDEO], container="mp4", headers=HEADERS, subtitles_url=None)
    assert first is not None
    first.append("garbage")
    second = remux_args([VIDEO], container="mp4", headers=HEADERS, subtitles_url=None)
    assert second is not None
    assert "garbage" not in second


# --- remux_args: refused inputs give None ---------------------------------------------

# (urls, container, headers, subtitles_url)
REFUSED_CASES = [
    pytest.param([], "mp4", HEADERS, None, id="no urls"),
    pytest.param([VIDEO, AUDIO, VIDEO], "mp4", HEADERS, None, id="three urls"),
    pytest.param([VIDEO], "mov", HEADERS, None, id="unknown container"),
    pytest.param([VIDEO], "gif", HEADERS, None, id="gif is not a remux container"),
    pytest.param([VIDEO], "", HEADERS, None, id="empty container"),
    pytest.param([VIDEO], "MP4", HEADERS, None, id="container is case-sensitive"),
    pytest.param(
        [VIDEO], "matroska", HEADERS, None, id="muxer name is not a container"
    ),
    pytest.param(
        [VIDEO], "mp4", {"cookie": "c=1\r\nX-Evil: 1"}, None, id="CRLF in a header"
    ),
    pytest.param(
        [VIDEO, AUDIO], "mp4", {"x\nevil": "1"}, SUBS, id="LF in a header name"
    ),
]


@pytest.mark.parametrize(
    ("urls", "container", "headers", "subtitles_url"), REFUSED_CASES
)
def test_remux_args_refuses(
    urls: list[str],
    container: str,
    headers: Mapping[str, str],
    subtitles_url: str | None,
) -> None:
    assert (
        remux_args(
            urls, container=container, headers=headers, subtitles_url=subtitles_url
        )
        is None
    )


def test_remux_args_options_are_keyword_only() -> None:
    call: Any = remux_args
    with pytest.raises(TypeError):
        call([VIDEO], "mp4", HEADERS, None)
