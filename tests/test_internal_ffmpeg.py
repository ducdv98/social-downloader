"""The internal tunnel with the real ffmpeg and a real socket (ADR 0040).

A local HTTP server plays the CDN: it serves tiny files made with lavfi, an HLS
playlist (plain and AES-128 encrypted), answers 403 to the first request of a file
that carries no `Range` header (like Bilibili's Akamai), and records every request.
"""

import asyncio
import functools
import json
import shutil
import subprocess
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import Response
from starlette.types import Message, Scope
from support import internal_tunnel

from social_downloader.api.tunnel import remux
from social_downloader.domain.action import TunnelPlan
from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.infra.ffmpeg import FFMPEG_BINARY, FfmpegSlots

needs_ffmpeg = pytest.mark.skipif(
    shutil.which(FFMPEG_BINARY) is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are not installed",
)
COOKIE = "session=abc"


@dataclass
class Cdn:
    base: str
    requests: list[tuple[str, dict[str, str]]] = field(default_factory=list)
    needs_range_first: bool = False
    seen_ranged: set[str] = field(default_factory=set)


def _ffmpeg(*args: str) -> None:
    subprocess.run(
        [FFMPEG_BINARY, "-nostdin", "-loglevel", "error", "-y", *args], check=True
    )


def _make_files(directory: Path) -> None:
    video = ["-f", "lavfi", "-i", "testsrc=size=64x48:rate=5"]
    audio = ["-f", "lavfi", "-i", "sine=frequency=440"]
    # An ordinary MP4: its index (moov) is at the END, so ffmpeg must seek to read it.
    _ffmpeg(
        *video, *audio, "-map", "0:v", "-map", "1:a",
        "-c:v", "mpeg4", "-c:a", "aac", "-t", "2", str(directory / "av.mp4"),
    )  # fmt: skip

    # Separate tracks, as YouTube serves them (no index problem: the video is MP4).
    _ffmpeg(*video, "-c:v", "mpeg4", "-t", "2", str(directory / "v.mp4"))
    _ffmpeg(*audio, "-c:a", "aac", "-t", "2", str(directory / "a.m4a"))

    hls = directory / "hls"
    hls.mkdir()
    _ffmpeg(*video, *audio, "-map", "0:v", "-map", "1:a", "-c:v", "mpeg2video",
            "-c:a", "aac", "-t", "3", "-f", "hls", "-hls_time", "1",
            "-hls_playlist_type", "vod", "-hls_segment_filename",
            str(hls / "seg%d.ts"), str(hls / "index.m3u8"))  # fmt: skip

    enc = directory / "enc"
    enc.mkdir()
    (enc / "key.bin").write_bytes(bytes(range(16)))
    (enc / "key.info").write_text(f"key.bin\n{enc / 'key.bin'}\n")
    _ffmpeg(*video, *audio, "-map", "0:v", "-map", "1:a", "-c:v", "mpeg2video",
            "-c:a", "aac", "-t", "3", "-f", "hls", "-hls_time", "1",
            "-hls_playlist_type", "vod", "-hls_key_info_file", str(enc / "key.info"),
            "-hls_segment_filename", str(enc / "seg%d.ts"),
            str(enc / "index.m3u8"))  # fmt: skip

    # A master playlist that points at the media playlist with a relative path.
    master = directory / "master"
    master.mkdir()
    (master / "master.m3u8").write_text(
        "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=100000,RESOLUTION=64x48\n"
        "../hls/index.m3u8\n"
    )


@pytest.fixture(scope="module")
def cdn(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Cdn]:
    if shutil.which(FFMPEG_BINARY) is None:
        pytest.skip("ffmpeg is not installed")
    directory = tmp_path_factory.mktemp("cdn")
    _make_files(directory)
    state = Cdn(base="")

    class Handler(SimpleHTTPRequestHandler):
        def do_GET(self) -> None:
            headers = {k.lower(): v for k, v in self.headers.items()}
            state.requests.append((self.path, headers))
            # /master/ plays the service's API host, which needs no cookie.
            if headers.get("cookie") != COOKIE and not self.path.startswith("/master/"):
                self.send_error(403)
                return
            if state.needs_range_first and self.path.endswith(".mp4"):
                if "range" not in headers and self.path not in state.seen_ranged:
                    self.send_error(403)
                    return
                state.seen_ranged.add(self.path)
            super().do_GET()

        def do_HEAD(self) -> None:
            state.requests.append((self.path, {"method": "HEAD"}))
            super().do_HEAD()

        def log_message(self, format: str, *args: Any) -> None:
            pass

        def guess_type(self, path: Any) -> str:
            if str(path).endswith(".m3u8"):
                return "application/vnd.apple.mpegurl"
            return super().guess_type(path)

        def end_headers(self) -> None:
            self.send_header("Accept-Ranges", "bytes")
            super().end_headers()

    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(Handler, directory=str(directory))
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        state.base = f"http://127.0.0.1:{server.server_address[1]}"
        yield state
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def fresh(cdn: Cdn) -> Cdn:
    cdn.requests.clear()
    cdn.seen_ranged.clear()
    cdn.needs_range_first = False
    return cdn


def _record(
    urls: list[str],
    *,
    service: str = "rutube",
    is_hls: bool = False,
    filename: str = "out.mp4",
) -> TunnelRecord:
    return TunnelRecord(
        plan=TunnelPlan(
            processing="merge" if len(urls) == 2 else "remux",
            urls=tuple(urls),
            filename=filename,
            is_hls=is_hls,
        ),
        service=service,
        headers={"cookie": COOKIE},
    )


