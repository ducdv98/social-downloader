"""The internal tunnel: a localhost-only server that feeds ffmpeg (ADR 0040).

ffmpeg never fetches a CDN itself. Its inputs are `http://127.0.0.1:<port>/itunnel?id=...`
URLs. This server looks the id up, fetches the real file with httpx and the service's
headers (so cookies never appear in ffmpeg's argument list), retries a refused or
failing CDN, reads big files in 8 MB `Range` chunks and rewrites HLS playlists so
that every segment comes back through here too.
"""

import asyncio
import contextlib
import re
import socket
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Final

import anyio
import httpx
import structlog
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from social_downloader.domain.internal import (
    CHUNK_SIZE,
    INTERNAL_ID_RE,
    InternalRegistry,
    InternalStream,
    OwnerClosed,
    PlaylistRejected,
    is_chunked,
    is_hls_response,
    is_local_host,
    parse_range,
    rewrite_playlist,
)
from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.infra.http import upstream_headers

logger = structlog.get_logger()

RETRIES: Final = 2  # extra tries after a 403, a 5xx or a network error
RETRY_DELAY_SECONDS: Final = 0.25
MAX_PLAYLIST_BYTES: Final = 4 * 1024 * 1024
_COPIED_HEADERS: Final = (
    "content-type",
    "content-length",
    "content-range",
    "accept-ranges",
)
_PLAYLIST_TYPE: Final = "application/vnd.apple.mpegurl"
_CONTENT_RANGE: Final = re.compile(r"bytes (\d+)-")


@dataclass(frozen=True)
class InternalInputs:
    """What an outer tunnel hands to ffmpeg: internal URLs and the owner to close."""

    owner: str
    urls: tuple[str, ...]
    subtitles_url: str | None


def _starts_at(response: httpx.Response, position: int) -> bool:
    """A 206 must start where we asked; a 200 is the whole file (we skip into it)."""
    if response.status_code != 206:
        return True
    found = _CONTENT_RANGE.match(response.headers.get("content-range", ""))
    return found is None or int(found.group(1)) == position


class ChunkedReadFailed(Exception):
    """A chunk kept failing, so the stream ends with an error."""


def _retryable(response: httpx.Response) -> bool:
    return response.status_code == 403 or response.status_code >= 500


class _UpstreamStream(StreamingResponse):
    """A streaming response that closes its upstream answer when it ends."""

    def __init__(
        self, upstream: httpx.Response, headers: dict[str, str], status_code: int
    ) -> None:
        super().__init__(upstream.aiter_raw(), status_code=status_code, headers=headers)
        self.upstream = upstream

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await self.upstream.aclose()


class _ChunkedStream(StreamingResponse):
    """A streaming response that always closes its chunk reader.

    When the client leaves while a block is being sent, the reader is suspended at a
    `yield`; closing it here (not at garbage collection) frees the upstream request.
    """

    def __init__(
        self,
        chunks: AsyncIterator[bytes],
        status_code: int,
        headers: dict[str, str],
    ) -> None:
        super().__init__(chunks, status_code=status_code, headers=headers)
        self.chunks = chunks

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                aclose = getattr(self.chunks, "aclose", None)
                if aclose is not None:
                    await aclose()


