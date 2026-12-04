from typing import Final

import httpx
from pydantic import BaseModel, Field, ValidationError

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import (
    ExtractOptions,
    ExtractResult,
    FileMetadata,
    MediaItem,
)
from social_downloader.domain.language import convert_language_code
from social_downloader.domain.options import OutputAudioFormat
from social_downloader.domain.url import extract, normalize_url
from social_downloader.infra.http import GENERIC_USER_AGENT

PAGE_URL = "https://www.tiktok.com/@i/video/{post_id}"
SHORT_URL = "https://vt.tiktok.com/{short_link}"

_DATA_START = '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
_DATA_END = "</script>"
_SHORT_LINK_USER_AGENT: Final = GENERIC_USER_AGENT.partition(" Chrome/1")[0]
_JPEG_MARKER: Final = ".jpeg?"

_MP3_MARKER: Final = "mime_type=audio_mpeg"


class _Author(BaseModel):
    unique_id: str = Field(alias="uniqueId")


class _PlayAddrInfo(BaseModel):
    url_list: list[str] = Field(alias="UrlList", default_factory=list)


class _BitrateInfo(BaseModel):
    codec_type: str = Field(alias="CodecType", default="")
    play_addr: _PlayAddrInfo = Field(alias="PlayAddr", default_factory=_PlayAddrInfo)


class _SubtitleInfo(BaseModel):
    language_code_name: str = Field(alias="LanguageCodeName", default="")
    format: str = Field(alias="Format", default="")
    url: str = Field(alias="Url", default="")


class _Video(BaseModel):
    play_addr: str = Field(alias="playAddr", default="")
    bitrate_info: list[_BitrateInfo] = Field(alias="bitrateInfo", default_factory=list)
    subtitle_infos: list[_SubtitleInfo] = Field(
        alias="subtitleInfos", default_factory=list
    )


class _Music(BaseModel):
    play_url: str = Field(alias="playUrl", default="")


class _ImageUrl(BaseModel):
    url_list: list[str] = Field(alias="urlList", default_factory=list)


class _Image(BaseModel):
    image_url: _ImageUrl = Field(alias="imageURL", default_factory=_ImageUrl)


class _ImagePost(BaseModel):
    images: list[_Image] = Field(default_factory=list)


class _ItemStruct(BaseModel):
    author: _Author | None = None
    is_content_classified: bool = Field(alias="isContentClassified", default=False)
    video: _Video = Field(default_factory=_Video)
    image_post: _ImagePost | None = Field(alias="imagePost", default=None)
    music: _Music = Field(default_factory=_Music)


class _ItemInfo(BaseModel):
    item_struct: _ItemStruct = Field(alias="itemStruct")


class _VideoDetail(BaseModel):
    status_msg: str = Field(alias="statusMsg", default="")
    item_info: _ItemInfo | None = Field(alias="itemInfo", default=None)


class _Scope(BaseModel):
    video_detail: _VideoDetail | None = Field(alias="webapp.video-detail", default=None)


class _UniversalData(BaseModel):
    default_scope: _Scope = Field(alias="__DEFAULT_SCOPE__")


def _embedded_json(html: str) -> str | None:
    _, found, rest = html.partition(_DATA_START)
    if found == "":
        return None

    data, found, _ = rest.partition(_DATA_END)
    if found == "":
        return None

    return data.strip()


def _cookies_header(cookies: httpx.Cookies) -> dict[str, str]:
    joined = "; ".join(f"{cookie.name}={cookie.value or ''}" for cookie in cookies.jar)
    if joined == "":
        return {}
    return {"cookie": joined}


def _post_id_from_location(location: str) -> str | None:
    found = extract(normalize_url(location))
    if isinstance(found, ExtractError):
        return None

    if found.service != "tiktok":
        return None
    return found.params.get("postId")


def _subtitle_url(video: _Video, lang_code: str) -> str | None:
    subtitle = next(
        (
            subtitle
            for subtitle in video.subtitle_infos
            if subtitle.language_code_name.startswith(lang_code)
            and subtitle.format == "webvtt"
        ),
        None,
    )
    if subtitle is None or subtitle.url == "":
        return None
    return subtitle.url


def _h265_url(video: _Video) -> str | None:
    h265 = next(
        (bitrate for bitrate in video.bitrate_info if "h265" in bitrate.codec_type),
        None,
    )
    if h265 is None or len(h265.play_addr.url_list) == 0:
        return None

    return h265.play_addr.url_list[0]


