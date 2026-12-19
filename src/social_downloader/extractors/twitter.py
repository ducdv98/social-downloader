import math
from collections.abc import Mapping
from typing import Final, Literal, assert_never
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from pydantic import BaseModel, Field, ValidationError

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractOptions, ExtractResult, MediaItem
from social_downloader.infra.http import GENERIC_USER_AGENT

TOKEN_URL: Final = "https://api.x.com/1.1/guest/activate.json"
_BEARER: Final = (
    "Bearer AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH"
    "5E6I8xnZz4puTs%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA"
)
_COMMON_HEADERS: Final[Mapping[str, str]] = {
    "user-agent": GENERIC_USER_AGENT,
    "authorization": _BEARER,
    "x-twitter-client-language": "en",
    "x-twitter-active-user": "yes",
    "accept-language": "en",
}

_BASE36_DIGITS: Final = "0123456789abcdefghijklmnopqrstuvwxyz"
_PHOTO_SIZE: Final = "?name=4096x4096"

SYNDICATION_URL: Final = "https://cdn.syndication.twimg.com/tweet-result"


def _js_to_base36(value: float) -> str:
    """JavaScript's value.toString(36), V8's algorithm. Only for 0 <= value < 2**53.

    V8: DoubleToRadixCString in src/numbers/conversions.cc. It writes the
    shortest fraction digits that still identify the float.
    """
    integer = math.floor(value)
    fraction = value - integer
    # Half the gap to the next float: how precise `value` really is. Digits
    # smaller than this are noise. The max() keeps it above zero.
    delta = max(
        0.5 * (math.nextafter(value, math.inf) - value), math.nextafter(0.0, 1.0)
    )

    fraction_digits: list[int] = []
    while fraction >= delta:
        # Shift one base-36 digit to the left of the point; delta keeps the
        # same scale as fraction.
        fraction *= 36
        delta *= 36
        digit = int(fraction)
        fraction_digits.append(digit)
        fraction -= digit
        # Round half to even. V8 also carries over a "z" here, but that can't
        # happen: the same condition was already true one digit earlier.
        if (fraction > 0.5 or (fraction == 0.5 and digit % 2 == 1)) and (
            fraction + delta > 1
        ):
            fraction_digits[-1] += 1
            break

    integer_digits: list[int] = []
    while True:
        integer, remainder = divmod(integer, 36)
        integer_digits.append(remainder)
        if integer == 0:
            break
    integer_digits.reverse()

    text = "".join(_BASE36_DIGITS[d] for d in integer_digits)
    if fraction_digits:
        text += "." + "".join(_BASE36_DIGITS[d] for d in fraction_digits)
    return text


def _syndication_token(tweet_id: str) -> str:
    value = int(tweet_id) / 1e15 * math.pi
    return _js_to_base36(value).replace("0", "").replace(".", "")


class _GuestTokenResponse(BaseModel):
    guest_token: str = ""


class _Variant(BaseModel):
    content_type: str = ""
    url: str = ""
    bitrate: int | None = None  # the HLS variant has none


class _VideoInfo(BaseModel):
    variants: list[_Variant] = Field(default_factory=list)


class _Media(BaseModel):
    type: Literal["photo", "video", "animated_gif"]
    media_url_https: str = ""
    video_info: _VideoInfo | None = None  # photos have none


class _SyndicationTweet(BaseModel):
    media_details: list[_Media] | None = Field(alias="mediaDetails", default=None)


def _select(media: list[_Media], params: Mapping[str, str]) -> list[_Media]:
    raw = params.get("index", "")
    if raw.isascii() and raw.isdigit():
        index = int(raw) - 1
        if 0 <= index < len(media):
            return [media[index]]
    return media


def _strip_tag(url: str) -> str:
    parts = urlsplit(url)
    queries_list = [
        (k, v)
        for (k, v) in parse_qsl(parts.query, keep_blank_values=True)
        if k != "tag"
    ]
    return urlunsplit(parts._replace(query=urlencode(queries_list)))


