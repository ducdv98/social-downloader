"""remux(): merge, remux and mute plans through the real ffmpeg (ADR 0014).

The guard tests replace render with a spy, so they need no ffmpeg. The others run
the real ffmpeg against a local HTTP server that plays the CDN: it serves tiny
sample files made with lavfi and, like TikTok's CDN, answers 403 without the
cookie. ffprobe then reads the streams of what came out.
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
from social_downloader.api.tunnel import remux
from social_downloader.domain.action import ProcessingType, TunnelPlan
from social_downloader.domain.internal import InternalStream
from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.infra.ffmpeg import FFMPEG_BINARY, FfmpegSlots
from social_downloader.infra.http import GENERIC_USER_AGENT

needs_ffmpeg = pytest.mark.skipif(
    shutil.which(FFMPEG_BINARY) is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are not installed",
)

COOKIE = "tt_chain_token=abc"
CDN = "https://cdn.example"


def _record(
    processing: ProcessingType = "remux",
    urls: Sequence[str] = (f"{CDN}/v.mp4",),
    *,
    filename: str = "tiktok_1.mp4",
    subtitles_url: str | None = None,
    headers: Mapping[str, str] | None = None,
) -> TunnelRecord:
    return TunnelRecord(
        plan=TunnelPlan(
            processing=processing,
            urls=tuple(urls),
            filename=filename,
            subtitles_url=subtitles_url,
        ),
        service="tiktok",
        headers={"cookie": COOKIE} if headers is None else headers,
    )


# --- ASGI helpers (the same fakes as in test_tunnel_render.py) ------------------------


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


def _remux_and_read(record: TunnelRecord) -> tuple[Response, bytes]:
    async def scenario() -> tuple[Response, bytes]:
        async with httpx.AsyncClient() as client, internal_tunnel(client) as internal:
            response = await remux(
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
    """Replace the render that remux looks up in api/tunnel.py."""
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
    pytest.param(_record("merge", [f"{CDN}/v.mp4"]), id="merge with one url"),
    pytest.param(
        _record("merge", [f"{CDN}/v.mp4", f"{CDN}/a.m4a", f"{CDN}/x.m4a"]),
        id="merge with three urls",
    ),
    pytest.param(
        _record("remux", [f"{CDN}/v.mp4", f"{CDN}/a.m4a"]), id="remux with two urls"
    ),
    pytest.param(_record("remux", []), id="remux with no url"),
    pytest.param(_record("proxy"), id="proxy is not remux's job"),
    pytest.param(
        _record("mute", [f"{CDN}/v.mp4", f"{CDN}/a.m4a"]), id="mute with two urls"
    ),
    pytest.param(_record("mute", []), id="mute with no url"),
    pytest.param(_record("gif", filename="x.gif"), id="gif is convert_gif's job"),
    pytest.param(_record("audio", filename="x.mp3"), id="audio waits for item 3"),
    pytest.param(_record(filename="tiktok_1.mov"), id="unknown container"),
    pytest.param(_record(filename="tiktok_1"), id="filename without an extension"),
    pytest.param(
        _record(headers={"cookie": "c=1\r\nX-Evil: 1"}), id="CRLF in a record header"
    ),
]


@pytest.mark.parametrize("record", REFUSED_CASES)
def test_refused_plan_gives_500_without_ffmpeg(
    record: TunnelRecord, render_spy: _RenderSpy
) -> None:
    response, body = _remux_and_read(record)
    assert response.status_code == 500
    assert body == b""
    assert render_spy.calls == []


def test_valid_plan_goes_to_render_with_the_filename(render_spy: _RenderSpy) -> None:
    response, body = _remux_and_read(_record())
    assert body == b"rendered"
    assert len(render_spy.calls) == 1
    args, filename, binary = render_spy.calls[0]
    assert filename == "tiktok_1.mp4"
    assert binary == FFMPEG_BINARY
    assert args[-3:] == ["-f", "mp4", "pipe:1"]


def test_container_comes_from_the_last_dot(render_spy: _RenderSpy) -> None:
    # cobalt: filename.split('.').pop()
    _remux_and_read(_record(filename="a.b.c.mkv"))
    args, _, _ = render_spy.calls[0]
    assert args[-3:] == ["-f", "matroska", "pipe:1"]


def _registered() -> list[InternalStream]:
    return LAST_INTERNAL[-1].registry.streams()


def test_ffmpeg_gets_internal_urls_and_no_headers(render_spy: _RenderSpy) -> None:
    _remux_and_read(_record(subtitles_url=f"{CDN}/s.vtt"))
    args, _, _ = render_spy.calls[0]
    assert "-headers" not in args
    assert COOKIE not in " ".join(args)  # the cookie never reaches the process list
    inputs = [args[i + 1] for i, arg in enumerate(args) if arg == "-i"]
    assert len(inputs) == 2  # the video and the subtitles
    for url in inputs:
        assert url.startswith("http://127.0.0.1:")
        assert "/itunnel?id=" in url


def test_the_internal_streams_keep_the_upstream_headers(
    render_spy: _RenderSpy,
) -> None:
    _remux_and_read(_record(subtitles_url=f"{CDN}/s.vtt"))
    streams = _registered()
    assert [s.url for s in streams] == [f"{CDN}/v.mp4", f"{CDN}/s.vtt"]
    for stream in streams:
        assert stream.service == "tiktok"
        assert stream.headers == {"cookie": COOKIE}  # the record's headers, as given


def test_subtitles_reach_the_arguments(render_spy: _RenderSpy) -> None:
    _remux_and_read(_record(subtitles_url=f"{CDN}/s.vtt"))
    args, _, _ = render_spy.calls[0]
    assert "mov_text" in args
    assert f"{CDN}/s.vtt" in [s.url for s in _registered()]


# --- mute goes through the same function (Phase 6, item 3a) --------------------------
#
# cobalt: stream/stream.js lines 16-19 send merge, remux and mute to ffmpeg's remux.


def test_mute_plan_drops_the_audio(render_spy: _RenderSpy) -> None:
    response, body = _remux_and_read(_record("mute", filename="tiktok_1_mute.mp4"))
    assert body == b"rendered"
    assert len(render_spy.calls) == 1
    args, filename, _ = render_spy.calls[0]
    assert filename == "tiktok_1_mute.mp4"
    assert "-an" in args
    assert "-c:a" not in args
    assert args[-3:] == ["-f", "mp4", "pipe:1"]


@pytest.mark.parametrize("processing", ["merge", "remux"])
def test_merge_and_remux_keep_the_audio(
    render_spy: _RenderSpy, processing: ProcessingType
) -> None:
    urls = (
        [f"{CDN}/v.mp4", f"{CDN}/a.m4a"] if processing == "merge" else [f"{CDN}/v.mp4"]
    )
    _remux_and_read(_record(processing, urls))
    args, _, _ = render_spy.calls[0]
    assert "-an" not in args
    assert args[args.index("-c:a") + 1] == "copy"


def test_mute_plan_keeps_its_subtitles(render_spy: _RenderSpy) -> None:
    # cobalt: match-action.js line 36 gives `subtitles` to every tunnel.
    _remux_and_read(_record("mute", subtitles_url=f"{CDN}/s.vtt"))
    args, _, _ = render_spy.calls[0]
    assert f"{CDN}/s.vtt" in [s.url for s in _registered()]
    assert "mov_text" in args
    assert "-an" in args


# --- real ffmpeg against a local "CDN" ------------------------------------------------


@dataclass
class _Cdn:
    base: str
    directory: Path
    requests: list[tuple[str, dict[str, str]]]


def _make_media(directory: Path) -> None:
    """Tiny files with encoders every ffmpeg build has (mpeg4, aac)."""
    # Codec options go after every -i: before an -i they would be read as options
    # for that input (the same rule as -headers, ADR 0014).
    video_in = ["-f", "lavfi", "-i", "testsrc=size=64x48:rate=5"]
    audio_in = ["-f", "lavfi", "-i", "sine=frequency=440"]
    video_out = ["-c:v", "mpeg4"]
    audio_out = ["-c:a", "aac"]
    jobs = {
        "av.mp4": [
            *video_in, *audio_in, "-map", "0:v", "-map", "1:a", *video_out, *audio_out
        ],
        "v.mp4": [*video_in, *video_out],  # a video with no audio track
        "a.m4a": [*audio_in, *audio_out],
    }  # fmt: skip
    for name, args in jobs.items():
        subprocess.run(
            [FFMPEG_BINARY, "-nostdin", "-loglevel", "error", "-y", *args,
             "-t", "1", str(directory / name)],
            check=True,
        )  # fmt: skip
    (directory / "s.vtt").write_text("WEBVTT\n\n00:00.000 --> 00:00.500\nhello\n")


@pytest.fixture(scope="module")
def cdn(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Cdn]:
    if shutil.which(FFMPEG_BINARY) is None:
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
         "format=format_name:stream=codec_type,codec_name", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    parsed: dict[str, Any] = json.loads(out)
    return parsed


def _stream_types(probe: dict[str, Any]) -> list[str]:
    return sorted(stream["codec_type"] for stream in probe["streams"])


@needs_ffmpeg
def test_remux_with_subtitles_gives_one_mp4(fresh_cdn: _Cdn, tmp_path: Path) -> None:
    # The TikTok case: one MP4 plus a WebVTT file become one MP4 with a
    # mov_text subtitle track.
    record = _record(
        urls=[f"{fresh_cdn.base}/av.mp4"], subtitles_url=f"{fresh_cdn.base}/s.vtt"
    )
    response, body = _remux_and_read(record)
    assert response.status_code == 200
    assert response.headers["content-disposition"] == (
        'attachment; filename="tiktok_1.mp4"'
    )
    probe = _probe(body, tmp_path)
    assert "mp4" in probe["format"]["format_name"]
    assert _stream_types(probe) == ["audio", "subtitle", "video"]
    codecs = {s["codec_type"]: s["codec_name"] for s in probe["streams"]}
    assert codecs == {"video": "mpeg4", "audio": "aac", "subtitle": "mov_text"}


@needs_ffmpeg
def test_merge_joins_video_and_audio(fresh_cdn: _Cdn, tmp_path: Path) -> None:
    record = _record("merge", [f"{fresh_cdn.base}/v.mp4", f"{fresh_cdn.base}/a.m4a"])
    response, body = _remux_and_read(record)
    assert response.status_code == 200
    assert _stream_types(_probe(body, tmp_path)) == ["audio", "video"]


@needs_ffmpeg
def test_merge_into_mkv(fresh_cdn: _Cdn, tmp_path: Path) -> None:
    record = _record(
        "merge",
        [f"{fresh_cdn.base}/v.mp4", f"{fresh_cdn.base}/a.m4a"],
        filename="x.mkv",
    )
    response, body = _remux_and_read(record)
    assert response.status_code == 200
    probe = _probe(body, tmp_path)
    assert "matroska" in probe["format"]["format_name"]
    assert _stream_types(probe) == ["audio", "video"]


@needs_ffmpeg
def test_remux_of_a_silent_video_works(fresh_cdn: _Cdn, tmp_path: Path) -> None:
    # cobalt's `-map 0:a:0` fails here ("matches no streams"); `0:a:0?` doesn't.
    response, body = _remux_and_read(_record(urls=[f"{fresh_cdn.base}/v.mp4"]))
    assert response.status_code == 200
    assert _stream_types(_probe(body, tmp_path)) == ["video"]


@needs_ffmpeg
def test_mute_drops_the_audio_track(fresh_cdn: _Cdn, tmp_path: Path) -> None:
    record = _record("mute", [f"{fresh_cdn.base}/av.mp4"], filename="tiktok_1_mute.mp4")
    response, body = _remux_and_read(record)
    assert response.status_code == 200
    assert response.headers["content-disposition"] == (
        'attachment; filename="tiktok_1_mute.mp4"'
    )
    probe = _probe(body, tmp_path)
    assert "mp4" in probe["format"]["format_name"]
    assert _stream_types(probe) == ["video"]


@needs_ffmpeg
def test_mute_keeps_the_subtitles(fresh_cdn: _Cdn, tmp_path: Path) -> None:
    record = _record(
        "mute",
        [f"{fresh_cdn.base}/av.mp4"],
        subtitles_url=f"{fresh_cdn.base}/s.vtt",
    )
    response, body = _remux_and_read(record)
    assert response.status_code == 200
    assert _stream_types(_probe(body, tmp_path)) == ["subtitle", "video"]


@needs_ffmpeg
def test_mute_of_a_silent_video_works(fresh_cdn: _Cdn, tmp_path: Path) -> None:
    # Nothing to drop: the optional map matches nothing and `-an` changes nothing.
    response, body = _remux_and_read(_record("mute", [f"{fresh_cdn.base}/v.mp4"]))
    assert response.status_code == 200
    assert _stream_types(_probe(body, tmp_path)) == ["video"]


@needs_ffmpeg
def test_every_input_is_fetched_with_the_headers(fresh_cdn: _Cdn) -> None:
    record = _record(
        "merge",
        [f"{fresh_cdn.base}/v.mp4", f"{fresh_cdn.base}/a.m4a"],
        subtitles_url=f"{fresh_cdn.base}/s.vtt",
    )
    response, _ = _remux_and_read(record)
    assert response.status_code == 200
    assert {path for path, _ in fresh_cdn.requests} == {"/v.mp4", "/a.m4a", "/s.vtt"}
    for _, headers in fresh_cdn.requests:
        assert headers["cookie"] == COOKIE
        assert headers["user-agent"] == GENERIC_USER_AGENT
        assert headers["referer"] == "https://www.tiktok.com/"


@needs_ffmpeg
def test_cdn_refusing_the_request_gives_500(fresh_cdn: _Cdn) -> None:
    # No cookie: the "CDN" answers 403, ffmpeg writes nothing, render answers 500.
    record = _record(urls=[f"{fresh_cdn.base}/av.mp4"], headers={})
    response, body = _remux_and_read(record)
    assert response.status_code == 500
    assert body == b""


@needs_ffmpeg
def test_file_url_is_refused_by_the_whitelist(fresh_cdn: _Cdn) -> None:
    # A hostile upstream answer must not make ffmpeg stream a local file.
    record = _record(urls=[(fresh_cdn.directory / "av.mp4").as_uri()])
    response, body = _remux_and_read(record)
    assert response.status_code == 500
    assert body == b""
