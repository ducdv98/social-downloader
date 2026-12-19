"""The internal tunnel's route: who may call it, what it fetches and how it streams.

The route is called through httpx's ASGI transport, so no socket is needed, and the
"CDN" is an httpx mock transport that records what it was asked. The real server
(a socket on 127.0.0.1, real ffmpeg) is covered by test_internal_ffmpeg.py.
"""

import asyncio
from collections.abc import AsyncIterator, Iterator, MutableMapping
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from social_downloader.domain.action import TunnelPlan
from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.infra.http import GENERIC_USER_AGENT
from social_downloader.infra.internal_tunnel import (
    ChunkedReadFailed,
    InternalTunnel,
    _ChunkedStream,
)

CDN = "https://cdn.example"
COOKIE = "c=1"


class _Bytes(httpx.AsyncByteStream):
    """A body that is still unread when the tunnel streams it (like a real CDN)."""

    def __init__(self, data: bytes) -> None:
        self.data = data

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self.data


def reply(status: int, data: bytes = b"", **headers: str) -> httpx.Response:
    headers.setdefault("content-length", str(len(data)))
    return httpx.Response(status, headers=headers, stream=_Bytes(data))


@dataclass
class FakeCdn:
    """Answers GETs and HEADs for files in ``files``; records every request."""

    files: dict[str, bytes] = field(default_factory=dict)
    content_types: dict[str, str] = field(default_factory=dict)
    refuse_first: int = 0  # answer 403 to this many requests before any success
    ignore_range: bool = False
    requests: list[httpx.Request] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.refuse_first > 0:
            self.refuse_first -= 1
            return httpx.Response(403)
        path = request.url.path
        data = self.files.get(path)
        if data is None:
            return httpx.Response(404)
        headers = {"content-type": self.content_types.get(path, "video/mp4")}
        if request.method == "HEAD":
            return httpx.Response(
                200, headers={**headers, "content-length": str(len(data))}
            )
        wanted = request.headers.get("range")
        if wanted and not self.ignore_range:
            first, _, last = wanted.removeprefix("bytes=").partition("-")
            start = int(first)
            end = min(int(last), len(data) - 1) if last else len(data) - 1
            return reply(
                206,
                data[start : end + 1],
                **headers,
                **{"content-range": f"bytes {start}-{end}/{len(data)}"},
            )
        return reply(200, data, **headers)


def _record(service: str = "tiktok", *, is_hls: bool = False) -> TunnelRecord:
    return TunnelRecord(
        plan=TunnelPlan(processing="remux", urls=(), filename="x.mp4", is_hls=is_hls),
        service=service,
        headers={"cookie": COOKIE},
    )


@dataclass
class Rig:
    tunnel: InternalTunnel
    cdn: FakeCdn

    def url(self, path: str, *, service: str = "tiktok", is_hls: bool = False) -> str:
        """Register one stream and return its path and query on the internal server."""
        inputs = self.tunnel.open(_record(service, is_hls=is_hls), [f"{CDN}{path}"])
        assert inputs is not None
        return inputs.urls[0].removeprefix("http://127.0.0.1:0")

    async def get(
        self,
        target: str,
        *,
        host: str = "127.0.0.1",
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        transport = httpx.ASGITransport(app=self.tunnel.app(), client=(host, 5000))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://internal"
        ) as client:
            return await client.get(target, headers=headers)


@pytest.fixture
def rig() -> Iterator[Rig]:
    cdn = FakeCdn()
    client = httpx.AsyncClient(transport=httpx.MockTransport(cdn))
    tunnel = InternalTunnel(client, chunk_size=10, retries=2, retry_delay=0)
    yield Rig(tunnel, cdn)
    asyncio.run(client.aclose())


# --- who may call it ------------------------------------------------------------------


def test_a_caller_that_is_not_local_gets_403(rig: Rig) -> None:
    rig.cdn.files["/a.mp4"] = b"abc"
    target = rig.url("/a.mp4")
    response = asyncio.run(rig.get(target, host="203.0.113.7"))
    assert response.status_code == 403
    assert rig.cdn.requests == []  # nothing was fetched for a stranger


