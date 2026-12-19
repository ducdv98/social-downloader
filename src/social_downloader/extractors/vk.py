import time
import uuid
from typing import Any, Final

import httpx

from social_downloader.domain.duration import is_too_long
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import (
    ExtractOptions,
    ExtractResult,
    FileMetadata,
)
from social_downloader.domain.filename import FilenameAttributes
from social_downloader.infra.http import VK_CLIENT_AGENT

AUTH_URL: Final = "https://api.vk.ru/method/auth.getAnonymToken"
VIDEO_API_URL: Final = "https://api.vkvideo.ru/method/video.get"
RESOLUTIONS: Final = ("2160", "1440", "1080", "720", "480", "360", "240", "144")

# The public client of VK Video's iOS app, as in cobalt.
_CLIENT_ID: Final = "51552953"
_CLIENT_SECRET: Final = "qgr0yWwXCrsxA1jnRtRX"
_CLIENT_VERSION: Final = "5.274"
_TOKEN_MARGIN_SECONDS: Final = 10


class VkExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client
        self._token = ""
        self._expiry = 0.0
        self._device_id = ""

    async def _get_token(self) -> str | None:
        if self._token and self._expiry - _TOKEN_MARGIN_SECONDS > time.time():
            return self._token
        device_id = str(uuid.uuid4()).upper()
        try:
            response = await self.client.get(
                AUTH_URL,
                params={
                    "client_id": _CLIENT_ID,
                    "client_secret": _CLIENT_SECRET,
                    "device_id": device_id,
                    "v": _CLIENT_VERSION,
                },
                headers={"user-agent": VK_CLIENT_AGENT},
            )
            if response.status_code != 200:
                return None
            answer = response.json().get("response")
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        if not isinstance(answer, dict):
            return None
        token, expired_at = answer.get("token"), answer.get("expired_at")
        if not isinstance(token, str) or not token:
            return None
        if not isinstance(expired_at, int | float):
            return None
        self._token, self._expiry, self._device_id = token, float(expired_at), device_id
        return token

    async def _get_video(self, video: str) -> list[Any] | None:
        try:
            response = await self.client.post(
                VIDEO_API_URL,
                headers={
                    "content-type": "application/x-www-form-urlencoded; charset=utf-8",
                    "user-agent": VK_CLIENT_AGENT,
                },
                data={
                    "anonymous_token": self._token,
                    "device_id": self._device_id,
                    "lang": "en",
                    "v": _CLIENT_VERSION,
                    "videos": video,
                },
            )
            if response.status_code != 200:
                return None
            items = response.json().get("response", {}).get("items")
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        return items if isinstance(items, list) else None

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        if options.is_audio_only:
            return ExtractError(ErrorCode.AUDIO_NOT_SUPPORTED)

        token = await self._get_token()
        if token is None:
            return ExtractError(ErrorCode.FETCH_FAIL)

        owner_id, video_id = params["ownerId"], params["videoId"]
        access_key = params.get("accessKey")
        full_id = f"{owner_id}_{video_id}" + (f"_{access_key}" if access_key else "")

        items = await self._get_video(full_id)
        if items is None or len(items) != 1 or not isinstance(items[0], dict):
            return ExtractError(ErrorCode.FETCH_EMPTY)
        video: dict[str, Any] = items[0]

        restriction = video.get("restriction")
        if isinstance(restriction, dict):
            title = str(restriction.get("title", ""))
            if title.endswith("country") or title.endswith("region."):
                return ExtractError(ErrorCode.CONTENT_VIDEO_REGION)
            if title == "Processing video":
                return ExtractError(ErrorCode.FETCH_EMPTY)
            return ExtractError(ErrorCode.CONTENT_VIDEO_UNAVAILABLE)

        files = video.get("files")
        duration = video.get("duration")
        if not isinstance(files, dict) or not duration:
            return ExtractError(ErrorCode.FETCH_FAIL)
        if is_too_long(float(duration), options.duration_limit):
            return ExtractError(ErrorCode.CONTENT_TOO_LONG)

        wanted = int(RESOLUTIONS[0] if options.quality == "max" else options.quality)
        picked = next(
            (r for r in RESOLUTIONS if files.get(f"mp4_{r}") and int(r) <= wanted),
            None,
        )
        url = files.get(f"mp4_{picked}") if picked else None
        if not isinstance(url, str) or picked is None:
            return ExtractError(ErrorCode.FETCH_FAIL)

        title = str(video.get("title") or "").strip()
        metadata = FileMetadata(title=title)
        subtitles_url: str | None = None
        if options.subtitle_lang and isinstance(video.get("subtitles"), list):
            track = next(
                (
                    s
                    for s in video["subtitles"]
                    if isinstance(s, dict)
                    and str(s.get("title", "")).endswith(".vtt")
                    and str(s.get("lang", "")).startswith(options.subtitle_lang)
                ),
                None,
            )
            if track is not None and track.get("url"):
                subtitles_url = str(track["url"])
                metadata = FileMetadata(title=title, sublanguage=options.subtitle_lang)

        return ExtractResult(
            url=url,
            subtitles_url=subtitles_url,
            needs_proxy=True,
            filename=f"vk_{full_id}_{picked}p.mp4",
            audio_filename=f"vk_{full_id}_audio",
            metadata=metadata,
            filename_attributes=FilenameAttributes(
                service="vk",
                id=full_id,
                title=title,
                resolution=f"{picked}p",
                quality_label=f"{picked}p",
            ),
        )
