from typing import Any, Final
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, ValidationError

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import (
    ExtractOptions,
    ExtractResult,
    FileMetadata,
)
from social_downloader.domain.filename import FilenameAttributes

API_KEY: Final = "jrsCWX1XDuVxAFO4GkK147syAoN8BJZ5voz8tS80bPcj26Vc5Z"
API_BASE: Final = "https://api-http2.tumblr.com"
PERMALINK_URL = API_BASE + "/v2/blog/{domain}/posts/{id}/permalink"
_BLOG_FIELDS: Final = (
    "uuid,name,avatar,?description,?can_message,?can_be_followed,?is_adult,"
    "?reply_conditions,?theme,?title,?url,?is_blocked_from_primary,?placement_id,"
    "?primary,?updated,?followed,?ask,?can_subscribe,?paywall_access,"
    "?subscription_plan,?is_blogless_advertiser,?tumblrmart_accessories"
)
_HEADERS: Final = {
    "user-agent": "Tumblr/iPhone/33.3/333010/17.3.1/tumblr",
    "x-version": "iPhone/33.3/333010/17.3.1/tumblr",
}


class _Media(BaseModel):
    url: str


class _Content(BaseModel):
    type: str | None = None
    provider: str | None = None
    media: _Media | None = None
    title: str | None = None
    artist: str | None = None


class _Trail(BaseModel):
    content: list[_Content] = []


class _Element(BaseModel):
    content: list[_Content] = []
    trail: list[_Trail] = []


def _first_element(data: Any) -> _Element | None:
    try:
        elements = data["response"]["timeline"]["elements"]
        return _Element.model_validate(elements[0])
    except (KeyError, IndexError, TypeError, ValidationError):
        return None


class TumblrExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        subdomain = params.get("subdomain", "")
        if "." in subdomain:
            return ExtractError(ErrorCode.LINK_UNSUPPORTED)
        if subdomain in ("www", "at"):
            subdomain = ""
        blog = subdomain or params.get("user")
        if not blog:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        post_id = params["id"]

        query = urlencode({"api_key": API_KEY, "fields[blogs]": _BLOG_FIELDS})
        try:
            url = PERMALINK_URL.format(domain=f"{blog}.tumblr.com", id=post_id)
            response = await self.client.get(f"{url}?{query}", headers=_HEADERS)
            data = response.json()
        except (httpx.HTTPError, ValueError):
            return ExtractError(ErrorCode.FETCH_EMPTY)

        element = _first_element(data)
        if element is None:
            return ExtractError(ErrorCode.FETCH_EMPTY)

        contents = [*element.content, *(c for t in element.trail for c in t.content)]

        audio = next((c for c in contents if c.type == "audio"), None)
        if audio and audio.provider == "tumblr" and audio.media:
            return ExtractResult(
                url=audio.media.url,
                filename=f"tumblr_{post_id}.mp3",
                audio_filename=f"tumblr_{post_id}_audio",
                is_audio_only=True,
                best_audio="mp3",
                metadata=FileMetadata(title=audio.title),
                filename_attributes=FilenameAttributes(
                    service="tumblr",
                    id=post_id,
                    title=audio.title or "",
                    author=audio.artist,
                ),
            )

        video = next((c for c in contents if c.type == "video"), None)
        if video and video.provider == "tumblr" and video.media:
            return ExtractResult(
                url=video.media.url,
                filename=f"tumblr_{post_id}.mp4",
                audio_filename=f"tumblr_{post_id}_audio",
            )
        return ExtractError(ErrorCode.LINK_UNSUPPORTED)