@pytest.mark.parametrize("host", ["127.0.0.1", "::1"])
def test_local_callers_are_served(rig: Rig, host: str) -> None:
    rig.cdn.files["/a.mp4"] = b"abc"
    response = asyncio.run(rig.get(rig.url("/a.mp4"), host=host))
    assert response.status_code == 200
    assert response.content == b"abc"


@pytest.mark.parametrize(
    ("target", "status"),
    [
        ("/itunnel", 400),
        ("/itunnel?id=short", 400),
        ("/itunnel?id=" + "A" * 23, 400),
        ("/itunnel?id=" + "A" * 22, 404),
        ("/other", 404),
    ],
)
def test_bad_ids(rig: Rig, target: str, status: int) -> None:
    assert asyncio.run(rig.get(target)).status_code == status


def test_a_closed_stream_is_gone(rig: Rig) -> None:
    rig.cdn.files["/a.mp4"] = b"abc"
    inputs = rig.tunnel.open(_record(), [f"{CDN}/a.mp4"])
    assert inputs is not None
    target = inputs.urls[0].removeprefix("http://127.0.0.1:0")
    rig.tunnel.close(inputs.owner)
    assert asyncio.run(rig.get(target)).status_code == 404


# --- registering ----------------------------------------------------------------------


def test_open_refuses_a_header_with_a_line_break(rig: Rig) -> None:
    record = TunnelRecord(
        plan=TunnelPlan(processing="remux", urls=(), filename="x.mp4"),
        service="tiktok",
        headers={"cookie": "c=1\r\nX-Evil: 1"},
    )
    assert rig.tunnel.open(record, [f"{CDN}/a.mp4"]) is None
    assert len(rig.tunnel.registry) == 0


def test_open_registers_inputs_and_subtitles_under_one_owner(rig: Rig) -> None:
    inputs = rig.tunnel.open(
        _record(), [f"{CDN}/v.mp4", f"{CDN}/a.m4a"], f"{CDN}/s.vtt"
    )
    assert inputs is not None
    assert len(inputs.urls) == 2
    assert inputs.subtitles_url is not None
    assert len(rig.tunnel.registry) == 3
    rig.tunnel.close(inputs.owner)
    assert len(rig.tunnel.registry) == 0


def test_two_outer_tunnels_do_not_close_each_other(rig: Rig) -> None:
    first = rig.tunnel.open(_record(), [f"{CDN}/a.mp4"])
    second = rig.tunnel.open(_record(), [f"{CDN}/b.mp4"])
    assert first is not None and second is not None
    rig.tunnel.close(first.owner)
    assert len(rig.tunnel.registry) == 1


# --- the generic stream ---------------------------------------------------------------


def test_the_upstream_gets_the_record_headers(rig: Rig) -> None:
    rig.cdn.files["/a.mp4"] = b"abc"
    asyncio.run(rig.get(rig.url("/a.mp4", service="tiktok")))
    sent = rig.cdn.requests[-1].headers
    assert sent["cookie"] == COOKIE
    assert sent["user-agent"] == GENERIC_USER_AGENT
    assert sent["referer"] == "https://www.tiktok.com/"  # SERVICE_HEADERS
    assert sent["accept-encoding"] == "identity"


def test_ffmpegs_own_headers_are_not_forwarded(rig: Rig) -> None:
    rig.cdn.files["/a.mp4"] = b"abc"
    asyncio.run(
        rig.get(
            rig.url("/a.mp4"),
            headers={"user-agent": "Lavf/61", "icy-metadata": "1", "cookie": "evil=1"},
        )
    )
    sent = rig.cdn.requests[-1].headers
    assert sent["user-agent"] == GENERIC_USER_AGENT
    assert sent["cookie"] == COOKIE
    assert "icy-metadata" not in sent


def test_a_range_request_is_passed_on_and_answered_with_206(rig: Rig) -> None:
    # MP4 files with the index at the end make ffmpeg ask for the tail first.
    rig.cdn.files["/a.mp4"] = bytes(range(100))
    response = asyncio.run(rig.get(rig.url("/a.mp4"), headers={"range": "bytes=90-"}))
    assert rig.cdn.requests[-1].headers["range"] == "bytes=90-"
    assert response.status_code == 206
    assert response.content == bytes(range(90, 100))
    assert response.headers["content-range"] == "bytes 90-99/100"


