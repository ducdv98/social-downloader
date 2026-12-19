"""Helpers shared by the extractor tests (pytest puts this folder on sys.path)."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx

from social_downloader.domain.errors import ExtractError
from social_downloader.domain.extractor import ExtractOptions, ExtractResult
from social_downloader.infra.http import create_http_client
from social_downloader.infra.internal_tunnel import InternalTunnel, serve_internal


def options(**overrides: Any) -> ExtractOptions:
    values: dict[str, Any] = {
        "quality": "1080",
        "is_audio_only": False,
        "full_audio": False,
        "allow_h265": False,
        "subtitle_lang": None,
    }
    values.update(overrides)
    return ExtractOptions(**values)


def run_extractor(
    factory: Callable[[httpx.AsyncClient], Any],
    params: dict[str, str],
    opts: ExtractOptions | None = None,
) -> ExtractResult | ExtractError:
    """Build the extractor on a real client (respx answers) and run it once."""

    async def scenario() -> ExtractResult | ExtractError:
        async with create_http_client() as client:
            result: ExtractResult | ExtractError = await factory(client).extract(
                params, opts or options()
            )
            return result

    return asyncio.run(scenario())


LAST_INTERNAL: list[InternalTunnel] = []


@asynccontextmanager
async def internal_tunnel(client: httpx.AsyncClient) -> AsyncIterator[InternalTunnel]:
    """A real internal server on 127.0.0.1; the last one is kept for the tests."""
    async with serve_internal(client, retry_delay=0.01) as tunnel:
        LAST_INTERNAL.append(tunnel)
        yield tunnel
