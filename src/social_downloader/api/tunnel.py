import re
from collections.abc import Callable, Mapping, Sequence
from typing import Final
from urllib.parse import quote

import anyio
import httpx
from fastapi import Response
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from social_downloader.domain.estimate import (
    AUDIO_OVERHEAD,
    GIF_MULTIPLIER,
    REMUX_MULTIPLIER,
    audio_multiplier,
    estimate_length,
)
from social_downloader.domain.internal import is_chunked
from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.infra.ffmpeg import (
    CHUNK_BYTES,
    FFMPEG_BINARY,
    FfmpegProcess,
    FfmpegSlots,
    iter_output,
    start_ffmpeg,
    stop_ffmpeg,
)
from social_downloader.infra.ffmpeg_args import audio_args, gif_args, remux_args
from social_downloader.infra.http import probe_length, upstream_headers
from social_downloader.infra.internal_tunnel import InternalTunnel

_COPIED_HEADERS: Final = ("accept-ranges", "content-type", "content-length")
BUSY_RETRY_AFTER: Final = "5"  # seconds, sent with 503


class _ProxyResponse(StreamingResponse):
    def __init__(
        self, upstream: httpx.Response, status_code: int, headers: Mapping[str, str]
    ) -> None:
        super().__init__(upstream.aiter_raw(), status_code=status_code, headers=headers)
        self.upstream = upstream

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await self.upstream.aclose()


class _FfmpegResponse(StreamingResponse):
    def __init__(
        self,
        ffmpeg: FfmpegProcess,
        first: bytes,
        headers: Mapping[str, str],
        slots: FfmpegSlots,
        cleanup: Callable[[], None],
    ) -> None:
        super().__init__(
            iter_output(ffmpeg.stdout, first), headers=headers, status_code=200
        )
        self.ffmpeg = ffmpeg
        self.slots = slots
        self.cleanup = cleanup

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                await stop_ffmpeg(self.ffmpeg.process)
            finally:
                self.slots.release()
                self.cleanup()


def content_disposition(filename: str) -> str:
    fallback = re.sub(r"[^\x20-\x7e\xa0-\xff]", "?", filename)
    escaped = fallback.replace("\\", "\\\\").replace('"', '\\"')
    header = f'attachment; filename="{escaped}"'
    if fallback != filename or re.search(r"%[0-9A-Fa-f]{2}", filename):
        header += f"; filename*=UTF-8''{quote(filename, safe='!~')}"

    return header


async def render(
    args: Sequence[str],
    filename: str,
    *,
    slots: FfmpegSlots,
    estimated_length: int | None = None,
    binary: str = FFMPEG_BINARY,
    priority: int | None = None,
    cleanup: Callable[[], None] = lambda: None,
) -> Response:
    """Run ffmpeg. ``cleanup`` runs once, when the response ends or never starts.

    Every step that can wait or be cancelled (the slot, the spawn, the first bytes)
    sits inside the same ``try``, so a cancelled request still gives the slot back,
    stops ffmpeg and closes the internal streams.
    """
    acquired = False
    ffmpeg: FfmpegProcess | None = None
    handed_over = False
    try:
        acquired = await slots.acquire()
        if not acquired:
            return Response(status_code=503, headers={"retry-after": BUSY_RETRY_AFTER})
        try:
            ffmpeg = await start_ffmpeg(args, binary=binary, priority=priority)
        except OSError:
            return Response(status_code=500)

        first = await ffmpeg.stdout.read(CHUNK_BYTES)
        if not first:
            return Response(status_code=500)

        headers: dict[str, str] = {
            "content-disposition": content_disposition(filename),
            "estimated-content-length": str(estimated_length)
            if estimated_length is not None
            else "-1",
        }
        response = _FfmpegResponse(ffmpeg, first, headers, slots, cleanup)
        handed_over = True
        return response
    finally:
        if not handed_over:
            try:
                if ffmpeg is not None:
                    await stop_ffmpeg(ffmpeg.process)
            finally:
                if acquired:
                    slots.release()
                cleanup()


