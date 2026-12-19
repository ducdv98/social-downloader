"""convert_gif(): gif plans through the real ffmpeg (Phase 6, item 4).

cobalt: stream/ffmpeg.js lines 192-209 (`convertGif`).

The guard tests replace render with a spy, so they need no ffmpeg. The others run
the real ffmpeg against a local HTTP server that plays the CDN (like the one in
test_tunnel_audio.py: it answers 403 without the cookie), then ffprobe reads what
came out.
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
from social_downloader.api.tunnel import convert_gif
from social_downloader.domain.action import AudioSettings, ProcessingType, TunnelPlan
from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.infra.ffmpeg import FFMPEG_BINARY, FfmpegSlots
from social_downloader.infra.ffmpeg_args import GIF_FILTER
from social_downloader.infra.http import GENERIC_USER_AGENT

HAS_FFMPEG = (
    shutil.which(FFMPEG_BINARY) is not None and shutil.which("ffprobe") is not None
)

needs_ffmpeg = pytest.mark.skipif(
    not HAS_FFMPEG, reason="ffmpeg and ffprobe are not installed"
)

COOKIE = "auth_token=abc"
CDN = "https://video.twimg.com"


def _record(
    processing: ProcessingType = "gif",
    urls: Sequence[str] = (f"{CDN}/tweet_video/g.mp4",),
    *,
    filename: str = "twitter_1.gif",
    headers: Mapping[str, str] | None = None,
    audio: AudioSettings | None = None,
) -> TunnelRecord:
    return TunnelRecord(
        plan=TunnelPlan(
            processing=processing,
            urls=tuple(urls),
            filename=filename,
            audio=audio,
        ),
        service="twitter",
        headers={"cookie": COOKIE} if headers is None else headers,
    )


# --- ASGI helpers (the same fakes as in test_tunnel_audio.py) -------------------------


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
            response = await convert_gif(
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
    """Replace the render that convert_gif looks up in api/tunnel.py."""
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
    pytest.param(_record(urls=[]), id="no url"),
    pytest.param(_record(urls=[f"{CDN}/g.mp4", f"{CDN}/a.m4a"]), id="two urls"),
    pytest.param(_record("proxy", filename="x.mp4"), id="proxy"),
    pytest.param(_record("remux", filename="x.mp4"), id="remux"),
    pytest.param(_record("merge", filename="x.mp4"), id="merge"),
    pytest.param(_record("mute", filename="x_mute.mp4"), id="mute"),
    pytest.param(
        _record(
            "audio",
            filename="x_audio.mp3",
            audio=AudioSettings(format="mp3", bitrate="128", copy=False),
        ),
        id="audio",
    ),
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
    assert filename == "twitter_1.gif"
    assert binary == FFMPEG_BINARY
    assert args[-7:] == ["-vf", GIF_FILTER, "-loop", "0", "-f", "gif", "pipe:1"]
    assert args[args.index("-i") + 1].startswith("http://127.0.0.1:")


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

WIDTH, HEIGHT, FRAMES = 64, 48, 5


@dataclass
class _Cdn:
    base: str
    directory: Path
    requests: list[tuple[str, dict[str, str]]]


def _make_media(directory: Path) -> None:
    """A silent clip, like Twitter's animated_gif, and one with sound."""
    video = ["-f", "lavfi", "-i", f"testsrc=size={WIDTH}x{HEIGHT}:rate={FRAMES}"]
    common = ["-c:v", "mpeg4", "-t", "1"]
    subprocess.run(
        [FFMPEG_BINARY, "-nostdin", "-loglevel", "error", "-y",
         *video, *common, str(directory / "silent.mp4")],
        check=True,
    )  # fmt: skip
    subprocess.run(
        [FFMPEG_BINARY, "-nostdin", "-loglevel", "error", "-y",
         *video, "-f", "lavfi", "-i", "sine=frequency=440",
         "-map", "0:v", "-map", "1:a", *common, "-c:a", "aac",
         str(directory / "av.mp4")],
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
        ["ffprobe", "-v", "error", "-count_frames", "-show_entries",
         "format=format_name:stream=codec_type,codec_name,width,height,nb_read_frames",
         "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    parsed: dict[str, Any] = json.loads(out)
    return parsed


@needs_ffmpeg
@pytest.mark.parametrize("source", ["silent.mp4", "av.mp4"])
def test_the_clip_comes_out_as_a_gif(
    fresh_cdn: _Cdn, tmp_path: Path, source: str
) -> None:
    response, body = _convert_and_read(_record(urls=[f"{fresh_cdn.base}/{source}"]))
    assert response.status_code == 200
    assert response.headers["content-disposition"] == (
        'attachment; filename="twitter_1.gif"'
    )
    assert body.startswith(b"GIF89a")  # the GIF signature
    probe = _probe(body, tmp_path)
    assert probe["format"]["format_name"] == "gif"
    # One video stream, even when the source had sound: a gif has no audio.
    assert [s["codec_type"] for s in probe["streams"]] == ["video"]
    stream = probe["streams"][0]
    assert stream["codec_name"] == "gif"
    # scale=-1:-1 keeps the size; every frame of the source is kept.
    assert (stream["width"], stream["height"]) == (WIDTH, HEIGHT)
    assert stream["nb_read_frames"] == str(FRAMES)


@needs_ffmpeg
def test_the_gif_loops_forever(fresh_cdn: _Cdn) -> None:
    # The NETSCAPE2.0 block holds the loop count: sub-block size 3, id 1, then the
    # count as two little-endian bytes, where 0 means forever. ffmpeg's default is
    # also 0, so this checks the output; test_gif_args is what pins `-loop 0`.
    _, body = _convert_and_read(_record(urls=[f"{fresh_cdn.base}/silent.mp4"]))
    start = body.find(b"NETSCAPE2.0")
    assert start != -1
    assert body[start + 11 : start + 16] == b"\x03\x01\x00\x00\x00"


@needs_ffmpeg
def test_the_source_is_fetched_with_the_headers(fresh_cdn: _Cdn) -> None:
    response, _ = _convert_and_read(_record(urls=[f"{fresh_cdn.base}/silent.mp4"]))
    assert response.status_code == 200
    assert {path for path, _ in fresh_cdn.requests} == {"/silent.mp4"}
    for _, headers in fresh_cdn.requests:
        assert headers["cookie"] == COOKIE
        assert headers["user-agent"] == GENERIC_USER_AGENT


@needs_ffmpeg
def test_cdn_refusing_the_request_gives_500(fresh_cdn: _Cdn) -> None:
    record = _record(urls=[f"{fresh_cdn.base}/silent.mp4"], headers={})
    response, body = _convert_and_read(record)
    assert response.status_code == 500
    assert body == b""


@needs_ffmpeg
def test_file_url_is_refused_by_the_whitelist(fresh_cdn: _Cdn) -> None:
    record = _record(urls=[(fresh_cdn.directory / "silent.mp4").as_uri()])
    response, body = _convert_and_read(record)
    assert response.status_code == 500
    assert body == b""
