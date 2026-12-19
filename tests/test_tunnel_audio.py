"""convert_audio(): audio plans through the real ffmpeg (Phase 6, item 3b, ADR 0016).

cobalt: stream/ffmpeg.js lines 155-190 (`convertAudio`).

The guard tests replace render with a spy, so they need no ffmpeg. The others run
the real ffmpeg against a local HTTP server that plays the CDN (like the one in
test_tunnel_remux.py: it answers 403 without the cookie), then ffprobe reads what
came out. A format whose encoder this ffmpeg build lacks is skipped, except for
the test that proves we answer 500 instead of sending another codec.
"""

import asyncio
import functools
import json
import shutil
import subprocess
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import Response
from starlette.types import Message, Scope
from support import LAST_INTERNAL, internal_tunnel

from social_downloader.api import tunnel as tunnel_module
from social_downloader.api.tunnel import convert_audio
from social_downloader.domain.action import AudioSettings, ProcessingType, TunnelPlan
from social_downloader.domain.options import AudioBitrate, OutputAudioFormat
from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.infra.ffmpeg import FFMPEG_BINARY, FfmpegSlots
from social_downloader.infra.ffmpeg_args import AUDIO_ENCODERS
from social_downloader.infra.http import GENERIC_USER_AGENT

HAS_FFMPEG = (
    shutil.which(FFMPEG_BINARY) is not None and shutil.which("ffprobe") is not None
)


