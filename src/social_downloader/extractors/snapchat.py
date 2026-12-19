import json
import re
from typing import Final
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ValidationError

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractOptions, ExtractResult, MediaItem
from social_downloader.extractors.redirect import resolve_redirecting_url
from social_downloader.infra.http import GENERIC_USER_AGENT

SPOTLIGHT_URL = "https://www.snapchat.com/spotlight/{id}"
STORY_URL = "https://www.snapchat.com/add/{username}"
SHORT_URL = "https://t.snapchat.com/{short_link}"

_SPOTLIGHT_VIDEO: Final = re.compile(
    r'<link data-react-helmet="true" rel="preload" href="([^"]+)" as="video"/>'
)
_NEXT_DATA: Final = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">({.+})</script></body></html>$'
)
_HEADERS: Final = {"user-agent": GENERIC_USER_AGENT}


class _SnapId(BaseModel):
    value: str


class _Timestamp(BaseModel):
    value: int


class _SnapUrls(BaseModel):
    mediaUrl: str  # noqa: N815
    mediaPreviewUrl: dict[str, str] | None = None  # noqa: N815


class _Snap(BaseModel):
    snapId: _SnapId | None = None  # noqa: N815
    snapMediaType: int  # noqa: N815
    snapUrls: _SnapUrls  # noqa: N815
    timestampInSec: _Timestamp | None = None  # noqa: N815


class _SnapList(BaseModel):
    snapList: list[_Snap] = []  # noqa: N815


class _PageProps(BaseModel):
    story: _SnapList | None = None
    curatedHighlights: list[_SnapList] = []  # noqa: N815


class _NextData(BaseModel):
    class _Props(BaseModel):
        pageProps: _PageProps  # noqa: N815

    props: _Props
    query: dict[str, object] = {}


def _story_id_param(data: _NextData) -> str | None:
    profile_params = data.query.get("profileParams")
    if isinstance(profile_params, list) and len(profile_params) > 1:
        value = profile_params[1]
        return value if isinstance(value, str) else None
    return None


class SnapchatExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def _page(self, url: str) -> str | None:
        try:
            response = await self.client.get(
                url, headers=_HEADERS, follow_redirects=True
            )
        except httpx.HTTPError:
            return None
        return response.text or None

    async def _spotlight(
        self, spotlight_id: str
    ) -> ExtractResult | ExtractError | None:
        html = await self._page(SPOTLIGHT_URL.format(id=spotlight_id))
        if html is None:
            return ExtractError(ErrorCode.FETCH_FAIL)
        found = _SPOTLIGHT_VIDEO.search(html)
        if found is None:
            return None
        video_url = found.group(1)
        host = urlsplit(video_url).hostname or ""
        if not host.endswith(".sc-cdn.net"):
            return None
        return ExtractResult(
            url=video_url,
            filename=f"snapchat_{spotlight_id}.mp4",
            audio_filename=f"snapchat_{spotlight_id}_audio",
        )

    async def _story(
        self, username: str, story_id: str | None
    ) -> ExtractResult | ExtractError | None:
        path = f"/{story_id}" if story_id else ""
        html = await self._page(STORY_URL.format(username=username) + path)
        if html is None:
            return ExtractError(ErrorCode.FETCH_FAIL)
        found = _NEXT_DATA.search(html)
        if found is None:
            return None
        try:
            data = _NextData.model_validate(json.loads(found.group(1)))
        except (ValueError, ValidationError):
            return None

        wanted = _story_id_param(data)
        story = data.props.pageProps.story
        if wanted and story:
            snap = next(
                (s for s in story.snapList if s.snapId and s.snapId.value == wanted),
                None,
            )
            if snap is not None:
                if snap.snapMediaType == 0:
                    return ExtractResult(
                        url=snap.snapUrls.mediaUrl,
                        filename=f"snapchat_{story_id}.jpg",
                        audio_filename=f"snapchat_{story_id}_audio",
                        is_photo=True,
                    )
                return ExtractResult(
                    url=snap.snapUrls.mediaUrl,
                    filename=f"snapchat_{story_id}.mp4",
                    audio_filename=f"snapchat_{story_id}_audio",
                )

        highlights = data.props.pageProps.curatedHighlights
        if highlights:
            items = tuple(
                self._picker_item(username, snap) for snap in highlights[0].snapList
            )
            return ExtractResult(
                url="",
                filename=f"snapchat_{username}",
                audio_filename=f"snapchat_{username}_audio",
                items=items,
            )
        return None

    @staticmethod
    def _picker_item(username: str, snap: _Snap) -> MediaItem:
        ext = "jpg" if snap.snapMediaType == 0 else "mp4"
        filename = (
            f"snapchat_{username}_{snap.timestampInSec.value}.{ext}"
            if snap.timestampInSec is not None
            else None
        )
        if snap.snapMediaType == 0:
            return MediaItem(
                type="photo",
                url=snap.snapUrls.mediaUrl,
                thumb=snap.snapUrls.mediaUrl,
                filename=filename,
            )
        preview = (snap.snapUrls.mediaPreviewUrl or {}).get("value")
        return MediaItem(
            type="video", url=snap.snapUrls.mediaUrl, thumb=preview, filename=filename
        )

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        resolved: dict[str, str] | None = params
        if "shortLink" in params:
            resolved = await resolve_redirecting_url(
                self.client, SHORT_URL.format(short_link=params["shortLink"])
            )

        result: ExtractResult | ExtractError | None = None
        if resolved is not None and "spotlightId" in resolved:
            result = await self._spotlight(resolved["spotlightId"])
        elif resolved is not None and "username" in resolved:
            result = await self._story(resolved["username"], resolved.get("storyId"))
        if result is None:
            return ExtractError(ErrorCode.FETCH_FAIL)
        return result
