import base64
import json
import time
from typing import Any, Final

import httpx
from pydantic import BaseModel, ValidationError

from social_downloader.domain.duration import is_too_long
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import (
    ExtractOptions,
    ExtractResult,
    FileMetadata,
)
from social_downloader.domain.filename import FilenameAttributes
from social_downloader.domain.hls import HlsMaster, HlsVariant, parse_master

TOKEN_URL: Final = "https://graphql.api.dailymotion.com/oauth/token"
GRAPHQL_URL: Final = "https://graphql.api.dailymotion.com/"
_APP_USER_AGENT: Final = "dailymotion/240213162706 CFNetwork/1492.0.1 Darwin/23.3.0"
# The public client id and secret of Dailymotion's iOS app, as in cobalt.
_BASIC_AUTH: Final = (
    "Basic "
    "MGQyZDgyNjQwOWFmOWU3MmRiNWQ6ODcxNmJmYTVjYmEwMmUwMGJkYTVmYTg1NTliNDIwMzQ3NzIyYWMzYQ=="
)
_QUERY: Final = """
    query Media($xid: String!, $password: String) {
        media(xid: $xid, password: $password) {
        __typename
            ... on Video {
                xid
                hlsURL
                duration
                title
                channel {
                    displayName
                }
            }
        }
    }
"""


class _Channel(BaseModel):
    displayName: str = ""  # noqa: N815


class _Video(BaseModel):
    typename: str | None = None
    xid: str = ""
    hlsURL: str | None = None  # noqa: N815
    duration: float = 0
    title: str = ""
    channel: _Channel | None = None


def _token_expiry_ms(token: str) -> int:
    """The `exp` claim of a JWT, in milliseconds (0 when it can't be read)."""
    try:
        payload = token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return int(data["exp"]) * 1000
    except (IndexError, ValueError, KeyError, TypeError):
        return 0


def _best_avc1(master: HlsMaster) -> HlsVariant | None:
    candidates = [
        v
        for v in master.variants
        if "avc1" in v.codecs and v.width is not None and v.height is not None
    ]
    best: HlsVariant | None = None
    for variant in candidates:
        # cobalt: `a.bandwidth > b.bandwidth ? a : b`, so a tie keeps the later one.
        if best is None or not best.bandwidth > variant.bandwidth:
            best = variant
    return best


class DailymotionExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client
        self._token: str | None = None

    async def _get_token(self) -> str | None:
        if (
            self._token is not None
            and _token_expiry_ms(self._token) > time.time() * 1000
        ):
            return self._token
        try:
            response = await self.client.post(
                TOKEN_URL,
                headers={
                    "content-type": "application/x-www-form-urlencoded; charset=utf-8",
                    "user-agent": _APP_USER_AGENT,
                    "authorization": _BASIC_AUTH,
                },
                content="traffic_segment=&grant_type=client_credentials",
            )
            token = response.json().get("access_token")
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        if not isinstance(token, str) or not token:
            return None
        self._token = token
        return token

    async def _media(self, token: str, video_id: str) -> dict[str, Any] | None:
        try:
            response = await self.client.post(
                GRAPHQL_URL,
                headers={
                    "user-agent": _APP_USER_AGENT,
                    "authorization": f"Bearer {token}",
                    "content-type": "application/json",
                    "x-dm-appinfo-version": "7.16.0_240213162706",
                    "x-dm-appinfo-type": "iosapp",
                    "x-dm-appinfo-id": "com.dailymotion.dailymotion",
                },
                content=json.dumps(
                    {
                        "operationName": "Media",
                        "query": _QUERY,
                        "variables": {"xid": video_id},
                    }
                ),
            )
            if response.status_code != 200:
                return None
            data = response.json().get("data")
            media = data.get("media") if isinstance(data, dict) else None
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        return media if isinstance(media, dict) else None

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        token = await self._get_token()
        if token is None:
            return ExtractError(ErrorCode.FETCH_FAIL)

        raw = await self._media(token, params["id"])
        if raw is None or raw.get("__typename") != "Video" or not raw.get("hlsURL"):
            return ExtractError(ErrorCode.FETCH_EMPTY)
        try:
            media = _Video.model_validate({**raw, "typename": raw["__typename"]})
        except ValidationError:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        if is_too_long(media.duration, options.duration_limit):
            return ExtractError(ErrorCode.CONTENT_TOO_LONG)

        try:
            response = await self.client.get(media.hlsURL or "")
            manifest = response.text
        except httpx.HTTPError:
            return ExtractError(ErrorCode.FETCH_FAIL)
        if not manifest:
            return ExtractError(ErrorCode.FETCH_FAIL)

        master = parse_master(manifest, str(response.url))
        best = _best_avc1(master)
        if best is None or best.width is None or best.height is None:
            return ExtractError(ErrorCode.FETCH_EMPTY)

        # Dailymotion's automatic captions may use ASSOC-LANGUAGE as their only
        # language tag. Prefer LANGUAGE when the track supplies it.
        subtitles_url: str | None = None
        metadata = FileMetadata(title=media.title)
        if options.subtitle_lang:
            track = next(
                (
                    r
                    for r in master.renditions
                    if r.type == "SUBTITLES"
                    and r.group_id == best.subtitles_group
                    and r.uri
                    and (r.language or r.associated_language or "")
                    .lower()
                    .startswith(options.subtitle_lang)
                ),
                None,
            )
            if track is not None:
                subtitles_url = track.uri
                metadata = FileMetadata(
                    title=media.title, sublanguage=options.subtitle_lang
                )

        author = media.channel.displayName if media.channel else None
        return ExtractResult(
            url=best.uri,
            filename=f"dailymotion_{media.xid}_{best.width}x{best.height}.mp4",
            audio_filename=f"dailymotion_{media.xid}_audio",
            is_hls=True,
            subtitles_url=subtitles_url,
            metadata=metadata,
            filename_attributes=FilenameAttributes(
                service="dailymotion",
                id=media.xid,
                title=media.title,
                author=author or None,
                resolution=f"{best.width}x{best.height}",
                quality_label=f"{best.height}p",
            ),
        )