def _encoders() -> frozenset[str]:
    """The encoder names this ffmpeg build has (empty without ffmpeg)."""
    if not HAS_FFMPEG:
        return frozenset()
    out = subprocess.run(
        [FFMPEG_BINARY, "-hide_banner", "-encoders"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    # Lines look like " A....D libmp3lame  libmp3lame MP3 (MPEG audio layer 3)".
    return frozenset(
        parts[1]
        for line in out.splitlines()
        if len(parts := line.split()) >= 2 and parts[0].startswith("A")
    )


ENCODERS = _encoders()

needs_ffmpeg = pytest.mark.skipif(
    not HAS_FFMPEG, reason="ffmpeg and ffprobe are not installed"
)

COOKIE = "tt_chain_token=abc"
CDN = "https://cdn.example"
MP3 = AudioSettings(format="mp3", bitrate="128", copy=False)


def _record(
    processing: ProcessingType = "audio",
    urls: Sequence[str] = (f"{CDN}/v.mp4",),
    *,
    audio: AudioSettings | None = MP3,
    filename: str = "tiktok_1_audio.mp3",
    headers: Mapping[str, str] | None = None,
) -> TunnelRecord:
    return TunnelRecord(
        plan=TunnelPlan(
            processing=processing,
            urls=tuple(urls),
            filename=filename,
            audio=audio,
        ),
        service="tiktok",
        headers={"cookie": COOKIE} if headers is None else headers,
    )


# --- ASGI helpers (the same fakes as in test_tunnel_remux.py) -------------------------


def _scope() -> Scope:
    return {"type": "http", "asgi": {"spec_version": "2.3"}}


async def _client_stays() -> Message:
    await asyncio.Event().wait()
    return {"type": "http.disconnect"}  # never reached


async def _read(response: Response) -> bytes:
    chunks: list[bytes] = []

    async def send(message: Message) -> None:
        if message["type"] == "http.response.body" and message.get("body"):
            chunks.append(message["body"])

    await response(_scope(), _client_stays, send)
    return b"".join(chunks)


def _convert_and_read(record: TunnelRecord) -> tuple[Response, bytes]:
    async def scenario() -> tuple[Response, bytes]:
        async with httpx.AsyncClient() as client, internal_tunnel(client) as internal:
            response = await convert_audio(
                client, record, slots=FfmpegSlots(), internal=internal
            )
            return response, await _read(response)

    return asyncio.run(scenario())


# --- guards: refused before ffmpeg starts ---------------------------------------------


@dataclass
class _RenderSpy:
    calls: list[tuple[list[str], str, str]] = field(default_factory=list)


@pytest.fixture
def render_spy(monkeypatch: pytest.MonkeyPatch) -> _RenderSpy:
    """Replace the render that convert_audio looks up in api/tunnel.py."""
    spy = _RenderSpy()

    async def fake_render(
        args: Sequence[str],
        filename: str,
        *,
        slots: FfmpegSlots,
        estimated_length: int | None = None,
        binary: str = FFMPEG_BINARY,
        priority: int | None = None,
        cleanup: Callable[[], None] = lambda: None,
    ) -> Response:
        spy.calls.append((list(args), filename, binary))
        return Response(status_code=200, content=b"rendered")

    async def no_estimate(
        client: httpx.AsyncClient, record: TunnelRecord, multiplier: float
    ) -> int | None:
        return None  # no HEAD request to a real CDN from a guard test

    monkeypatch.setattr(tunnel_module, "render", fake_render)
    monkeypatch.setattr(tunnel_module, "estimate_tunnel_length", no_estimate)
    return spy


# (record)
REFUSED_CASES = [
    pytest.param(_record(audio=None), id="audio plan without settings"),
    pytest.param(_record(urls=[]), id="no url"),
    pytest.param(_record(urls=[f"{CDN}/v.mp4", f"{CDN}/a.m4a"]), id="two urls"),
    pytest.param(_record("proxy"), id="proxy is not convert_audio's job"),
    pytest.param(_record("remux", filename="x.mp4"), id="remux"),
    pytest.param(_record("mute", filename="x_mute.mp4"), id="mute"),
    pytest.param(_record("gif", filename="x.gif"), id="gif is convert_gif's job"),
    pytest.param(
        _record(headers={"cookie": "c=1\r\nX-Evil: 1"}), id="CRLF in a record header"
    ),
]


@pytest.mark.parametrize("record", REFUSED_CASES)
def test_refused_plan_gives_500_without_ffmpeg(
    record: TunnelRecord, render_spy: _RenderSpy
) -> None:
    response, body = _convert_and_read(record)
    assert response.status_code == 500
    assert body == b""
    assert render_spy.calls == []


def test_valid_plan_goes_to_render_with_the_filename(render_spy: _RenderSpy) -> None:
    response, body = _convert_and_read(_record())
    assert body == b"rendered"
    assert len(render_spy.calls) == 1
    args, filename, binary = render_spy.calls[0]
    assert filename == "tiktok_1_audio.mp3"
    assert binary == FFMPEG_BINARY
    assert args[-3:] == ["-f", "mp3", "pipe:1"]
    assert args[args.index("-i") + 1].startswith("http://127.0.0.1:")


# (audio settings, filename, expected tail of the arguments)
SETTINGS_CASES = [
    pytest.param(
        AudioSettings(format="opus", bitrate="64", copy=False),
        "x.opus",
        ["-c:a", "libopus", "-b:a", "64k", "-vbr", "off", "-f", "opus", "pipe:1"],
        id="opus 64",
    ),
    pytest.param(
        AudioSettings(format="m4a", bitrate="128", copy=True),
        "x.m4a",
        ["-c:a", "copy", "-movflags", "frag_keyframe+empty_moov", "-f", "ipod",
         "pipe:1"],
        id="m4a copy",
    ),
    pytest.param(
        AudioSettings(format="mp3", bitrate="8", copy=False),
        "x.mp3",
        ["-c:a", "libmp3lame", "-b:a", "8k", "-ar", "12000", "-f", "mp3", "pipe:1"],
        id="mp3 8",
    ),
]  # fmt: skip


@pytest.mark.parametrize(("audio", "filename", "tail"), SETTINGS_CASES)
def test_the_plan_settings_reach_the_arguments(
    render_spy: _RenderSpy, audio: AudioSettings, filename: str, tail: list[str]
) -> None:
    # format, bitrate and copy all come from record.plan.audio.
    _convert_and_read(_record(audio=audio, filename=filename))
    args, _, _ = render_spy.calls[0]
    assert args[-len(tail) :] == tail


def test_ffmpeg_gets_an_internal_url_and_no_headers(
    render_spy: _RenderSpy,
) -> None:
    _convert_and_read(_record())
    args, _, _ = render_spy.calls[0]
    assert "-headers" not in args
    assert COOKIE not in " ".join(args)  # the cookie never reaches the process list
    url = args[args.index("-i") + 1]
    assert url.startswith("http://127.0.0.1:")
    assert "/itunnel?id=" in url
    (stream,) = LAST_INTERNAL[-1].registry.streams()
    assert stream.headers == {"cookie": COOKIE}


# --- real ffmpeg against a local "CDN" ------------------------------------------------


@dataclass
class _Cdn:
    base: str
    directory: Path
    requests: list[tuple[str, dict[str, str]]]


def _make_media(directory: Path) -> None:
    """One second of video with sound, from encoders every ffmpeg build has."""
    subprocess.run(
        [FFMPEG_BINARY, "-nostdin", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "testsrc=size=64x48:rate=5",
         "-f", "lavfi", "-i", "sine=frequency=440",
         "-map", "0:v", "-map", "1:a", "-c:v", "mpeg4", "-c:a", "aac",
         "-t", "1", str(directory / "av.mp4")],
        check=True,
    )  # fmt: skip


@pytest.fixture(scope="module")
def cdn(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Cdn]:
    if not HAS_FFMPEG:
        pytest.skip("ffmpeg is not installed")
    directory = tmp_path_factory.mktemp("cdn")
    _make_media(directory)
    requests: list[tuple[str, dict[str, str]]] = []

    class Handler(SimpleHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append(
                (self.path, {k.lower(): v for k, v in self.headers.items()})
            )
            if self.headers.get("cookie") != COOKIE:
                self.send_error(403)
                return
            super().do_GET()

        def log_message(self, format: str, *args: Any) -> None:
            pass  # keep the test output clean

    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(Handler, directory=str(directory))
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        yield _Cdn(f"http://127.0.0.1:{port}", directory, requests)
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def fresh_cdn(cdn: _Cdn) -> _Cdn:
    cdn.requests.clear()
    return cdn


def _probe(data: bytes, tmp_path: Path) -> dict[str, Any]:
    """ffprobe's view of the output: its format and its streams."""
    path = tmp_path / "out"
    path.write_bytes(data)
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=format_name:stream=codec_type,codec_name,sample_rate",
         "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    parsed: dict[str, Any] = json.loads(out)
    return parsed


def _needs_encoder(fmt: OutputAudioFormat) -> pytest.MarkDecorator:
    encoder = AUDIO_ENCODERS[fmt]
    return pytest.mark.skipif(
        encoder not in ENCODERS, reason=f"this ffmpeg has no {encoder}"
    )


# (format, bitrate, copy, expected codec, a word in ffprobe's format_name)
REAL_CASES = [
    pytest.param("mp3", "128", False, "mp3", "mp3", marks=_needs_encoder("mp3"),
                 id="mp3"),
    pytest.param("opus", "128", False, "opus", "ogg", marks=_needs_encoder("opus"),
                 id="opus: Opus inside Ogg"),
    pytest.param("ogg", "128", False, "vorbis", "ogg", marks=_needs_encoder("ogg"),
                 id="ogg: Vorbis, not FLAC"),
    pytest.param("wav", "128", False, "pcm_s16le", "wav", marks=_needs_encoder("wav"),
                 id="wav"),
    pytest.param("m4a", "128", True, "aac", "m4a", id="m4a copy: no encoder needed"),
    pytest.param("m4a", "64", False, "aac", "m4a", marks=_needs_encoder("m4a"),
                 id="m4a re-encode"),
]  # fmt: skip


@needs_ffmpeg
@pytest.mark.parametrize(("fmt", "bitrate", "copy", "codec", "container"), REAL_CASES)
def test_audio_comes_out_alone_in_the_right_format(
    fresh_cdn: _Cdn,
    tmp_path: Path,
    fmt: OutputAudioFormat,
    bitrate: AudioBitrate,
    copy: bool,
    codec: str,
    container: str,
) -> None:
    record = _record(
        urls=[f"{fresh_cdn.base}/av.mp4"],
        audio=AudioSettings(format=fmt, bitrate=bitrate, copy=copy),
        filename=f"tiktok_1_audio.{fmt}",
    )
    response, body = _convert_and_read(record)
    assert response.status_code == 200
    assert response.headers["content-disposition"] == (
        f'attachment; filename="tiktok_1_audio.{fmt}"'
    )
    probe = _probe(body, tmp_path)
    assert container in probe["format"]["format_name"]
    assert [s["codec_type"] for s in probe["streams"]] == ["audio"]  # video dropped
    assert probe["streams"][0]["codec_name"] == codec


@needs_ffmpeg
@_needs_encoder("mp3")
def test_mp3_8_kbps_is_resampled_to_12_khz(fresh_cdn: _Cdn, tmp_path: Path) -> None:
    record = _record(
        urls=[f"{fresh_cdn.base}/av.mp4"],
        audio=AudioSettings(format="mp3", bitrate="8", copy=False),
    )
    response, body = _convert_and_read(record)
    assert response.status_code == 200
    assert _probe(body, tmp_path)["streams"][0]["sample_rate"] == "12000"


@needs_ffmpeg
@pytest.mark.skipif("libvorbis" in ENCODERS, reason="this ffmpeg has libvorbis")
def test_ogg_without_libvorbis_gives_500_not_flac(fresh_cdn: _Cdn) -> None:
    # Option A of ADR 0016: the format the user asked for, or an error.
    record = _record(
        urls=[f"{fresh_cdn.base}/av.mp4"],
        audio=AudioSettings(format="ogg", bitrate="128", copy=False),
        filename="tiktok_1_audio.ogg",
    )
    response, body = _convert_and_read(record)
    assert response.status_code == 500
    assert body == b""


@needs_ffmpeg
def test_the_source_is_fetched_with_the_headers(fresh_cdn: _Cdn) -> None:
    record = _record(
        urls=[f"{fresh_cdn.base}/av.mp4"],
        audio=AudioSettings(format="m4a", bitrate="128", copy=True),
        filename="x.m4a",
    )
    response, _ = _convert_and_read(record)
    assert response.status_code == 200
    assert {path for path, _ in fresh_cdn.requests} == {"/av.mp4"}
    for _, headers in fresh_cdn.requests:
        assert headers["cookie"] == COOKIE
        assert headers["user-agent"] == GENERIC_USER_AGENT
        assert headers["referer"] == "https://www.tiktok.com/"


@needs_ffmpeg
def test_cdn_refusing_the_request_gives_500(fresh_cdn: _Cdn) -> None:
    record = _record(urls=[f"{fresh_cdn.base}/av.mp4"], headers={})
    response, body = _convert_and_read(record)
    assert response.status_code == 500
    assert body == b""


@needs_ffmpeg
def test_file_url_is_refused_by_the_whitelist(fresh_cdn: _Cdn) -> None:
    record = _record(urls=[(fresh_cdn.directory / "av.mp4").as_uri()])
    response, body = _convert_and_read(record)
    assert response.status_code == 500
    assert body == b""