def test_the_body_and_its_headers_are_streamed(rig: Rig) -> None:
    rig.cdn.files["/a.mp4"] = b"x" * 40
    rig.cdn.content_types["/a.mp4"] = "video/mp4"
    response = asyncio.run(rig.get(rig.url("/a.mp4")))
    assert response.content == b"x" * 40
    assert response.headers["content-type"] == "video/mp4"
    assert response.headers["content-length"] == "40"


def test_an_upstream_error_status_is_passed_on(rig: Rig) -> None:
    response = asyncio.run(rig.get(rig.url("/missing.mp4")))
    assert response.status_code == 404


# --- retry after 403 ------------------------------------------------------------------


def test_a_403_is_retried_and_the_stream_succeeds(rig: Rig) -> None:
    rig.cdn.files["/a.mp4"] = b"abc"
    rig.cdn.refuse_first = 2
    response = asyncio.run(rig.get(rig.url("/a.mp4")))
    assert response.status_code == 200
    assert response.content == b"abc"
    assert len(rig.cdn.requests) == 3


def test_a_403_that_never_stops_is_passed_on(rig: Rig) -> None:
    rig.cdn.files["/a.mp4"] = b"abc"
    rig.cdn.refuse_first = 99
    response = asyncio.run(rig.get(rig.url("/a.mp4")))
    assert response.status_code == 403
    assert len(rig.cdn.requests) == 3  # the first try and two retries


def test_a_network_error_is_retried_then_gives_502() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        raise httpx.ConnectError("down")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    tunnel = InternalTunnel(client, retries=2, retry_delay=0)
    rig = Rig(tunnel, FakeCdn())
    response = asyncio.run(rig.get(rig.url("/a.mp4")))
    assert response.status_code == 502
    assert len(calls) == 3


# --- HLS playlists --------------------------------------------------------------------

PLAYLIST = (
    b"#EXTM3U\n#EXT-X-TARGETDURATION:4\n"
    b'#EXT-X-KEY:METHOD=AES-128,URI="key.bin"\n'
    b"#EXTINF:4,\nseg0.ts\n#EXTINF:4,\nseg1.ts\n#EXT-X-ENDLIST\n"
)


def test_a_playlist_is_rewritten_and_its_children_are_served(rig: Rig) -> None:
    rig.cdn.files["/p/index.m3u8"] = PLAYLIST
    rig.cdn.content_types["/p/index.m3u8"] = "application/vnd.apple.mpegurl"
    rig.cdn.files["/p/seg0.ts"] = b"SEG0"
    rig.cdn.files["/p/key.bin"] = b"K" * 16
    response = asyncio.run(rig.get(rig.url("/p/index.m3u8", is_hls=True)))
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/vnd.apple.mpegurl"
    assert "content-length" not in response.headers or int(
        response.headers["content-length"]
    ) == len(response.content)
    lines = response.text.splitlines()
    internal = [line for line in lines if line.startswith("http://127.0.0.1:")]
    assert len(internal) == 2  # the two segments; the key is inside a tag
    assert 'URI="http://127.0.0.1:' in response.text
    assert "cdn.example" not in response.text

    # The first segment and the key really come back through the tunnel, with headers.
    segment = asyncio.run(rig.get(internal[0].removeprefix("http://127.0.0.1:0")))
    assert segment.content == b"SEG0"
    assert rig.cdn.requests[-1].headers["cookie"] == COOKIE
    key_line = next(line for line in lines if line.startswith("#EXT-X-KEY"))
    key_url = key_line.split('URI="')[1].split('"')[0]
    key = asyncio.run(rig.get(key_url.removeprefix("http://127.0.0.1:0")))
    assert key.content == b"K" * 16


def test_a_playlist_is_found_by_its_file_name_when_the_type_is_wrong(rig: Rig) -> None:
    # Bluesky's CDN sends a wrong content-type for its playlists.
    rig.cdn.files["/p/index.m3u8"] = b"#EXTM3U\n#EXTINF:1,\ns.ts\n"
    rig.cdn.content_types["/p/index.m3u8"] = "application/octet-stream"
    response = asyncio.run(rig.get(rig.url("/p/index.m3u8")))
    assert "127.0.0.1" in response.text


