import re
from typing import Final

import httpx

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractOptions, ExtractResult
from social_downloader.extractors.redirect import resolve_redirecting_url
from social_downloader.infra.http import GENERIC_USER_AGENT

PIN_URL = "https://www.pinterest.com/pin/{id}/"
SHORT_URL = "https://api.pinterest.com/url_shortener/{short_link}/redirect/"

_VIDEO: Final = re.compile(r'"url":"(https://v1\.pinimg\.com/videos/.*?)"')
_IMAGE: Final = re.compile(r'src="(https://i\.pinimg\.com/.*\.(?:jpg|gif))"')
_NOT_FOUND: Final = re.compile(r'"__typename"\s*:\s*"PinNotFound"')


class PinterestExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        pin_id = params.get("id")
        if pin_id is None and (short_link := params.get("shortLink")):
            resolved = await resolve_redirecting_url(
                self.client, SHORT_URL.format(short_link=short_link)
            )
            pin_id = resolved.get("id") if resolved else None
        if pin_id is None:
            return ExtractError(ErrorCode.FETCH_FAIL)
        # "some-title--123" -> "123"
        if "--" in pin_id:
            pin_id = pin_id.split("--")[1]
        if not pin_id:
            return ExtractError(ErrorCode.FETCH_FAIL)

        try:
            response = await self.client.get(
                PIN_URL.format(id=pin_id),
                headers={"user-agent": GENERIC_USER_AGENT},
                follow_redirects=True,
            )
        except httpx.HTTPError:
            return ExtractError(ErrorCode.FETCH_FAIL)
        html = response.text
        if _NOT_FOUND.search(html):
            return ExtractError(ErrorCode.FETCH_EMPTY)
        if not html:
            return ExtractError(ErrorCode.FETCH_FAIL)

        video = next((m for m in _VIDEO.findall(html) if m.endswith(".mp4")), None)
        if video is not None:
            return ExtractResult(
                url=video,
                filename=f"pinterest_{pin_id}.mp4",
                audio_filename=f"pinterest_{pin_id}_audio",
            )

        image = next(
            (m for m in _IMAGE.findall(html) if m.endswith((".jpg", ".gif"))), None
        )
        if image is not None:
            extension = "gif" if image.endswith(".gif") else "jpg"
            return ExtractResult(
                url=image,
                filename=f"pinterest_{pin_id}.{extension}",
                audio_filename=f"pinterest_{pin_id}_audio",
                is_photo=True,
            )
        return ExtractError(ErrorCode.FETCH_EMPTY)
