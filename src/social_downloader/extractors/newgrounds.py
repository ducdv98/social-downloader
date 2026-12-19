import json
from typing import Final
from urllib.parse import unquote

import httpx
from pydantic import BaseModel, ValidationError

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import (
    ExtractOptions,
    ExtractResult,
    FileMetadata,
)
from social_downloader.domain.filename import FilenameAttributes
from social_downloader.infra.http import GENERIC_USER_AGENT

VIDEO_URL = "https://www.newgrounds.com/portal/video/{id}"
AUDIO_URL = "https://www.newgrounds.com/audio/listen/{id}"

_AUDIO_START: Final = ',"params":{'
_AUDIO_END: Final = ',"images":'


class _Source(BaseModel):
    src: str
    type: str


class _Video(BaseModel):
    title: str
    author: str
    sources: dict[str, list[_Source]]


class _AudioParams(BaseModel):
    name: str
    artist: str
    filename: str
    icon: str


class NewgroundsExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        if "id" in params:
            return await self._video(params["id"], options)
        if "audioId" in params:
            return await self._audio(params["audioId"])
        return ExtractError(ErrorCode.FETCH_EMPTY)

    async def _video(
        self, video_id: str, options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        try:
            response = await self.client.get(
                VIDEO_URL.format(id=video_id),
                headers={
                    "user-agent": GENERIC_USER_AGENT,
                    # Without it the page is HTML instead of JSON.
                    "x-requested-with": "XMLHttpRequest",
                },
            )
            video = _Video.model_validate(response.json())
        except (httpx.HTTPError, ValueError, ValidationError):
            return ExtractError(ErrorCode.FETCH_EMPTY)

        qualities = list(video.sources)
        if not qualities or not video.sources[qualities[0]]:
            return ExtractError(ErrorCode.FETCH_EMPTY)

        user_quality = "4k" if options.quality == "2160" else f"{options.quality}p"
        preferred = video.sources.get(user_quality)
        if preferred:
            chosen, quality = preferred[0], user_quality
        else:
            chosen, quality = video.sources[qualities[0]][0], qualities[0]
        if "mp4" not in chosen.type:
            return ExtractError(ErrorCode.FETCH_EMPTY)

        title = unquote(video.title)
        author = unquote(video.author)
        return ExtractResult(
            url=chosen.src,
            filename=f"newgrounds_{video_id}.mp4",
            audio_filename=f"newgrounds_{video_id}_audio",
            needs_proxy=True,
            metadata=FileMetadata(title=title),
            filename_attributes=FilenameAttributes(
                service="newgrounds",
                id=video_id,
                title=title,
                author=author,
                resolution=quality,
                quality_label=quality,
            ),
        )

    async def _audio(self, audio_id: str) -> ExtractResult | ExtractError:
        try:
            response = await self.client.get(
                AUDIO_URL.format(id=audio_id),
                headers={"user-agent": GENERIC_USER_AGENT},
            )
        except httpx.HTTPError:
            return ExtractError(ErrorCode.FETCH_FAIL)
        html = response.text
        if not html:
            return ExtractError(ErrorCode.FETCH_FAIL)

        _, found, rest = html.partition(_AUDIO_START)
        if not found:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        raw = rest.split(_AUDIO_END)[0]
        try:
            audio = _AudioParams.model_validate(json.loads("{" + raw + "}"))
        except (ValueError, ValidationError):
            return ExtractError(ErrorCode.FETCH_EMPTY)
        if not audio.name or not audio.artist or not audio.filename:
            return ExtractError(ErrorCode.FETCH_EMPTY)

        title = unquote(audio.name)
        return ExtractResult(
            url=audio.filename,
            filename=f"newgrounds_{audio_id}.mp3",
            audio_filename=f"newgrounds_{audio_id}_audio",
            is_audio_only=True,
            best_audio="mp3",
            needs_proxy=True,
            metadata=FileMetadata(title=title),
            filename_attributes=FilenameAttributes(
                service="newgrounds",
                id=audio_id,
                title=title,
                author=unquote(audio.artist),
            ),
        )