@pytest.mark.parametrize(
    ("content_type", "signature"),
    [
        ("Audio/X-MPEGURL; charset=utf-8", b""),
        ("application/octet-stream", b"#EXTM3U\n"),
    ],
)
@pytest.mark.parametrize("service", ["tiktok", "youtube"])
def test_extensionless_playlist_is_rewritten(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    content_type: str,
    signature: bytes,
    service: str,
) -> None:
    async def split_body(stream: _Bytes) -> AsyncIterator[bytes]:
        yield stream.data[:3]
        yield stream.data[3:]

    monkeypatch.setattr(_Bytes, "__aiter__", split_body)
    rig.cdn.files["/p/manifest"] = signature + b"#EXTINF:1,\ns.ts\n"
    rig.cdn.files["/p/s.ts"] = b"segment"
    rig.cdn.content_types["/p/manifest"] = content_type

    manifest = asyncio.run(rig.get(rig.url("/p/manifest", service=service)))
    assert manifest.status_code == 200
    assert manifest.headers["content-type"] == "application/vnd.apple.mpegurl"
    child = manifest.text.splitlines()[-1]
    assert child.startswith("http://127.0.0.1:0/itunnel?")
    segment = asyncio.run(rig.get(child.removeprefix("http://127.0.0.1:0")))
    assert segment.content == b"segment"


def test_a_playlist_that_points_at_a_local_file_gives_502(rig: Rig) -> None:
    rig.cdn.files["/p/index.m3u8"] = b"#EXTM3U\n#EXTINF:1,\nfile:///etc/passwd\n"
    rig.cdn.content_types["/p/index.m3u8"] = "application/vnd.apple.mpegurl"
    response = asyncio.run(rig.get(rig.url("/p/index.m3u8")))
    assert response.status_code == 502


def test_a_playlist_that_is_too_big_gives_502(rig: Rig) -> None:
    rig.cdn.files["/p/index.m3u8"] = b"#" * (5 * 1024 * 1024)
    rig.cdn.content_types["/p/index.m3u8"] = "application/vnd.apple.mpegurl"
    response = asyncio.run(rig.get(rig.url("/p/index.m3u8")))
    assert response.status_code == 502


def test_children_close_with_their_owner(rig: Rig) -> None:
    rig.cdn.files["/p/index.m3u8"] = PLAYLIST
    rig.cdn.content_types["/p/index.m3u8"] = "application/vnd.apple.mpegurl"
    inputs = rig.tunnel.open(_record(is_hls=True), [f"{CDN}/p/index.m3u8"])
    assert inputs is not None
    asyncio.run(rig.get(inputs.urls[0].removeprefix("http://127.0.0.1:0")))
    assert len(rig.tunnel.registry) == 4  # the playlist, two segments and the key
    rig.tunnel.close(inputs.owner)
    assert len(rig.tunnel.registry) == 0


# --- 8 MB chunks (here: 10 bytes), ticket 04 ------------------------------------------

DATA = bytes(range(25))  # three chunks: 10, 10 and a short 5


def _chunk_ranges(cdn: FakeCdn) -> list[str]:
    return [r.headers["range"] for r in cdn.requests if r.method == "GET"]


def test_a_chunked_service_is_read_in_range_pieces(rig: Rig) -> None:
    rig.cdn.files["/a.mp4"] = DATA
    response = asyncio.run(rig.get(rig.url("/a.mp4", service="youtube")))
    assert response.status_code == 200
    assert response.content == DATA  # byte-exact, including the short last chunk
    assert response.headers["content-length"] == "25"
    assert _chunk_ranges(rig.cdn) == ["bytes=0-9", "bytes=10-19", "bytes=20-24"]


def test_an_exact_multiple_of_the_chunk_size_has_no_empty_chunk(rig: Rig) -> None:
    rig.cdn.files["/a.mp4"] = DATA[:20]
    response = asyncio.run(rig.get(rig.url("/a.mp4", service="vk")))
    assert response.content == DATA[:20]
    assert _chunk_ranges(rig.cdn) == ["bytes=0-9", "bytes=10-19"]