class InternalTunnel:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        chunk_size: int = CHUNK_SIZE,
        retries: int = RETRIES,
        retry_delay: float = RETRY_DELAY_SECONDS,
    ) -> None:
        self.client = client
        self.registry = InternalRegistry()
        self.port = 0
        self.chunk_size = chunk_size
        self.retries = retries
        self.retry_delay = retry_delay
        self._owner_count = 0

    # --- the outer tunnel's side -----------------------------------------------------

    def _url_for(self, stream_id: str) -> str:
        return f"http://127.0.0.1:{self.port}/itunnel?id={stream_id}"

    @staticmethod
    def accepts(record: TunnelRecord) -> bool:
        """False when a header holds CR or LF: it could add headers of its own."""
        return not any(
            c in key or c in value
            for key, value in record.headers.items()
            for c in "\r\n"
        )

    def open(
        self,
        record: TunnelRecord,
        urls: Sequence[str],
        subtitles_url: str | None = None,
    ) -> InternalInputs | None:
        """Register one outer tunnel's inputs. None means a header is unsafe."""
        if not self.accepts(record):
            return None
        self._owner_count += 1
        owner = f"{self._owner_count}"
        self.registry.begin(owner)
        chunked = is_chunked(record.service, is_hls=record.plan.is_hls)

        def add(url: str, *, chunk: bool) -> str:
            stream = InternalStream(
                url=url,
                service=record.service,
                headers=record.headers,
                chunked=chunk,
            )
            stream_id = self.registry.add(stream, owner)
            assert stream_id is not None  # `begin` ran just above
            return self._url_for(stream_id)

        return InternalInputs(
            owner=owner,
            urls=tuple(add(url, chunk=chunked) for url in urls),
            subtitles_url=add(subtitles_url, chunk=False)
            if subtitles_url is not None
            else None,
        )

    def close(self, owner: str) -> None:
        self.registry.close(owner)

    # --- the route ffmpeg calls ------------------------------------------------------

    def app(self) -> Starlette:
        return Starlette(routes=[Route("/itunnel", self.handle, methods=["GET"])])

    async def handle(self, request: Request) -> Response:
        if request.client is None or not is_local_host(request.client.host):
            return Response(status_code=403)
        stream_id = request.query_params.get("id", "")
        if INTERNAL_ID_RE.fullmatch(stream_id) is None:
            return Response(status_code=400)
        entry = self.registry.get(stream_id)
        if entry is None:
            return Response(status_code=404)
        stream, owner = entry
        range_header = request.headers.get("range")
        if stream.chunked:
            response = await self.chunked_response(stream, range_header)
            if response is not None:
                return response
        return await self._generic(stream, owner, range_header)

    async def _open(
        self, url: str, headers: dict[str, str], *, method: str = "GET"
    ) -> httpx.Response | None:
        """Send a request, trying again after a 403, a 5xx or a network error."""
        response: httpx.Response | None = None
        for attempt in range(self.retries + 1):
            if attempt:
                await asyncio.sleep(self.retry_delay)
            try:
                request = self.client.build_request(method, url, headers=headers)
                response = await self.client.send(
                    request, stream=True, follow_redirects=True
                )
            except httpx.HTTPError:
                response = None
                continue
            if not _retryable(response) or attempt == self.retries:
                return response
            await response.aclose()
        return response

    async def _generic(
        self, stream: InternalStream, owner: str, range_header: str | None
    ) -> Response:
        headers = upstream_headers(stream.headers, stream.service, range_header)
        upstream = await self._open(stream.url, headers)
        if upstream is None:
            return Response(status_code=502)
        status = upstream.status_code
        if status < 200 or status > 299:
            await upstream.aclose()
            return Response(status_code=status)

        if is_hls_response(upstream.headers.get("content-type"), str(upstream.url)):
            return await self._playlist(stream, owner, upstream)

        copied = {
            name: upstream.headers[name]
            for name in _COPIED_HEADERS
            if name in upstream.headers
        }
        return _UpstreamStream(upstream, copied, status)

    async def _playlist(
        self, stream: InternalStream, owner: str, upstream: httpx.Response
    ) -> Response:
        try:
            body = bytearray()
            async for part in upstream.aiter_bytes():
                body.extend(part)
                if len(body) > MAX_PLAYLIST_BYTES:
                    return Response(status_code=502)
        except httpx.HTTPError:
            return Response(status_code=502)
        finally:
            await upstream.aclose()

        def make_url(url: str) -> str:
            child = InternalStream(
                url=url, service=stream.service, headers=stream.headers
            )
            child_id = self.registry.add(child, owner)
            if child_id is None:  # the outer tunnel ended while we read the playlist
                raise OwnerClosed(owner)
            return self._url_for(child_id)

        try:
            text = rewrite_playlist(
                body.decode("utf-8", errors="replace"), str(upstream.url), make_url
            )
        except PlaylistRejected:
            return Response(status_code=502)
        except OwnerClosed:
            return Response(status_code=410)
        return Response(text, media_type=_PLAYLIST_TYPE)

    # --- chunked reads (YouTube and VK, ticket 04) -----------------------------------

    async def _size(
        self, url: str, headers: dict[str, str]
    ) -> tuple[int, str, str | None] | None:
        head = await self._open(url, headers, method="HEAD")
        if head is None:
            return None
        try:
            length = head.headers.get("content-length", "")
            if head.status_code != 200 or not length.isdigit() or int(length) <= 0:
                return None
            return int(length), str(head.url), head.headers.get("content-type")
        finally:
            await head.aclose()

    async def chunked_response(
        self, stream: InternalStream, range_header: str | None
    ) -> Response | None:
        """The file in `Range` chunks, or None when the size is unknown."""
        headers = upstream_headers(stream.headers, stream.service, None)
        found = await self._size(stream.url, headers)
        if found is None:
            return None
        size, url, content_type = found
        wanted = parse_range(range_header, size)
        start, end = wanted if wanted is not None else (0, size - 1)

        response_headers = {
            "content-length": str(end - start + 1),
            "accept-ranges": "bytes",
        }
        if content_type is not None:
            response_headers["content-type"] = content_type
        if wanted is not None:
            response_headers["content-range"] = f"bytes {start}-{end}/{size}"
        return _ChunkedStream(
            self._read_chunks(url, headers, start, end),
            206 if wanted is not None else 200,
            response_headers,
        )

    async def _read_chunks(
        self, url: str, headers: dict[str, str], start: int, end: int
    ) -> AsyncIterator[bytes]:
        """Bytes ``start``..``end`` (inclusive), one `Range` request per chunk.

        A chunk that fails is asked for again from the first byte not yet received,
        so nothing is repeated or lost. After ``retries`` failures in a row with no
        progress the stream ends with an error. A server that ignores `Range` answers
        200 with the whole file: we skip what we already sent and stop at ``end``.
        """
        position = start
        failures = 0
        while position <= end:
            before = position
            last = min(position + self.chunk_size - 1, end)
            response: httpx.Response | None = None
            try:
                request = self.client.build_request(
                    "GET", url, headers={**headers, "range": f"bytes={position}-{last}"}
                )
                response = await self.client.send(
                    request, stream=True, follow_redirects=True
                )
                if response.status_code in (200, 206) and _starts_at(
                    response, position
                ):
                    ignored = response.status_code == 200
                    skip = position if ignored else 0
                    limit = end - position + 1 if ignored else last - position + 1
                    async for part in response.aiter_raw():
                        if skip:
                            cut = min(skip, len(part))
                            part, skip = part[cut:], skip - cut
                        part = part[:limit]
                        if part:
                            limit -= len(part)
                            position += len(part)
                            yield part
                        if limit <= 0:
                            break
            except httpx.HTTPError:
                pass
            finally:
                if response is not None:
                    with anyio.CancelScope(shield=True):
                        await response.aclose()
            if position > before:
                failures = 0
                continue
            failures += 1
            if failures > self.retries:
                logger.warning("internal_tunnel.chunk_failed", at=position, end=end)
                raise ChunkedReadFailed(f"no data at byte {position}")
            await asyncio.sleep(self.retry_delay)


