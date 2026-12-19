import re
from typing import Any, Final
from urllib.parse import urljoin

import httpx

from social_downloader.domain.duration import is_too_long
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import (
    ExtractOptions,
    ExtractResult,
    FileMetadata,
)
from social_downloader.domain.filename import FilenameAttributes
from social_downloader.domain.hls import HlsVariant, parse_master

TOKEN_URL: Final = "https://api.vimeo.com/oauth/authorize/client"
VIDEO_URL: Final = "https://api.vimeo.com/videos/{id}"
PLAYER_URL: Final = "https://player.vimeo.com/"
HLS_CDN: Final = "akfire_interconnect_quic"
AUTH_ERROR: Final = 8003
MAX_QUALITY: Final = 9000
_RENDITION: Final = re.compile(r"(\d+)p")

# The widths of Vimeo's HLS renditions and the quality label each one means (cobalt).
_WIDTH_TO_HEIGHT: Final = {
    3840: 2160,
    2732: 1440,
    2560: 1440,
    2048: 1080,
    1920: 1080,
    1366: 720,
    1280: 720,
    960: 480,
    640: 360,
    426: 240,
}

# The public client of Vimeo's Android app, as in cobalt.
_GENERIC_HEADERS: Final = {
    "accept": "application/vnd.vimeo.*+json; version=3.4.10",
    "user-agent": (
        "com.vimeo.android.videoapp (Google, Pixel 7a, google, Android 16/36 "
        "Version 11.8.1) Kotlin VimeoNetworking/3.12.0"
    ),
    "authorization": (
        "Basic NzRmYTg5YjgxMWExY2JiNzUwZDg1MjhkMTYzZjQ4YWYyOGEyZGJlMTp4OGx2NFd3Qn"
        "NvY1lkamI2UVZsdjdDYlNwSDUrdm50YzdNNThvWDcwN1JrenJGZC9tR1lReUNlRjRSVklZeWhY"
        "ZVpRS0tBcU9YYzRoTGY2Z1dlVkJFYkdJc0dMRHpoZWFZbU0reDRqZ1dkZ1diZmdIdGUrNUM5R"
        "VBySlM0VG1qcw=="
    ),
    "accept-language": "en",
}


def _wanted_height(options: ExtractOptions) -> int:
    """The height to look for: max and audio-only ask for the biggest, 240 at least."""
    if options.is_audio_only or options.quality == "max":
        return MAX_QUALITY
    return max(int(options.quality), 240)


class VimeoExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client
        self._bearer: str | None = None

    async def _get_bearer(self, *, refresh: bool = False) -> str | None:
        if self._bearer is not None and not refresh:
            return self._bearer
        try:
            response = await self.client.post(
                TOKEN_URL,
                headers={
                    **_GENERIC_HEADERS,
                    "content-type": "application/x-www-form-urlencoded",
                },
                data={
                    "scope": (
                        "private public create edit delete interact upload "
                        "purchased stats"
                    ),
                    "grant_type": "client_credentials",
                },
            )
            token = response.json().get("access_token")
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        if not isinstance(token, str) or not token:
            return None
        self._bearer = token
        return token

    async def _api_info(self, bearer: str, video_id: str) -> dict[str, Any] | None:
        try:
            response = await self.client.get(
                VIDEO_URL.format(id=video_id),
                headers={**_GENERIC_HEADERS, "authorization": f"Bearer {bearer}"},
            )
            info = response.json()
        except (httpx.HTTPError, ValueError):
            return None
        return info if isinstance(info, dict) else None

    async def _json(self, url: str) -> dict[str, Any] | None:
        try:
            data = (await self.client.get(url)).json()
        except (httpx.HTTPError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    async def _hls(
        self, info: dict[str, Any], options: ExtractOptions
    ) -> ExtractResult | ExtractError | None:
        """Audio-only requests read the HLS master (it has the separate audio track)."""
        config_url = info.get("config_url")
        if not isinstance(config_url, str):
            return None
        config = await self._json(config_url)
        if config is None:
            return ExtractError(ErrorCode.FETCH_FAIL)
        duration = (config.get("video") or {}).get("duration") or 0
        if is_too_long(duration, options.duration_limit):
            return ExtractError(ErrorCode.CONTENT_TOO_LONG)

        cdns = ((config.get("request") or {}).get("files") or {}).get("hls") or {}
        master_url = ((cdns.get("cdns") or {}).get(HLS_CDN) or {}).get("url")
        if not isinstance(master_url, str):
            return ExtractError(ErrorCode.FETCH_FAIL)
        try:
            response = await self.client.get(master_url)
            manifest = response.text
        except httpx.HTTPError:
            return ExtractError(ErrorCode.FETCH_FAIL)
        if not manifest:
            return ExtractError(ErrorCode.FETCH_FAIL)

        master = parse_master(manifest, str(response.url))
        variants = sorted(master.variants, key=lambda v: v.bandwidth, reverse=True)
        if not variants:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        best: HlsVariant = variants[0]
        wanted = _wanted_height(options)
        if best.width is not None and wanted < _WIDTH_TO_HEIGHT.get(best.width, 0):
            best = next(
                (v for v in variants if _WIDTH_TO_HEIGHT.get(v.width or 0) == wanted),
                best,
            )

        audio = next(
            (
                r
                for r in master.renditions
                if r.type == "AUDIO" and r.group_id == best.audio_group and r.uri
            ),
            None,
        )
        if audio is None and options.is_audio_only:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        label = f"{_WIDTH_TO_HEIGHT.get(best.width or 0, best.height)}p"
        return ExtractResult(
            url=best.uri,
            audio_url=audio.uri if audio is not None else None,
            filename="",
            audio_filename="",
            is_hls=True,
            best_audio="mp3",
            best_audio_mode="encode",
            filename_attributes=FilenameAttributes(
                service="vimeo",
                id="",
                title="",
                resolution=f"{best.width}x{best.height}",
                quality_label=label,
            ),
        )

    async def _direct(
        self, info: dict[str, Any], options: ExtractOptions
    ) -> ExtractResult | None:
        files = info.get("files")
        if not isinstance(files, list):
            return None
        wanted = _wanted_height(options)
        match: dict[str, Any] | None = None
        match_height = 0
        for candidate in files:
            if not isinstance(candidate, dict) or not candidate.get("link"):
                continue
            label = _RENDITION.fullmatch(str(candidate.get("rendition", "")))
            if label is None:  # "hls", "dash", or anything that is not `<height>p`
                continue
            height = int(label.group(1))
            if match is None or abs(height - wanted) <= abs(match_height - wanted):
                match, match_height = candidate, height
        if match is None:
            return None

        subtitles: str | None = None
        config_url = info.get("config_url")
        if options.subtitle_lang and isinstance(config_url, str):
            config = await self._json(config_url)
            tracks = ((config or {}).get("request") or {}).get("text_tracks") or []
            track = next(
                (
                    t
                    for t in tracks
                    if isinstance(t, dict)
                    and str(t.get("lang", "")).startswith(options.subtitle_lang)
                ),
                None,
            )
            if track is not None and track.get("url"):
                subtitles = urljoin(PLAYER_URL, str(track["url"]))

        return ExtractResult(
            url=str(match["link"]),
            subtitles_url=subtitles,
            filename="",
            audio_filename="",
            best_audio="mp3",
            best_audio_mode="encode",
            filename_attributes=FilenameAttributes(
                service="vimeo",
                id="",
                title="",
                resolution=f"{match.get('width')}x{match.get('height')}",
                quality_label=str(match["rendition"]),
            ),
        )

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        video_id = params["id"]
        api_id = (
            f"{video_id}:{params['password']}" if params.get("password") else video_id
        )

        bearer = await self._get_bearer()
        if bearer is None:
            return ExtractError(ErrorCode.FETCH_FAIL)
        info = await self._api_info(bearer, api_id)
        if info is not None and info.get("error_code") == AUTH_ERROR:
            bearer = await self._get_bearer(refresh=True)
            if bearer is None:
                return ExtractError(ErrorCode.FETCH_FAIL)
            info = await self._api_info(bearer, api_id)
        if info is None or info.get("error_code"):
            return ExtractError(ErrorCode.FETCH_EMPTY)

        response: ExtractResult | ExtractError | None = None
        if options.is_audio_only:
            response = await self._hls(info, options)
        if response is None:
            response = await self._direct(info, options)
        if response is None:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        if isinstance(response, ExtractError):
            return response

        if is_too_long(info.get("duration") or 0, options.duration_limit):
            return ExtractError(ErrorCode.CONTENT_TOO_LONG)

        title = str(info.get("name") or "")
        author = str((info.get("user") or {}).get("name") or "") or None
        attributes = response.filename_attributes
        assert attributes is not None
        return ExtractResult(
            url=response.url,
            audio_url=response.audio_url,
            subtitles_url=response.subtitles_url,
            is_hls=response.is_hls,
            best_audio=response.best_audio,
            best_audio_mode=response.best_audio_mode,
            filename=f"vimeo_{video_id}.mp4",
            audio_filename=f"vimeo_{video_id}_audio",
            metadata=FileMetadata(
                title=title,
                sublanguage=options.subtitle_lang if response.subtitles_url else None,
            ),
            filename_attributes=FilenameAttributes(
                service="vimeo",
                id=video_id,
                title=title,
                author=author,
                resolution=attributes.resolution,
                quality_label=attributes.quality_label,
            ),
        )