def test_an_unchunked_service_is_read_in_one_request(rig: Rig) -> None:
    rig.cdn.files["/a.mp4"] = DATA
    asyncio.run(rig.get(rig.url("/a.mp4", service="tiktok")))
    assert [r.method for r in rig.cdn.requests] == ["GET"]


def test_a_chunked_hls_input_is_not_chunked(rig: Rig) -> None:
    rig.cdn.files["/p/index.m3u8"] = b"#EXTM3U\n"
    rig.cdn.content_types["/p/index.m3u8"] = "application/vnd.apple.mpegurl"
    asyncio.run(rig.get(rig.url("/p/index.m3u8", service="youtube", is_hls=True)))
    assert all(r.method == "GET" for r in rig.cdn.requests)


def test_ffmpegs_range_is_honoured_inside_chunks(rig: Rig) -> None:
    rig.cdn.files["/a.mp4"] = DATA
    response = asyncio.run(
        rig.get(rig.url("/a.mp4", service="youtube"), headers={"range": "bytes=8-22"})
    )
    assert response.status_code == 206
    assert response.content == DATA[8:23]
    assert response.headers["content-range"] == "bytes 8-22/25"
    assert response.headers["content-length"] == "15"
    assert _chunk_ranges(rig.cdn) == ["bytes=8-17", "bytes=18-22"]


def test_a_server_that_ignores_range_still_gives_exact_bytes(rig: Rig) -> None:
    rig.cdn.files["/a.mp4"] = DATA
    rig.cdn.ignore_range = True
    response = asyncio.run(rig.get(rig.url("/a.mp4", service="youtube")))
    assert response.content == DATA


def test_ignored_range_in_the_middle_skips_what_was_sent(rig: Rig) -> None:
    rig.cdn.files["/a.mp4"] = DATA
    rig.cdn.ignore_range = True
    response = asyncio.run(
        rig.get(rig.url("/a.mp4", service="youtube"), headers={"range": "bytes=12-"})
    )
    assert response.content == DATA[12:]


