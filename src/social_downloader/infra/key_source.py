import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit
from urllib.request import url2pathname

import httpx
import structlog

from social_downloader.domain.apikey import ApiKey, parse_key_file

logger = structlog.stdlib.get_logger(__name__)

KEY_RELOAD_INTERVAL_SECONDS: Final = 900
KEY_LOAD_ERRORS: Final[tuple[type[Exception], ...]] = (
    OSError,
    httpx.HTTPError,
    ValueError,
)

type KeyLoader = Callable[[], Awaitable[Mapping[str, ApiKey]]]
type KeySink = Callable[[Mapping[str, ApiKey]], None]


async def read_key_source(url: str, client: httpx.AsyncClient) -> str:
    parts = urlsplit(url)
    if parts.scheme == "file":
        path = Path(url2pathname(parts.path))
        return await asyncio.to_thread(path.read_text, encoding="utf-8")
    else:
        response = await client.get(url, follow_redirects=True)
        response.raise_for_status()
        return response.text


async def load_keys(
    url: str, client: httpx.AsyncClient, *, all_services: frozenset[str]
) -> dict[str, ApiKey]:
    text = await read_key_source(url, client)
    data = json.loads(text)
    return parse_key_file(data, all_services=all_services)


async def reload_keys_forever(
    load: KeyLoader, on_loaded: KeySink, *, interval: float
) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            keys = await load()
        except KEY_LOAD_ERRORS as error:
            logger.warning("api_keys.reload_failed", exc_info=error)
            continue
        on_loaded(keys)