class _InternalServer(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        # The public server owns SIGINT and SIGTERM; this one must not take them over.
        yield


def _bind_localhost() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    return sock


@asynccontextmanager
async def serve_internal(
    client: httpx.AsyncClient,
    *,
    chunk_size: int = CHUNK_SIZE,
    retries: int = RETRIES,
    retry_delay: float = RETRY_DELAY_SECONDS,
) -> AsyncIterator[InternalTunnel]:
    """Run the internal server on 127.0.0.1 and a free port while the block lasts."""
    tunnel = InternalTunnel(
        client, chunk_size=chunk_size, retries=retries, retry_delay=retry_delay
    )
    sock = _bind_localhost()
    tunnel.port = sock.getsockname()[1]
    config = uvicorn.Config(
        tunnel.app(),
        lifespan="off",
        log_config=None,
        access_log=False,
        timeout_graceful_shutdown=2,
        proxy_headers=False,  # the route must see the socket's own peer address
    )
    server = _InternalServer(config)
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        while not server.started:
            if task.done():
                task.result()
                raise RuntimeError("the internal tunnel server stopped at startup")
            await asyncio.sleep(0.01)
        yield tunnel
    finally:
        server.should_exit = True
        with contextlib.suppress(asyncio.CancelledError):
            await task
        sock.close()
