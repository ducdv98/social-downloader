"""YouTube through yt-dlp (ADR 0042).

yt-dlp finds the stream URLs (it solves YouTube's signature and `n` challenges); the
choice between them is cobalt's, in `domain/youtube.py`. The only function that
imports yt-dlp is `ytdlp_fetch`; tests give the extractor a fake one.
"""

import asyncio
import http.cookiejar
import shutil
from collections.abc import Callable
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
from social_downloader.domain.youtube import (
    CODEC_FAMILIES,
    choose,
    error_for_message,
    normalize_formats,
    normalize_quality,
    quality_number,
)
from social_downloader.infra.cookies import CookieStore

EXTRACT_TIMEOUT_SECONDS: Final = 60.0
MAX_CONCURRENT_EXTRACTIONS: Final = 4
VIDEO_ID_LENGTH: Final = 11

type FetchInfo = Callable[[str, str | None], dict[str, Any]]


class YoutubeFetchError(Exception):
    """yt-dlp could not read the video; the message is yt-dlp's own."""


def _js_runtimes() -> dict[str, dict[str, str]]:
    """deno when installed, else node (yt-dlp enables only deno by default)."""
    for name in ("deno", "node"):
        if shutil.which(name):
            return {name: {}}
    return {}


def _apply_cookies(jar: http.cookiejar.CookieJar, cookie_header: str) -> None:
    for part in cookie_header.split("; "):
        name, _, value = part.partition("=")
        if not name:
            continue
        jar.set_cookie(
            http.cookiejar.Cookie(
                version=0,
                name=name,
                value=value,
                port=None,
                port_specified=False,
                domain=".youtube.com",
                domain_specified=True,
                domain_initial_dot=True,
                path="/",
                path_specified=True,
                secure=True,
                expires=None,
                discard=False,
                comment=None,
                comment_url=None,
                rest={},
            )
        )


def ytdlp_fetch(video_id: str, cookie_header: str | None) -> dict[str, Any]:
    """Blocking: the `info` dict of a video. Raises YoutubeFetchError."""
    import yt_dlp  # a heavy import, only needed here

    params: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "js_runtimes": _js_runtimes(),
        # yt-dlp's default client mix returns TVHTML5 URLs that YouTube rejects with 403
        # from datacenter IPs, and they shadow the working VisionOS ones (same itags).
        "extractor_args": {"youtube": {"player_client": ["visionos"]}},
    }
    try:
        with yt_dlp.YoutubeDL(params) as ydl:
            if cookie_header:
                _apply_cookies(ydl.cookiejar, cookie_header)
            info = ydl.extract_info(
                f"https://www.youtube.com/watch?v={video_id}", download=False
            )
    except yt_dlp.utils.YoutubeDLError as error:
        raise YoutubeFetchError(str(error)) from error
    if not isinstance(info, dict):
        raise YoutubeFetchError("no info")
    return info


