from typing import Any, Final
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import (
    ExtractOptions,
    ExtractResult,
    MediaItem,
)
from social_downloader.domain.hls import parse_master
from social_downloader.infra.http import APP_USER_AGENT

API_URL: Final = "https://public.api.bsky.app/xrpc/app.bsky.feed.getPostThread"
VIDEO_HOST: Final = "https://video.bsky.app/"
_PLAYLIST_PREFIX: Final = ("video.bsky.app/watch/", "video.cdn.bsky.app/hls/")
GIF_HOST: Final = "media.tenor.com"


def _error_for(code: str) -> ExtractError:
    if code == "InvalidRequest":
        return ExtractError(ErrorCode.LINK_UNSUPPORTED)
    # NotFound, InternalServerError and anything unknown (cobalt)
    return ExtractError(ErrorCode.CONTENT_POST_UNAVAILABLE)


class BlueskyExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def _video(
        self, media: dict[str, Any], name: str
    ) -> ExtractResult | ExtractError:
        playlist = media.get("playlist")
        if not isinstance(playlist, str) or not playlist.startswith(VIDEO_HOST):
            return ExtractError(ErrorCode.FETCH_EMPTY)
        master_url = playlist.replace(*_PLAYLIST_PREFIX)
        try:
            response = await self.client.get(master_url)
            if response.status_code != 200:
                return ExtractError(ErrorCode.FETCH_EMPTY)
            variants = parse_master(response.text, str(response.url)).variants
        except httpx.HTTPError:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        if not variants:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        best = variants[0]
        for variant in variants[1:]:
            # cobalt: `a.bandwidth > b.bandwidth ? a : b`, a tie keeps the later one
            if not best.bandwidth > variant.bandwidth:
                best = variant
        return ExtractResult(
            url=urljoin(master_url, best.uri),
            filename=f"{name}.mp4",
            audio_filename=f"{name}_audio",
            is_hls=True,
        )

    def _images(self, embed: dict[str, Any], name: str) -> ExtractResult | ExtractError:
        images = [i for i in embed.get("images") or [] if isinstance(i, dict)]
        urls = [str(i["fullsize"]) for i in images if i.get("fullsize")]
        if not urls:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        if len(urls) == 1:
            return ExtractResult(
                url=urls[0],
                is_photo=True,
                filename=f"{name}.jpg",
                audio_filename=f"{name}_audio",
            )
        # Deviation from cobalt: its picker links go through tunnels, which we don't
        # have for pickers yet (open question 92). Thumbnails are Bluesky's own.
        return ExtractResult(
            url="",
            filename=f"{name}.jpg",
            audio_filename=f"{name}_audio",
            items=tuple(
                MediaItem(
                    type="photo",
                    url=str(image["fullsize"]),
                    thumb=str(image["thumb"]) if image.get("thumb") else None,
                )
                for image in images
                if image.get("fullsize")
            ),
        )

    def _gif(self, external: object, name: str) -> ExtractResult | ExtractError:
        uri = external.get("uri") if isinstance(external, dict) else None
        if not isinstance(uri, str):
            return ExtractError(ErrorCode.FETCH_EMPTY)
        parts = urlsplit(uri)
        if parts.hostname != GIF_HOST:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        # drop the downscaling parameters such as `?hh=498&ww=498`
        return ExtractResult(
            url=urlunsplit(parts._replace(query="")),
            is_photo=True,
            filename=f"{name}.gif",
            audio_filename=f"{name}_audio",
        )

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        user, post = params["user"], params["post"]
        try:
            response = await self.client.get(
                API_URL,
                params={
                    "depth": "0",
                    "parentHeight": "0",
                    "uri": f"at://{user}/app.bsky.feed.post/{post}",
                },
                headers={"user-agent": APP_USER_AGENT},
            )
            thread = response.json()
        except (httpx.HTTPError, ValueError):
            return ExtractError(ErrorCode.FETCH_EMPTY)
        if not isinstance(thread, dict):
            return ExtractError(ErrorCode.FETCH_EMPTY)
        if thread.get("error"):
            return _error_for(str(thread["error"]))

        embed = ((thread.get("thread") or {}).get("post") or {}).get("embed")
        if not isinstance(embed, dict):
            return ExtractError(ErrorCode.FETCH_EMPTY)
        name = f"bluesky_{user}_{post}"

        match embed.get("$type"):
            case "app.bsky.embed.video#view":
                return await self._video(embed, name)
            case "app.bsky.embed.images#view":
                return self._images(embed, name)
            case "app.bsky.embed.external#view":
                return self._gif(embed.get("external"), name)
            case "app.bsky.embed.recordWithMedia#view":
                media = embed.get("media")
                if not isinstance(media, dict):
                    return ExtractError(ErrorCode.FETCH_EMPTY)
                if media.get("$type") == "app.bsky.embed.external#view":
                    return self._gif(media.get("external"), name)
                if media.get("$type") == "app.bsky.embed.images#view":
                    return self._images(
                        media, name
                    )  # cobalt sends these to the video code
                return await self._video(media, name)
        return ExtractError(ErrorCode.FETCH_EMPTY)
