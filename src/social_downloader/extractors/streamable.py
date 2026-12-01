import httpx
from pydantic import BaseModel, Field, ValidationError

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import (
    ExtractOptions,
    ExtractResult,
    FileMetadata,
)

API_URL = "https://api.streamable.com/videos/{id}"


class _File(BaseModel):
    url: str
    width: int
    height: int


class _Files(BaseModel):
    mp4: _File | None = None
    mp4_mobile: _File | None = Field(alias="mp4-mobile", default=None)


class _Video(BaseModel):
    title: str | None = None
    files: _Files


class StreamableExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        video_id = params["id"]
        try:
            extract_url = API_URL.format(id=video_id)
            response = await self.client.get(extract_url)

            if response.status_code != 200:
                return ExtractError(ErrorCode.FETCH_EMPTY)

            response_data = response.json()

            video = _Video.model_validate(response_data)

        except ValidationError:
            return ExtractError(ErrorCode.FETCH_FAIL)
        except ValueError:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        except httpx.HTTPError:
            return ExtractError(ErrorCode.FETCH_EMPTY)

        best_file: _File | None = video.files.mp4_mobile

        if video.files.mp4 and (
            options.is_audio_only
            or options.quality == "max"
            or int(options.quality) >= 720
        ):
            best_file = video.files.mp4

        if not best_file:
            return ExtractError(ErrorCode.FETCH_FAIL)

        return ExtractResult(
            url=best_file.url,
            filename=f"streamable_{video_id}_{best_file.width}x{best_file.height}.mp4",
            audio_filename=f"streamable_{video_id}_audio",
            metadata=FileMetadata(title=video.title),
        )
