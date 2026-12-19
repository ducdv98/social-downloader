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
from social_downloader.domain.hls import (
    closest_to_height,
    parse_master,
    quality_height,
)

PLAY_URL: Final = "https://rutube.ru/api/play/options/{id}/"
YAPPY_URL: Final = (
    "https://rutube.ru/pangolin/api/web/yappy/v4/yappypage/"
    "?client=wdp&videoId={id}&page=1&page_size=1"
)


class _Detail(BaseModel):
    type: str | None = None


class _Balancer(BaseModel):
    m3u8: str


class _Author(BaseModel):
    name: str = ""


class _Caption(BaseModel):
    format: str = ""
    code: str = ""
    file: str = ""


class _LiveStreams(BaseModel):
    hls: object | None = None


class _Play(BaseModel):
    detail: object | None = None
    video_balancer: _Balancer | None = None
    live_streams: _LiveStreams | None = None
    duration: float = 0
    title: str = ""
    author: _Author | None = None
    captions: list[_Caption] | None = None


class RutubeExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def _json(self, url: str, params: dict[str, str] | None = None) -> Any:
        try:
            response = await self.client.get(url, params=params)
            return response.json()
        except (httpx.HTTPError, ValueError):
            return None

    async def _yappy(self, yappy_id: str) -> ExtractResult | ExtractError:
        answer = await self._json(YAPPY_URL.format(id=yappy_id))
        results = answer.get("results") if isinstance(answer, dict) else None
        link = next(
            (
                r.get("link")
                for r in results or []
                if isinstance(r, dict) and r.get("id") == yappy_id
            ),
            None,
        )
        if not isinstance(link, str) or not link:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        return ExtractResult(
            url=link,
            filename=f"rutube_yappy_{yappy_id}.mp4",
            audio_filename=f"rutube_yappy_{yappy_id}_audio",
        )

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        if "yappyId" in params:
            return await self._yappy(params["yappyId"])

        video_id = params["id"]
        query = {"no_404": "true", "referer": "", "pver": "v2"}
        if params.get("key"):
            query["p"] = params["key"]
        raw = await self._json(PLAY_URL.format(id=video_id), query)
        if not isinstance(raw, dict):
            return ExtractError(ErrorCode.FETCH_FAIL)

        detail = raw.get("detail")
        if isinstance(detail, dict) and detail.get("type") == "blocking_rule":
            return ExtractError(ErrorCode.CONTENT_VIDEO_REGION)
        try:
            play = _Play.model_validate(raw)
        except ValidationError:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        if play.detail or play.video_balancer is None:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        if play.live_streams is not None and play.live_streams.hls:
            return ExtractError(ErrorCode.CONTENT_VIDEO_LIVE)
        if is_too_long(play.duration, options.duration_limit, unit="milliseconds"):
            return ExtractError(ErrorCode.CONTENT_TOO_LONG)

        try:
            response = await self.client.get(play.video_balancer.m3u8)
            manifest = response.text
        except httpx.HTTPError:
            return ExtractError(ErrorCode.FETCH_FAIL)
        if not manifest:
            return ExtractError(ErrorCode.FETCH_FAIL)

        variants = list(parse_master(manifest, str(response.url)).variants)
        chosen = closest_to_height(variants, quality_height(options.quality))
        if chosen is None or chosen.width is None or chosen.height is None:
            return ExtractError(ErrorCode.FETCH_EMPTY)

        title = play.title.strip()
        author = play.author.name.strip() if play.author else ""
        metadata = FileMetadata(title=title)

        subtitles_url: str | None = None
        if options.subtitle_lang and play.captions:
            caption = next(
                (
                    c
                    for c in play.captions
                    if c.format in ("webvtt", "srt")
                    and c.code.startswith(options.subtitle_lang)
                ),
                None,
            )
            if caption is not None and caption.file:
                subtitles_url = caption.file
                metadata = FileMetadata(title=title, sublanguage=options.subtitle_lang)

        return ExtractResult(
            url=chosen.uri,
            filename=f"rutube_{video_id}_{chosen.width}x{chosen.height}.mp4",
            audio_filename=f"rutube_{video_id}_audio",
            is_hls=True,
            subtitles_url=subtitles_url,
            metadata=metadata,
            filename_attributes=FilenameAttributes(
                service="rutube",
                id=video_id,
                title=title,
                author=author or None,
                resolution=f"{chosen.width}x{chosen.height}",
                quality_label=f"{chosen.height}p",
            ),
        )
