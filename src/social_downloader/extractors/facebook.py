import json
import re
from collections.abc import Mapping
from typing import Final

import httpx

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractOptions, ExtractResult
from social_downloader.domain.url import extract, normalize_url
from social_downloader.infra.http import GENERIC_USER_AGENT

REEL_URL = "https://www.facebook.com/reel/{id}"
SHARE_URL = "https://www.facebook.com/share/{share_type}/{id}"
SHORT_URL = "https://fb.watch/{short_link}"

_HEADERS: Final[Mapping[str, str]] = {
    "user-agent": GENERIC_USER_AGENT,
    "accept": (
        "text/html,application/xhtml+xml,application/xml;"
        "q=0.9,image/avif,image/webp,*/*;q=0.8"
    ),
    "accept-language": "en-US,en;q=0.5",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "none",
}

# (ADR 0030): "|null" makes the first field decide, so a
# video without HD never picks the next reel's HD URL.
_HD_URL: Final = re.compile(r'"browser_native_hd_url":(".*?"|null)')
_SD_URL: Final = re.compile(r'"browser_native_sd_url":(".*?"|null)')


def _page_url(params: dict[str, str]) -> str | None:
    if "id" not in params:
        return None
    if "shareType" in params:
        return SHARE_URL.format(share_type=params["shareType"], id=params["id"])
    return REEL_URL.format(id=params["id"])


def _first_url(html: str, pattern: re.Pattern[str]) -> str | None:
    match = pattern.search(html)
    if not match:
        return None
    try:
        value = json.loads(match.group(1))
    except ValueError:
        return None
    return value if isinstance(value, str) and value else None


def _params_from_location(location: str) -> dict[str, str] | None:
    found = extract(normalize_url(location))
    if isinstance(found, ExtractError):
        return None
    if found.service != "facebook" or "id" not in found.params:
        return None
    return found.params


class FacebookExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def _resolve_short_link(self, short_link: str) -> dict[str, str] | None:
        try:
            response = await self.client.get(
                SHORT_URL.format(short_link=short_link),
                headers=_HEADERS,
                follow_redirects=False,
            )
        except httpx.HTTPError:
            return None
        location = response.headers.get("location")
        if not location:
            return None
        return _params_from_location(location)

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        short_link = params.get("shortLink")
        if short_link:
            resolved = await self._resolve_short_link(short_link)
            if resolved is None:
                return ExtractError(ErrorCode.FETCH_SHORT_LINK)
            page_params = resolved
        else:
            page_params = params
        page_url = _page_url(page_params)
        if page_url is None:
            return ExtractError(ErrorCode.FETCH_SHORT_LINK)
        failed = ErrorCode.FETCH_SHORT_LINK if short_link else ErrorCode.FETCH_FAIL
        try:
            response = await self.client.get(
                page_url, headers=_HEADERS, follow_redirects=True
            )
        except httpx.HTTPError:
            return ExtractError(failed)
        html = response.text
        if not html:
            return ExtractError(failed)
        url = _first_url(html, _HD_URL) or _first_url(html, _SD_URL)
        if url is None:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        base = f"facebook_{short_link or params['id']}"
        return ExtractResult(
            url=url, filename=f"{base}.mp4", audio_filename=f"{base}_audio"
        )