def test_a_failing_chunk_is_retried_from_where_it_stopped(rig: Rig) -> None:
    rig.cdn.files["/a.mp4"] = DATA
    sent = {"n": 0}
    original = rig.cdn.__call__

    def flaky(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            sent["n"] += 1
            if sent["n"] == 2:  # the second chunk fails once
                return httpx.Response(503)
        return original(request)

    rig.tunnel.client = httpx.AsyncClient(transport=httpx.MockTransport(flaky))
    response = asyncio.run(rig.get(rig.url("/a.mp4", service="youtube")))
    assert response.content == DATA


def test_a_chunk_that_keeps_failing_ends_the_stream_with_an_error(rig: Rig) -> None:
    rig.cdn.files["/a.mp4"] = DATA

    def always_503_after_head(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD":
            return httpx.Response(200, headers={"content-length": "25"})
        return httpx.Response(503)

    rig.tunnel.client = httpx.AsyncClient(
        transport=httpx.MockTransport(always_503_after_head)
    )

    async def read() -> bytes:
        parts: list[bytes] = []
        async for part in rig.tunnel._read_chunks(f"{CDN}/a.mp4", {}, 0, 24, size=25):
            parts.append(part)
        return b"".join(parts)

    with pytest.raises(ChunkedReadFailed):
        asyncio.run(read())


def test_unknown_size_falls_back_to_the_plain_stream(rig: Rig) -> None:
    rig.cdn.files["/a.mp4"] = DATA

    def no_head(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD":
            return httpx.Response(405)
        return reply(200, DATA)

    rig.tunnel.client = httpx.AsyncClient(transport=httpx.MockTransport(no_head))
    response = asyncio.run(rig.get(rig.url("/a.mp4", service="youtube")))
    assert response.status_code == 200
    assert response.content == DATA


class _WatchedStream(httpx.AsyncByteStream):
    def __init__(self, closed: asyncio.Event) -> None:
        self.closed = closed

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"01234"
        await asyncio.Event().wait()  # the CDN is slow: the rest never comes
        yield b"56789"

    async def aclose(self) -> None:
        self.closed.set()


def test_a_client_that_leaves_cancels_the_chunk_in_flight() -> None:
    async def scenario() -> bool:
        closed = asyncio.Event()

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(206, stream=_WatchedStream(closed))

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            tunnel = InternalTunnel(client, chunk_size=10, retries=0, retry_delay=0)
            chunks = aiter(tunnel._read_chunks(f"{CDN}/a.mp4", {}, 0, 99, size=100))
            assert await anext(chunks) == b"01234"
            await chunks.aclose()  # type: ignore[attr-defined]  # what the server does when the client disconnects
            return closed.is_set()

    assert asyncio.run(scenario()) is True


# --- fixes from the review (ADR 0040) -------------------------------------------------


def test_a_playlist_read_after_its_tunnel_ended_registers_nothing(rig: Rig) -> None:
    rig.cdn.files["/p/index.m3u8"] = PLAYLIST
    rig.cdn.content_types["/p/index.m3u8"] = "application/vnd.apple.mpegurl"
    inputs = rig.tunnel.open(_record(is_hls=True), [f"{CDN}/p/index.m3u8"])
    assert inputs is not None
    original = rig.cdn.__call__

    def closing(request: httpx.Request) -> httpx.Response:
        rig.tunnel.close(inputs.owner)  # the outer tunnel ends while we fetch
        return original(request)

    rig.tunnel.client = httpx.AsyncClient(transport=httpx.MockTransport(closing))
    response = asyncio.run(rig.get(inputs.urls[0].removeprefix("http://127.0.0.1:0")))
    assert response.status_code == 410
    assert len(rig.tunnel.registry) == 0


def test_a_206_that_starts_elsewhere_is_not_copied_into_the_output(rig: Rig) -> None:
    def wrong_offset(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD":
            return httpx.Response(200, headers={"content-length": "25"})
        return reply(206, b"x" * 10, **{"content-range": "bytes 5-14/25"})

    rig.tunnel.client = httpx.AsyncClient(transport=httpx.MockTransport(wrong_offset))

    async def read() -> bytes:
        parts = [
            p async for p in rig.tunnel._read_chunks(f"{CDN}/a", {}, 0, 24, size=25)
        ]
        return b"".join(parts)

    with pytest.raises(ChunkedReadFailed):
        asyncio.run(read())


def test_leaving_while_a_block_is_sent_closes_the_upstream() -> None:
    """The reader sits at a `yield` when the client goes: it must still close."""

    async def scenario() -> bool:
        closed = asyncio.Event()

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(206, stream=_WatchedStream(closed))

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            tunnel = InternalTunnel(client, chunk_size=10, retries=0, retry_delay=0)
            response = _ChunkedStream(
                tunnel._read_chunks(f"{CDN}/a.mp4", {}, 0, 99, size=100), 200, {}
            )
            sent = asyncio.Event()

            async def receive() -> dict[str, Any]:
                await sent.wait()  # the client leaves right after the first block
                return {"type": "http.disconnect"}

            async def send(message: MutableMapping[str, Any]) -> None:
                if message["type"] == "http.response.body" and message.get("body"):
                    sent.set()
                    await asyncio.sleep(0.05)  # the client is slow to take the block

            await response(
                {"type": "http", "asgi": {"spec_version": "2.3"}}, receive, send
            )
            return closed.is_set()

    assert asyncio.run(scenario()) is True


def test_the_internal_server_does_not_trust_forwarded_addresses() -> None:
    from social_downloader.infra.internal_tunnel import serve_internal

    async def scenario() -> int:
        async with httpx.AsyncClient() as client, serve_internal(client) as tunnel:
            async with httpx.AsyncClient() as caller:
                # `X-Forwarded-For` from the loopback peer must not make us "remote"
                response = await caller.get(
                    f"http://127.0.0.1:{tunnel.port}/itunnel?id=" + "A" * 22,
                    headers={"x-forwarded-for": "203.0.113.5"},
                )
                return response.status_code

    assert asyncio.run(scenario()) == 404  # looked up, not refused with 403
