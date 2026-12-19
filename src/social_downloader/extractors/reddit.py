import base64
import time
from typing import Any, Final
from urllib.parse import urlencode

import httpx

from social_downloader.domain.duration import is_too_long
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractOptions, ExtractResult
from social_downloader.extractors.redirect import resolve_redirecting_url
from social_downloader.infra.cookies import CookieStore
from social_downloader.infra.http import GENERIC_USER_AGENT

TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
COMMENTS_URL = "https://www.reddit.com/comments/{id}.json"
OAUTH_COMMENTS_URL = "https://oauth.reddit.com/comments/{id}.json"
SHORT_URL = "https://www.reddit.com/video/{short_id}"
SHARE_URL = "https://www.reddit.com/r/{sub}/s/{share_id}"

_MS: Final = 1000


def _now_ms() -> int:
    return int(time.time() * _MS)


def _dig(data: Any, *path: str | int) -> Any:
    for key in path:
        try:
            data = data[key]
        except (KeyError, IndexError, TypeError):
            return None
    return data


class RedditExtractor:
    def __init__(self, client: httpx.AsyncClient, cookies: CookieStore) -> None:
        self.client = client
        self.cookies = cookies

    async def _access_token(self) -> str | None:
        """cobalt's `getAccessToken`: reuse the cached token until `expiry`.

        The cookie string of `reddit` must hold client_id, client_secret and
        refresh_token; access_token, refresh_token and expiry are written back.
        """
        handle = self.cookies.get("reddit")
        if handle is None:
            return None
        values = handle.cookie.values()
        token = values.get("access_token")
        expiry = values.get("expiry")
        try:
            fresh = bool(token) and expiry is not None and int(expiry) >= _now_ms()
        except ValueError:
            fresh = False
        if fresh:
            return token

        credentials = f"{values.get('client_id')}:{values.get('client_secret')}"
        try:
            response = await self.client.post(
                TOKEN_URL,
                headers={
                    "authorization": "Basic "
                    + base64.b64encode(credentials.encode()).decode(),
                    "content-type": "application/x-www-form-urlencoded",
                    "user-agent": GENERIC_USER_AGENT,
                    "accept": "application/json",
                },
                content=urlencode(
                    {
                        "grant_type": "refresh_token",
                        "refresh_token": values.get("refresh_token", ""),
                    }
                ),
            )
            data = response.json()
        except (httpx.HTTPError, ValueError):
            return None
        access_token = _dig(data, "access_token")
        if not isinstance(access_token, str) or not access_token:
            return None

        updates = {
            "access_token": access_token,
            "expiry": str(_now_ms() + int(_dig(data, "expires_in") or 0) * _MS),
        }
        refresh = _dig(data, "refresh_token")
        if isinstance(refresh, str) and refresh:
            updates["refresh_token"] = refresh
        self.cookies.update_values(handle, updates)
        return access_token

    async def _audio_exists(self, url: str) -> bool:
        try:
            response = await self.client.head(url)
        except httpx.HTTPError:
            return False
        return response.status_code == 200

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        token = await self._access_token()
        headers = {"user-agent": GENERIC_USER_AGENT, "accept": "application/json"}
        if token:
            headers["authorization"] = f"Bearer {token}"

        resolved: dict[str, str] | None = params
        if "shortId" in params:
            resolved = await resolve_redirecting_url(
                self.client,
                SHORT_URL.format(short_id=params["shortId"]),
                headers=headers,
            )
        if resolved is not None and "id" not in resolved and "shareId" in resolved:
            resolved = await resolve_redirecting_url(
                self.client,
                SHARE_URL.format(
                    sub=resolved.get("sub", ""), share_id=resolved["shareId"]
                ),
                headers=headers,
            )
        if not resolved or "id" not in resolved:
            return ExtractError(ErrorCode.FETCH_SHORT_LINK)
        post_id = resolved["id"]

        template = OAUTH_COMMENTS_URL if token else COMMENTS_URL
        try:
            response = await self.client.get(
                template.format(id=post_id), headers=headers
            )
            payload = response.json()
        except (httpx.HTTPError, ValueError):
            return ExtractError(ErrorCode.FETCH_FAIL)
        if not isinstance(payload, list):
            return ExtractError(ErrorCode.FETCH_FAIL)

        post = _dig(payload, 0, "data", "children", 0, "data")
        owner = resolved.get("sub") or resolved.get("user")
        source_id = f"{str(owner).lower()}_{post_id}" if owner else post_id

        url = _dig(post, "url")
        if isinstance(url, str) and url.endswith(".gif"):
            return self._plain(url, f"reddit_{source_id}.gif", options)

        video = _dig(post, "secure_media", "reddit_video")
        if not isinstance(video, dict):
            return ExtractError(ErrorCode.FETCH_EMPTY)
        if is_too_long(float(video.get("duration") or 0), options.duration_limit):
            return ExtractError(ErrorCode.CONTENT_TOO_LONG)
        fallback = video.get("fallback_url")
        if not isinstance(fallback, str):
            return ExtractError(ErrorCode.FETCH_EMPTY)

        video_url = fallback.split("?")[0]
        audio_url = f"{fallback.split('DASH')[0]}audio"
        if ".mp4" in video_url:
            audio_url = f"{video_url.split('_')[0]}_audio.mp4"
        if not await self._audio_exists(audio_url):
            audio_url = f"{video_url.split('_')[0]}_AUDIO_128.mp4"
            if not await self._audio_exists(audio_url):
                return self._plain(video_url, f"reddit_{source_id}.mp4", options)

        return ExtractResult(
            url=video_url,
            audio_url=audio_url,
            filename=f"reddit_{source_id}.mp4",
            audio_filename=f"reddit_{source_id}_audio",
        )

    @staticmethod
    def _plain(
        url: str, filename: str, options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        # A gif or a silent video: audio requests get `audio_not_supported` (cobalt).
        if options.is_audio_only:
            return ExtractError(ErrorCode.AUDIO_NOT_SUPPORTED)
        return ExtractResult(url=url, filename=filename, audio_filename="")
