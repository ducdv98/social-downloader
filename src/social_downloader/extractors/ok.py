import html as html_lib
import json
import re
from typing import Final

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
from social_downloader.infra.http import GENERIC_USER_AGENT

VIDEO_URL = "https://ok.ru/video/{id}"

RESOLUTIONS: Final = {
    "ultra": "2160",
    "quad": "1440",
    "full": "1080",
    "hd": "720",
    "sd": "480",
    "low": "360",
    "lowest": "240",
    "mobile": "144",
}

_OPTIONS: Final = re.compile(
    r'<div data-module="OKVideo" .*? data-options="(\{.*?\})"( .*?)>'
)


class _Video(BaseModel):
    name: str
    url: str
    disallowed: bool = False


class _Movie(BaseModel):
    title: str
    duration: float | None = 0
    is_live: bool | None = None


class _Author(BaseModel):
    name: str | None = None


class _Metadata(BaseModel):
    provider: str | None = None
    movie: _Movie
    videos: list[_Video] = []
    author: _Author | None = None
    compilationTitle: str | None = None  # noqa: N815


def _parse_metadata(page: str) -> _Metadata | None:
    found = _OPTIONS.search(page)
    if found is None:
        return None
    try:
        options = json.loads(html_lib.unescape(found.group(1)))
        metadata = options["flashvars"]["metadata"]
        # Older pages hold the metadata as a JSON string, current ones as an object.
        if isinstance(metadata, str):
            metadata = json.loads(metadata)
        return _Metadata.model_validate(metadata)
    except (ValueError, KeyError, TypeError, ValidationError):
        return None


class OkExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        video_id = params["id"]
        quality = "2160" if options.quality == "max" else options.quality
        try:
            response = await self.client.get(
                VIDEO_URL.format(id=video_id),
                headers={"user-agent": GENERIC_USER_AGENT},
                follow_redirects=True,
            )
        except httpx.HTTPError:
            return ExtractError(ErrorCode.FETCH_FAIL)
        if not response.text:
            return ExtractError(ErrorCode.FETCH_FAIL)

        data = _parse_metadata(response.text)
        if data is None:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        if data.provider != "UPLOADED_ODKL":
            return ExtractError(ErrorCode.LINK_UNSUPPORTED)
        if data.movie.is_live:
            return ExtractError(ErrorCode.CONTENT_VIDEO_LIVE)
        if is_too_long(data.movie.duration or 0, options.duration_limit):
            return ExtractError(ErrorCode.CONTENT_TOO_LONG)

        videos = [v for v in data.videos if not v.disallowed]
        best = next((v for v in videos if RESOLUTIONS.get(v.name) == quality), None)
        if best is None and videos:
            best = videos[-1]
        if best is None:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        if options.is_audio_only:
            return ExtractError(ErrorCode.AUDIO_NOT_SUPPORTED)

        label = f"{RESOLUTIONS.get(best.name, 'undefined')}p"
        title = data.movie.title.strip()
        author = (
            (data.author.name if data.author and data.author.name else None)
            or data.compilationTitle
            or None
        )
        return ExtractResult(
            url=best.url,
            filename=f"ok_{video_id}.mp4",
            audio_filename=f"ok_{video_id}_audio",
            needs_proxy=True,
            metadata=FileMetadata(title=title),
            filename_attributes=FilenameAttributes(
                service="ok",
                id=video_id,
                title=title,
                author=author.strip() if author else None,
                resolution=label,
                quality_label=label,
            ),
        )