async def _drain(response: Response) -> bytes:
    chunks: list[bytes] = []

    async def receive() -> Message:
        await asyncio.Event().wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        if message["type"] == "http.response.body" and message.get("body"):
            chunks.append(message["body"])

    scope: Scope = {"type": "http", "asgi": {"spec_version": "2.3"}}
    await response(scope, receive, send)
    return b"".join(chunks)


def _run(record: TunnelRecord) -> tuple[Response, bytes, int]:
    """Run remux; returns the response, its body and the registry size afterwards."""

    async def scenario() -> tuple[Response, bytes, int]:
        async with httpx.AsyncClient() as client, internal_tunnel(client) as internal:
            response = await remux(
                client, record, slots=FfmpegSlots(), internal=internal
            )
            body = await _drain(response)
            return response, body, len(internal.registry)

    return asyncio.run(scenario())


def _streams(data: bytes, tmp_path: Path) -> list[str]:
    path = tmp_path / "out"
    path.write_bytes(data)
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name",
         "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    parsed: dict[str, Any] = json.loads(out)
    return sorted(f"{s['codec_type']}:{s['codec_name']}" for s in parsed["streams"])


# --- HLS ---


@needs_ffmpeg
def test_hls_playlist_is_played_through_the_tunnel(fresh: Cdn, tmp_path: Path) -> None:
    record = _record([f"{fresh.base}/hls/index.m3u8"], is_hls=True)
    response, body, _ = _run(record)
    assert response.status_code == 200
    assert _streams(body, tmp_path) == ["audio:aac", "video:mpeg2video"]
    paths = {path for path, _ in fresh.requests}
    assert "/hls/index.m3u8" in paths
    assert {"/hls/seg0.ts", "/hls/seg1.ts"} <= paths  # segments came through us
    for _, headers in fresh.requests:
        assert headers.get("cookie", COOKIE) == COOKIE  # every request had the cookie


@needs_ffmpeg
def test_master_playlist_with_a_relative_variant(fresh: Cdn, tmp_path: Path) -> None:
    record = _record([f"{fresh.base}/master/master.m3u8"], is_hls=True)
    response, body, _ = _run(record)
    assert response.status_code == 200
    assert _streams(body, tmp_path) == ["audio:aac", "video:mpeg2video"]
    paths = {path for path, _ in fresh.requests}
    assert {"/master/master.m3u8", "/hls/index.m3u8"} <= paths


@needs_ffmpeg
def test_encrypted_segments_are_decrypted_by_ffmpeg(fresh: Cdn, tmp_path: Path) -> None:
    record = _record([f"{fresh.base}/enc/index.m3u8"], is_hls=True)
    response, body, _ = _run(record)
    assert response.status_code == 200
    assert _streams(body, tmp_path) == ["audio:aac", "video:mpeg2video"]
    paths = {path for path, _ in fresh.requests}
    assert "/enc/key.bin" in paths  # the key went through the tunnel as well


@needs_ffmpeg
def test_hls_audio_is_reencoded_for_an_exception_service(
    fresh: Cdn, tmp_path: Path
) -> None:
    # `aac_adtstoasc` turns the ADTS audio of .ts segments into what MP4 stores.
    record = _record([f"{fresh.base}/hls/index.m3u8"], is_hls=True, service="vimeo")
    response, body, _ = _run(record)
    assert response.status_code == 200
    assert "audio:aac" in _streams(body, tmp_path)


# --- cleanup and cookies ---


@needs_ffmpeg
def test_the_registry_is_empty_when_the_response_ends(fresh: Cdn) -> None:
    record = _record([f"{fresh.base}/hls/index.m3u8"], is_hls=True)
    _, _, left = _run(record)
    assert left == 0  # the playlist, its segments and the outer inputs are all gone


# --- Range and chunks ---


@needs_ffmpeg
def test_an_mp4_with_its_index_at_the_end_works(fresh: Cdn, tmp_path: Path) -> None:
    # ffmpeg must seek to the end to find the index: it needs `Range` to reach us.
    record = _record([f"{fresh.base}/av.mp4"])
    response, body, _ = _run(record)
    assert response.status_code == 200
    assert _streams(body, tmp_path) == ["audio:aac", "video:mpeg4"]
    assert any("range" in headers for _, headers in fresh.requests)


@needs_ffmpeg
def test_chunked_reads_feed_ffmpeg(fresh: Cdn, tmp_path: Path) -> None:
    record = _record([f"{fresh.base}/av.mp4"], service="vk")
    response, body, _ = _run(record)
    assert response.status_code == 200
    assert _streams(body, tmp_path) == ["audio:aac", "video:mpeg4"]
    methods = [h.get("method") for _, h in fresh.requests]
    assert "HEAD" in methods  # the size is asked first
    assert all("range" in h for _, h in fresh.requests if "method" not in h)


@needs_ffmpeg
def test_a_cdn_that_wants_a_range_on_the_first_request(
    fresh: Cdn, tmp_path: Path
) -> None:
    # Bilibili's Akamai answered 403 to ffmpeg's first plain request (ADR 0040).
    fresh.needs_range_first = True
    record = _record([f"{fresh.base}/av.mp4"], service="bilibili")
    response, body, _ = _run(record)
    assert response.status_code == 200
    assert _streams(body, tmp_path) == ["audio:aac", "video:mpeg4"]
