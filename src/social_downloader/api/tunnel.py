import re
from collections.abc import Mapping
from typing import Final
from urllib.parse import quote

import anyio
import httpx
from fastapi import Response
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from social_downloader.domain.tunnel import TunnelRecord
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


def content_disposition(filename: str) -> str:
    fallback = re.sub(r"[^\x20-\x7e\xa0-\xff]", "?", filename)
    escaped = fallback.replace("\\", "\\\\").replace('"', '\\"')
    header = f'attachment; filename="{escaped}"'
    if fallback != filename or re.search(r"%[0-9A-Fa-f]{2}", filename):
        header += f"; filename*=UTF-8''{quote(filename, safe='!~')}"

    return header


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