def _best_mp4(variants: list[_Variant]) -> str | None:
    mp4s = [v for v in variants if v.content_type == "video/mp4"]
    if not mp4s:
        return None
    best = max(reversed(mp4s), key=lambda v: v.bitrate or 0)
    if best.url == "":
        return None
    return _strip_tag(best.url)


def _file_extension(url: str) -> str | None:
    pieces = urlsplit(url).path.split(".")
    return pieces[1] if len(pieces) > 1 and pieces[1] else None


def _media_item(item: _Media) -> MediaItem | None:
    match item.type:
        case "photo":
            return MediaItem(type="photo", url=item.media_url_https + _PHOTO_SIZE)
        case "video" | "animated_gif":
            url = _best_mp4(item.video_info.variants if item.video_info else [])
            if url is None:
                return None
            return MediaItem(
                type="gif" if item.type == "animated_gif" else "video",
                url=url,
                thumb=item.media_url_https,
            )
        case _:
            assert_never(item.type)


def _picker_result(tweet_id: str, media: list[_Media]) -> ExtractResult | ExtractError:
    items: list[MediaItem] = []
    for item in media:
        media_item = _media_item(item)
        if media_item is None:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        items.append(media_item)

    return ExtractResult(
        url="",
        filename=f"twitter_{tweet_id}",
        audio_filename=f"twitter_{tweet_id}_audio",
        items=tuple(items),
    )


def _media_result(tweet_id: str, item: _Media) -> ExtractResult | ExtractError:
    match item.type:
        case "photo":
            ext = _file_extension(item.media_url_https)
            if ext is None:
                return ExtractError(ErrorCode.FETCH_EMPTY)
            return ExtractResult(
                url=item.media_url_https + _PHOTO_SIZE,
                filename=f"twitter_{tweet_id}.{ext}",
                audio_filename=f"twitter_{tweet_id}_audio",
                is_photo=True,
            )
        case "video" | "animated_gif":
            url = _best_mp4(item.video_info.variants if item.video_info else [])
            if url is None:
                return ExtractError(ErrorCode.FETCH_EMPTY)
            return ExtractResult(
                url=url,
                filename=f"twitter_{tweet_id}.mp4",
                audio_filename=f"twitter_{tweet_id}_audio",
                is_gif=item.type == "animated_gif",
            )
        case _:
            assert_never(item.type)


class TwitterExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client
        self._guest_token: str | None = None

    async def _get_guest_token(self, *, force_reload: bool = False) -> str | None:
        if self._guest_token is not None and not force_reload:
            return self._guest_token

        try:
            response = await self.client.post(TOKEN_URL, headers=_COMMON_HEADERS)
        except httpx.HTTPError:
            return None

        if response.status_code != 200:
            return None

        try:
            parsed = _GuestTokenResponse.model_validate_json(response.content)
        except ValidationError:
            return None

        if parsed.guest_token == "":
            return None

        self._guest_token = parsed.guest_token
        return self._guest_token

    async def _syndication_media(self, tweet_id: str) -> list[_Media] | None:
        params: dict[str, str] = {
            "id": tweet_id,
            "token": _syndication_token(tweet_id),
        }

        try:
            response = await self.client.get(
                SYNDICATION_URL,
                headers={"User-Agent": GENERIC_USER_AGENT},
                params=params,
            )
        except httpx.HTTPError:
            return None

        try:
            parsed = _SyndicationTweet.model_validate_json(response.content)
        except ValidationError:
            return None

        return parsed.media_details

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        token = await self._get_guest_token()
        twitter_id = params["id"]
        if token is None:
            return ExtractError(ErrorCode.FETCH_FAIL)

        media = await self._syndication_media(twitter_id)
        if not media:
            return ExtractError(ErrorCode.FETCH_EMPTY)

        media = _select(media, params)
        if len(media) > 1:
            return _picker_result(twitter_id, media)

        return _media_result(twitter_id, media[0])
