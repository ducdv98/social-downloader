import re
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
from social_downloader.domain.options import OutputAudioFormat
from social_downloader.extractors.redirect import resolve_redirecting_url

HOME_URL: Final = "https://soundcloud.com/"
RESOLVE_URL: Final = "https://api-v2.soundcloud.com/resolve"
SHORT_URL: Final = "https://on.soundcloud.com/{short_link}"
SCRIPT_HOST: Final = "https://a-v2.sndcdn.com/"

_VERSION: Final = re.compile(r'<script>window\.__sc_version="([0-9]{10})"</script>')
_HYDRATED_ID: Final = re.compile(
    r'"hydratable"\s*:\s*"apiClient"\s*,\s*"data"\s*:\s*\{\s*"id"\s*:\s*"([^"]+)"'
)
_SCRIPT_SRC: Final = re.compile(r'<script.+?src="(.+?)"')
_SCRIPT_ID: Final = re.compile(r',client_id:"([A-Za-z0-9]{32})",')


def _best_for_preset(
    transcodings: list[dict[str, Any]], preset: str
) -> dict[str, Any] | None:
    """A progressive file beats an HLS one; encrypted and snipped ones are skipped."""
    inferior: dict[str, Any] | None = None
    for entry in transcodings:
        protocol = (entry.get("format") or {}).get("protocol") or ""
        if entry.get("snipped") or "encrypted" in protocol:
            continue
        if str(entry.get("preset", "")).startswith(f"{preset}_"):
            if protocol == "progressive":
                return entry
            inferior = entry
    return inferior


def _aac_bitrate_rank(entry: dict[str, Any]) -> int:
    """Sort key: the biggest `aac_<n>k` preset goes last, where the helper looks."""
    found = re.fullmatch(r"aac_(\d+)k", str(entry.get("preset", "")))
    return int(found.group(1)) if found else 0


class SoundCloudExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client
        self._client_id: str | None = None

    async def _text(self, url: str) -> str | None:
        try:
            return (await self.client.get(url)).text
        except httpx.HTTPError:
            return None

    async def _find_client_id(self) -> str | None:
        """The public client id from soundcloud.com (cobalt `findClientID`)."""
        home = await self._text(HOME_URL)
        if home is None or _VERSION.search(home) is None:
            return None
        hydrated = _HYDRATED_ID.search(home)
        if hydrated:
            return hydrated.group(1)
        for script in _SCRIPT_SRC.finditer(home):
            url = script.group(1)
            if not url.startswith(SCRIPT_HOST):
                return None
            code = await self._text(url)
            found = _SCRIPT_ID.search(code or "")
            if found:
                return found.group(1)
        return None

    async def _client_id_cached(self, *, refresh: bool = False) -> str | None:
        if self._client_id is None or refresh:
            self._client_id = await self._find_client_id()
        return self._client_id

    async def _resolve(self, link: str) -> dict[str, Any] | ExtractError:
        """The track's JSON. A refused client id is replaced once and tried again."""
        for attempt in (0, 1):
            client_id = await self._client_id_cached(refresh=attempt == 1)
            if client_id is None:
                return ExtractError(ErrorCode.FETCH_FAIL)
            try:
                response = await self.client.get(
                    RESOLVE_URL, params={"url": link, "client_id": client_id}
                )
                if response.status_code in (401, 403) and attempt == 0:
                    continue
                track = response.json()
            except (httpx.HTTPError, ValueError):
                return ExtractError(ErrorCode.FETCH_FAIL)
            if not isinstance(track, dict) or "errors" in track:
                return ExtractError(ErrorCode.FETCH_FAIL)
            track["_client_id"] = client_id
            return track
        return ExtractError(ErrorCode.FETCH_FAIL)

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        params = dict(params)
        if params.get("shortLink"):
            resolved = await resolve_redirecting_url(
                self.client, SHORT_URL.format(short_link=params["shortLink"])
            )
            params.update(resolved or {})

        if not (params.get("author") and params.get("song")):
            if params.get("shortLink"):
                return ExtractError(ErrorCode.FETCH_SHORT_LINK)
            return ExtractError(ErrorCode.LINK_UNSUPPORTED)
        link = f"https://soundcloud.com/{params['author']}/{params['song']}"
        if params.get("accessKey"):
            link += f"/s-{params['accessKey']}"

        track = await self._resolve(link)
        if isinstance(track, ExtractError):
            return track
        client_id = str(track["_client_id"])

        duration = track.get("duration") or 0
        if is_too_long(duration, options.duration_limit, unit="milliseconds"):
            return ExtractError(ErrorCode.CONTENT_TOO_LONG)
        if track.get("policy") == "BLOCK":
            return ExtractError(ErrorCode.CONTENT_REGION)
        if track.get("policy") == "SNIP":
            return ExtractError(ErrorCode.CONTENT_PAID)

        transcodings = (track.get("media") or {}).get("transcodings") or []
        if not transcodings:
            return ExtractError(ErrorCode.FETCH_EMPTY)

        best_audio: OutputAudioFormat = "opus"
        selected = _best_for_preset(transcodings, "opus")
        mp3 = _best_for_preset(transcodings, "mp3")
        # mp3 when the user asks for it or when there is no opus
        if mp3 is not None and (options.audio_format == "mp3" or selected is None):
            selected, best_audio = mp3, "mp3"
        if selected is None:
            # Deviation (ADR 0041): in 2026 many tracks list only `aac_160k` and
            # `aac_96k` HLS streams, so cobalt's opus and mp3 presets find nothing.
            best_audio = "m4a"
            selected = _best_for_preset(
                sorted(transcodings, key=_aac_bitrate_rank), "aac"
            )
        if selected is None or not isinstance(selected.get("url"), str):
            return ExtractError(ErrorCode.FETCH_EMPTY)

        try:
            answer = await self.client.get(
                selected["url"],
                params={
                    "client_id": client_id,
                    "track_authorization": track.get("track_authorization") or "",
                },
            )
            file_url = answer.json().get("url")
        except (httpx.HTTPError, ValueError, AttributeError):
            return ExtractError(ErrorCode.FETCH_EMPTY)
        if not isinstance(file_url, str) or not file_url:
            return ExtractError(ErrorCode.FETCH_EMPTY)

        track_id = str(track.get("id", ""))
        title = str(track.get("title") or "").strip()
        is_hls = file_url.split("?")[0].endswith(".m3u8")
        return ExtractResult(
            url=file_url,
            filename=f"soundcloud_{track_id}",
            audio_filename=f"soundcloud_{track_id}_audio",
            is_audio_only=True,
            is_hls=is_hls,
            best_audio=best_audio,
            best_audio_mode="copy",
            metadata=FileMetadata(title=title or None),
            filename_attributes=FilenameAttributes(
                service="soundcloud", id=track_id, title=title
            ),
        )
