import httpx
from pydantic import BaseModel, Field, ValidationError

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractOptions, ExtractResult
from social_downloader.infra.http import GENERIC_USER_AGENT

PAGE_URL = "https://www.tiktok.com/@i/video/{post_id}"

_DATA_START = '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
_DATA_END = "</script>"


class _Author(BaseModel):
    unique_id: str = Field(alias="uniqueId")


class _Video(BaseModel):
    play_addr: str = Field(alias="playAddr", default="")


class _ImagePost(BaseModel): ...


class _ItemStruct(BaseModel):
    author: _Author | None = None
    is_content_classified: bool = Field(alias="isContentClassified", default=False)
    video: _Video = Field(default_factory=_Video)
    image_post: _ImagePost | None = Field(alias="imagePost", default=None)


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


class TikTokExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        post_id = params.get("postId")
        if not post_id:
            return ExtractError(ErrorCode.FETCH_SHORT_LINK)

        try:
            response = await self.client.get(
                PAGE_URL.format(post_id=post_id),
                headers={"user-agent": GENERIC_USER_AGENT},
            )
        except httpx.HTTPError:
            return ExtractError(ErrorCode.FETCH_FAIL)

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
        if item.image_post is not None:
            return ExtractError(ErrorCode.FETCH_EMPTY)  # temporary
        if item.video.play_addr == "":
            return ExtractError(ErrorCode.FETCH_EMPTY)

        base = f"tiktok_{item.author.unique_id}_{post_id}"
        return ExtractResult(
            url=item.video.play_addr,
            filename=f"{base}.mp4",
            audio_filename=f"{base}_audio",
            needs_proxy=True,
        )