class YoutubeExtractor:
    def __init__(
        self,
        client: httpx.AsyncClient,
        cookies: CookieStore,
        fetch: FetchInfo = ytdlp_fetch,
    ) -> None:
        self.client = client
        self.cookies = cookies
        self.fetch = fetch
        self._slots = asyncio.Semaphore(MAX_CONCURRENT_EXTRACTIONS)

    async def _info(self, video_id: str) -> dict[str, Any] | ExtractError:
        handle = self.cookies.get("youtube")
        cookie = str(handle.cookie) if handle is not None else None
        # The slot is given back when the thread ends, not when we stop waiting: a
        # thread cannot be cancelled, so a timeout must not free room for a fifth one.
        await self._slots.acquire()
        job = asyncio.ensure_future(asyncio.to_thread(self.fetch, video_id, cookie))

        def finished(done: "asyncio.Future[dict[str, Any]]") -> None:
            self._slots.release()
            if not done.cancelled():
                done.exception()  # read it, so an unwaited failure is not logged

        job.add_done_callback(finished)
        try:
            return await asyncio.wait_for(
                asyncio.shield(job), timeout=EXTRACT_TIMEOUT_SECONDS
            )
        except YoutubeFetchError as error:
            return ExtractError(error_for_message(str(error)))
        except TimeoutError:
            return ExtractError(ErrorCode.FETCH_FAIL)

    def _subtitles(self, info: dict[str, Any], lang: str) -> tuple[str, str] | None:
        """A manual WebVTT track: (url, language). Automatic captions are skipped."""
        for language, tracks in (info.get("subtitles") or {}).items():
            if not str(language).startswith(lang) or not isinstance(tracks, list):
                continue
            track = next(
                (t for t in tracks if isinstance(t, dict) and t.get("ext") == "vtt"),
                None,
            )
            if track is not None and isinstance(track.get("url"), str):
                return track["url"], str(language)
        return None

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        video_id = params["id"][:VIDEO_ID_LENGTH]
        info = await self._info(video_id)
        if isinstance(info, ExtractError):
            return info

        if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
            return ExtractError(ErrorCode.CONTENT_VIDEO_LIVE)
        duration = info.get("duration")
        if isinstance(duration, int | float) and is_too_long(
            duration, options.duration_limit
        ):
            return ExtractError(ErrorCode.CONTENT_TOO_LONG)
        # "Video unavailable" stubs answer with another video's id
        if info.get("id") != video_id:
            return ExtractError(ErrorCode.FETCH_FAIL)

        formats = normalize_formats(info.get("formats") or [])
        wanted = options.youtube_format_ids
        if wanted is not None:
            formats = [fmt for fmt in formats if fmt.itag in wanted]
        # Audio-only requests use the vp9 family (opus), like cobalt.
        codec = "vp9" if options.is_audio_only else options.youtube_codec
        selection = choose(
            formats,
            quality=quality_number(options.quality),
            codec=codec,
            audio_only=options.is_audio_only,
            dub_lang=options.youtube_dub_lang,
        )
        if selection is None:
            return ExtractError(ErrorCode.YOUTUBE_NO_MATCHING_FORMAT)
        format_ids = (
            (selection.video.itag, selection.audio.itag)
            if selection.video is not None
            else (selection.audio.itag,)
        )
        if wanted is not None and format_ids != wanted:
            return ExtractError(ErrorCode.YOUTUBE_NO_MATCHING_FORMAT)
        if selection.audio.drm or (selection.video is not None and selection.video.drm):
            return ExtractError(ErrorCode.YOUTUBE_DRM)

        title = str(info.get("title") or "").strip()
        author = str(info.get("channel") or info.get("uploader") or "")
        author = author.replace("- Topic", "").strip()
        family = CODEC_FAMILIES[selection.codec]

        if options.is_audio_only:
            return ExtractResult(
                url=selection.audio.url,
                is_audio_only=True,
                best_audio=family.best_audio,
                youtube_format_ids=format_ids,
                filename=f"youtube_{video_id}",
                audio_filename=f"youtube_{video_id}_audio",
                metadata=FileMetadata(title=title),
                filename_attributes=FilenameAttributes(
                    service="youtube",
                    id=video_id,
                    title=title,
                    author=author or None,
                    youtube_dub_name=selection.dub_language,
                ),
            )

        video = selection.video
        assert video is not None  # a video-and-audio selection always has both
        subtitles: tuple[str, str] | None = None
        if options.subtitle_lang:
            subtitles = self._subtitles(info, options.subtitle_lang)

        extension = (
            family.container
            if options.youtube_container == "auto"
            else options.youtube_container
        )
        return ExtractResult(
            url=video.url,
            audio_url=selection.audio.url,
            subtitles_url=subtitles[0] if subtitles else None,
            youtube_format_ids=format_ids,
            filename=f"youtube_{video_id}.{extension}",
            audio_filename=f"youtube_{video_id}_audio",
            metadata=FileMetadata(
                title=title, sublanguage=subtitles[1] if subtitles else None
            ),
            filename_attributes=FilenameAttributes(
                service="youtube",
                id=video_id,
                title=title,
                author=author or None,
                resolution=f"{video.width}x{video.height}",
                quality_label=f"{normalize_quality(video.width, video.height)}p",
                extension=extension,
                youtube_format=selection.codec,
                youtube_dub_name=selection.dub_language,
            ),
        )