async def proxy(
    client: httpx.AsyncClient,
    record: TunnelRecord,
    range_header: str | None,
    *,
    internal: InternalTunnel | None = None,
) -> Response:
    if record.plan.processing != "proxy" or len(record.plan.urls) != 1:
        return Response(status_code=500)

    # YouTube and VK throttle one long download: read them in `Range` chunks, like
    # cobalt does for every stream of those services (ADR 0040).
    if (
        internal is not None
        and internal.accepts(record)
        and is_chunked(record.service, is_hls=record.plan.is_hls)
    ):
        chunked = await internal.proxy_chunks(record, range_header)
        if chunked is not None:
            chunked.headers["content-disposition"] = content_disposition(
                record.plan.filename
            )
            chunked.headers["cross-origin-resource-policy"] = "cross-origin"
            return chunked

    headers = upstream_headers(record.headers, record.service, range_header)
    upstream_request = client.build_request("GET", record.plan.urls[0], headers=headers)
    try:
        upstream = await client.send(
            upstream_request, stream=True, follow_redirects=True
        )
    except httpx.HTTPError:
        return Response(status_code=500)

    response_headers: dict[str, str] = {}
    for header in _COPIED_HEADERS:
        if header in upstream.headers:
            response_headers[header] = upstream.headers[header]
    response_headers["content-disposition"] = content_disposition(record.plan.filename)
    response_headers["cross-origin-resource-policy"] = "cross-origin"

    return _ProxyResponse(
        upstream=upstream,
        status_code=upstream.status_code,
        headers=response_headers,
    )


async def remux(
    client: httpx.AsyncClient,
    record: TunnelRecord,
    *,
    slots: FfmpegSlots,
    internal: InternalTunnel,
    binary: str = FFMPEG_BINARY,
    priority: int | None = None,
) -> Response:
    expected = {"merge": 2, "remux": 1, "mute": 1}.get(record.plan.processing)
    if expected is None or len(record.plan.urls) != expected:
        return Response(status_code=500)

    if not internal.accepts(record):
        return Response(status_code=500)
    container = record.plan.filename.rsplit(".", 1)[-1]
    estimated_length = await estimate_tunnel_length(
        client, record, multiplier=REMUX_MULTIPLIER
    )
    inputs = internal.open(record, record.plan.urls, record.plan.subtitles_url)
    if inputs is None:
        return Response(status_code=500)
    args = remux_args(
        inputs.urls,
        container=container,
        subtitles_url=inputs.subtitles_url,
        mute=record.plan.processing == "mute",
        is_hls=record.plan.is_hls,
        service=record.service,
    )
    if args is None:
        internal.close(inputs.owner)
        return Response(status_code=500)
    return await render(
        args,
        record.plan.filename,
        binary=binary,
        priority=priority,
        estimated_length=estimated_length,
        slots=slots,
        cleanup=lambda: internal.close(inputs.owner),
    )


async def convert_audio(
    client: httpx.AsyncClient,
    record: TunnelRecord,
    *,
    slots: FfmpegSlots,
    internal: InternalTunnel,
    binary: str = FFMPEG_BINARY,
    priority: int | None = None,
) -> Response:
    audio = record.plan.audio

    if record.plan.processing != "audio" or len(record.plan.urls) != 1 or audio is None:
        return Response(status_code=500)

    if not internal.accepts(record):
        return Response(status_code=500)
    estimated_length = await estimate_tunnel_length(
        client, record, multiplier=audio_multiplier(audio) * AUDIO_OVERHEAD
    )
    inputs = internal.open(record, record.plan.urls)
    if inputs is None:
        return Response(status_code=500)
    args = audio_args(
        inputs.urls[0],
        fmt=audio.format,
        bitrate=audio.bitrate,
        copy=audio.copy,
    )

    return await render(
        args,
        record.plan.filename,
        binary=binary,
        priority=priority,
        estimated_length=estimated_length,
        slots=slots,
        cleanup=lambda: internal.close(inputs.owner),
    )


async def convert_gif(
    client: httpx.AsyncClient,
    record: TunnelRecord,
    *,
    slots: FfmpegSlots,
    internal: InternalTunnel,
    binary: str = FFMPEG_BINARY,
    priority: int | None = None,
) -> Response:
    if record.plan.processing != "gif" or len(record.plan.urls) != 1:
        return Response(status_code=500)

    if not internal.accepts(record):
        return Response(status_code=500)
    estimated_length = await estimate_tunnel_length(
        client, record, multiplier=GIF_MULTIPLIER
    )
    inputs = internal.open(record, record.plan.urls)
    if inputs is None:
        return Response(status_code=500)
    args = gif_args(inputs.urls[0])

    return await render(
        args,
        record.plan.filename,
        binary=binary,
        priority=priority,
        estimated_length=estimated_length,
        slots=slots,
        cleanup=lambda: internal.close(inputs.owner),
    )


async def estimate_tunnel_length(
    client: httpx.AsyncClient, record: TunnelRecord, multiplier: float
) -> int | None:
    if record.plan.is_hls:
        return None
    headers = upstream_headers(record.headers, record.service, None)
    sizes = await anyio.gather(
        *(probe_length(client, url, headers) for url in record.plan.urls)
    )
    return estimate_length(sizes, multiplier)
