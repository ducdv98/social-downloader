from dataclasses import dataclass, field
from typing import Protocol

from social_downloader.domain.errors import ExtractError
from social_downloader.domain.options import VideoQuality


@dataclass(frozen=True)
class ExtractOptions:
    quality: VideoQuality
    is_audio_only: bool


@dataclass(frozen=True)
class FileMetadata:
    title: str | None = None


@dataclass(frozen=True)
class ExtractResult:
    url: str
    filename: str
    audio_filename: str
    metadata: FileMetadata = field(default_factory=FileMetadata)


class Extractor(Protocol):
    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError: ...
