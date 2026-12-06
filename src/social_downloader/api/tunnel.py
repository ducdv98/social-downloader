import re
from collections.abc import Mapping, Sequence
from typing import Final
from urllib.parse import quote

import anyio
import httpx
from fastapi import Response
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.infra.ffmpeg import (
    CHUNK_BYTES,
    FFMPEG_BINARY,
    FfmpegProcess,
    iter_output,
    start_ffmpeg,
    stop_ffmpeg,
)
from social_downloader.infra.ffmpeg_args import audio_args, gif_args, remux_args
from social_downloader.infra.http import upstream_headers

_COPIED_HEADERS: Final = ("accept-ranges", "content-type", "content-length")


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
        self, ffmpeg: FfmpegProcess, first: bytes, headers: Mapping[str, str]
    ) -> None:
        super().__init__(
            iter_output(ffmpeg.stdout, first), headers=headers, status_code=200
        )
        self.ffmpeg = ffmpeg

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await stop_ffmpeg(self.ffmpeg.process)


def content_disposition(filename: str) -> str:
    fallback = re.sub(r"[^\x20-\x7e\xa0-\xff]", "?", filename)
    escaped = fallback.replace("\\", "\\\\").replace('"', '\\"')
    header = f'attachment; filename="{escaped}"'
    if fallback != filename or re.search(r"%[0-9A-Fa-f]{2}", filename):
        header += f"; filename*=UTF-8''{quote(filename, safe='!~')}"

    return header


async def render(
    args: Sequence[str], filename: str, *, binary: str = FFMPEG_BINARY
) -> Response:
    try:
        ffmpeg = await start_ffmpeg(args, binary=binary)
    except OSError:
        return Response(status_code=500)

    handed_over = False
    try:
        first = await ffmpeg.stdout.read(CHUNK_BYTES)
        if not first:
            return Response(status_code=500)

        headers: dict[str, str] = {
            "content-disposition": content_disposition(filename),
        }
        response = _FfmpegResponse(ffmpeg, first, headers)
        handed_over = True
        return response
    finally:
        if not handed_over:
            await stop_ffmpeg(ffmpeg.process)


async def proxy(
    client: httpx.AsyncClient, record: TunnelRecord, range_header: str | None
) -> Response:
    if record.plan.processing != "proxy" or len(record.plan.urls) != 1:
        return Response(status_code=500)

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


async def remux(record: TunnelRecord, *, binary: str = FFMPEG_BINARY) -> Response:
    expected = {"merge": 2, "remux": 1, "mute": 1}.get(record.plan.processing)
    if expected is None or len(record.plan.urls) != expected:
        return Response(status_code=500)

    container = record.plan.filename.rsplit(".", 1)[-1]
    headers = upstream_headers(record.headers, record.service, None)
    args = remux_args(
        record.plan.urls,
        container=container,
        headers=headers,
        subtitles_url=record.plan.subtitles_url,
        mute=record.plan.processing == "mute",
    )
    if args is None:
        return Response(status_code=500)
    return await render(args, record.plan.filename, binary=binary)


async def convert_audio(
    record: TunnelRecord, *, binary: str = FFMPEG_BINARY
) -> Response:
    audio = record.plan.audio

    if record.plan.processing != "audio" or len(record.plan.urls) != 1 or audio is None:
        return Response(status_code=500)

    headers = upstream_headers(record.headers, record.service, None)

    args = audio_args(
        record.plan.urls[0],
        fmt=audio.format,
        bitrate=audio.bitrate,
        copy=audio.copy,
        headers=headers,
    )
    if args is None:
        return Response(status_code=500)

    return await render(args, record.plan.filename, binary=binary)


async def convert_gif(record: TunnelRecord, *, binary: str = FFMPEG_BINARY) -> Response:
    if record.plan.processing != "gif" or len(record.plan.urls) != 1:
        return Response(status_code=500)

    headers = upstream_headers(record.headers, record.service, None)

    args = gif_args(record.plan.urls[0], headers=headers)
    if args is None:
        return Response(status_code=500)

    return await render(args, record.plan.filename, binary=binary)
