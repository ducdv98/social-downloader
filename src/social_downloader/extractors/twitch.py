import json
from typing import Final
from urllib.parse import urlencode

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

GQL_URL: Final = "https://gql.twitch.tv/gql"
_HEADERS: Final = {"client-id": "kimne78kx3ncx6brgo4mv6wki5h1ko"}

_METADATA_QUERY: Final = """{
    clip(slug: "%s") {
        broadcaster {
            login
        }
        createdAt
        curator {
            login
        }
        durationSeconds
        id
        medium: thumbnailURL(width: 480, height: 272)
        title
        videoQualities {
            quality
            sourceURL
        }
    }
}"""
_TOKEN_HASH: Final = "36b89d2507fce29e5ca551df756d27c1cfe079e2609642b4390aa4c35796eb11"


class _Login(BaseModel):
    login: str


class _Quality(BaseModel):
    quality: str
    sourceURL: str  # noqa: N815


class _Clip(BaseModel):
    broadcaster: _Login | None = None
    curator: _Login | None = None
    durationSeconds: float = 0  # noqa: N815
    id: str
    title: str
    videoQualities: list[_Quality] | None = None  # noqa: N815


class _MetadataAnswer(BaseModel):
    class _Data(BaseModel):
        clip: _Clip | None = None

    data: _Data


class _Access(BaseModel):
    signature: str
    value: str


class _TokenAnswer(BaseModel):
    class _Data(BaseModel):
        class _ClipToken(BaseModel):
            playbackAccessToken: _Access  # noqa: N815

        clip: _ClipToken

    data: _Data


class TwitchExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def _post(self, body: object) -> object | None:
        try:
            response = await self.client.post(
                GQL_URL, headers=_HEADERS, content=json.dumps(body)
            )
            if response.status_code != 200:
                return None
            answer: object = response.json()
            return answer
        except (httpx.HTTPError, ValueError):
            return None

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        slug = params["clip"]
        raw_metadata = await self._post({"query": _METADATA_QUERY.replace("%s", slug)})
        if raw_metadata is None:
            return ExtractError(ErrorCode.FETCH_FAIL)
        try:
            clip = _MetadataAnswer.model_validate(raw_metadata).data.clip
        except ValidationError:
            return ExtractError(ErrorCode.FETCH_FAIL)
        if clip is None:
            return ExtractError(ErrorCode.FETCH_EMPTY)

        if is_too_long(clip.durationSeconds, options.duration_limit):
            return ExtractError(ErrorCode.CONTENT_TOO_LONG)
        if not clip.videoQualities or clip.broadcaster is None:
            return ExtractError(ErrorCode.FETCH_EMPTY)

        raw_token = await self._post(
            [
                {
                    "operationName": "VideoAccessToken_Clip",
                    "variables": {"slug": slug},
                    "extensions": {
                        "persistedQuery": {"version": 1, "sha256Hash": _TOKEN_HASH}
                    },
                }
            ]
        )
        if not isinstance(raw_token, list) or not raw_token:
            return ExtractError(ErrorCode.FETCH_FAIL)
        try:
            access = _TokenAnswer.model_validate(raw_token[0]).data.clip
        except ValidationError:
            return ExtractError(ErrorCode.FETCH_FAIL)

        formats = clip.videoQualities
        chosen = next((f for f in formats if f.quality == options.quality), formats[0])
        signed = urlencode(
            {
                "sig": access.playbackAccessToken.signature,
                "token": access.playbackAccessToken.value,
            }
        )
        title = clip.title.strip()
        author = clip.broadcaster.login
        if clip.curator:
            author += f", clipped by {clip.curator.login}"
        return ExtractResult(
            url=f"{chosen.sourceURL}?{signed}",
            filename=f"twitchclip_{clip.id}_{chosen.quality}p.mp4",
            audio_filename=f"twitchclip_{clip.id}_audio",
            metadata=FileMetadata(title=title),
            filename_attributes=FilenameAttributes(
                service="twitch",
                id=clip.id,
                title=title,
                author=author,
                quality_label=f"{chosen.quality}p",
            ),
        )