def _photo_items(image_post: _ImagePost) -> tuple[MediaItem, ...] | None:
    if not image_post.images:
        return None
    items: list[MediaItem] = []
    for image in image_post.images:
        url = next((u for u in image.image_url.url_list if _JPEG_MARKER in u), None)
        if url is None:
            return None
        items.append(MediaItem(type="photo", url=url)) if url is not None else ()
    return tuple(items)


class TikTokExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def _short_link_post_id(self, short_link: str) -> str | ExtractError:
        try:
            response = await self.client.get(
                SHORT_URL.format(short_link=short_link),
                headers={"user-agent": _SHORT_LINK_USER_AGENT},
                follow_redirects=False,
            )
        except httpx.HTTPError:
            return ExtractError(ErrorCode.FETCH_FAIL)

        location: str | None = response.headers.get("location")
        if not location:
            return ExtractError(ErrorCode.FETCH_SHORT_LINK)
        post_id = _post_id_from_location(location)
        if not post_id:
            return ExtractError(ErrorCode.FETCH_SHORT_LINK)
        return post_id

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        post_id = params.get("postId")
        if not post_id:
            short_link = params.get("shortLink")
            if not short_link:
                return ExtractError(ErrorCode.FETCH_SHORT_LINK)
            resolved = await self._short_link_post_id(short_link)
            if isinstance(resolved, ExtractError):
                return resolved

            post_id = resolved

        try:
            response = await self.client.get(
                PAGE_URL.format(post_id=post_id),
                headers={"user-agent": GENERIC_USER_AGENT},
            )
        except httpx.HTTPError:
            return ExtractError(ErrorCode.FETCH_FAIL)

        headers = _cookies_header(response.cookies)

        raw = _embedded_json(response.text)
        if not raw:
            return ExtractError(ErrorCode.FETCH_FAIL)

        try:
            data = _UniversalData.model_validate_json(raw)
        except ValidationError:
            return ExtractError(ErrorCode.FETCH_FAIL)

        detail = data.default_scope.video_detail
        if detail is None:
            return ExtractError(ErrorCode.FETCH_FAIL)

        if detail.status_msg != "":
            return ExtractError(ErrorCode.CONTENT_POST_UNAVAILABLE)
        if detail.item_info is None:
            return ExtractError(ErrorCode.FETCH_FAIL)
        item = detail.item_info.item_struct

        if item.is_content_classified:
            return ExtractError(ErrorCode.CONTENT_POST_AGE)

        if item.author is None:
            return ExtractError(ErrorCode.FETCH_EMPTY)

        base = f"tiktok_{item.author.unique_id}_{post_id}"

        play_addr = item.video.play_addr
        if options.allow_h265:
            play_addr = _h265_url(item.video) or play_addr

        if not options.is_audio_only and item.image_post is None:
            if play_addr == "":
                return ExtractError(ErrorCode.FETCH_EMPTY)

            subtitles_url = None
            metadata = FileMetadata()
            if options.subtitle_lang is not None:
                lang_code = convert_language_code(options.subtitle_lang)
                if lang_code is not None:
                    subtitles_url = _subtitle_url(item.video, lang_code)
                    if subtitles_url is not None:
                        metadata = FileMetadata(sublanguage=lang_code)

            return ExtractResult(
                url=play_addr,
                filename=f"{base}.mp4",
                audio_filename=f"{base}_audio",
                needs_proxy=True,
                headers=headers,
                subtitles_url=subtitles_url,
                metadata=metadata,
            )

        audio_url = play_addr
        audio_filename = f"{base}_audio"

        if options.full_audio or audio_url == "":
            audio_url = item.music.play_url
            audio_filename = f"{audio_filename}_original"

        best_audio: OutputAudioFormat | None = (
            "mp3" if _MP3_MARKER in audio_url else None
        )

        if item.image_post is not None and not options.is_audio_only:
            items = _photo_items(item.image_post)
            if items is None:
                return ExtractError(ErrorCode.FETCH_EMPTY)
            return ExtractResult(
                url=audio_url,
                filename="",
                audio_filename=audio_filename,
                is_audio_only=audio_url != "",
                best_audio=best_audio,
                headers=headers,
                items=items,
            )

        if audio_url == "":
            return ExtractError(ErrorCode.FETCH_EMPTY)

        return ExtractResult(
            url=audio_url,
            filename=f"{base}.mp4",
            audio_filename=audio_filename,
            is_audio_only=True,
            best_audio=best_audio,
            headers=headers,
        )
