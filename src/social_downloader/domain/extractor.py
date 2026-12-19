from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal, Protocol

from social_downloader.domain.duration import DEFAULT_DURATION_LIMIT_SECONDS
from social_downloader.domain.errors import ExtractError
from social_downloader.domain.filename import FilenameAttributes
from social_downloader.domain.options import OutputAudioFormat, VideoQuality


@dataclass(frozen=True)
class ExtractOptions:
    quality: VideoQuality
    is_audio_only: bool
    full_audio: bool
    allow_h265: bool
    subtitle_lang: str | None
    duration_limit: int = DEFAULT_DURATION_LIMIT_SECONDS


@dataclass(frozen=True)
class FileMetadata:
    title: str | None = None
    sublanguage: str | None = None


type MediaType = Literal["photo", "video", "gif"]


@dataclass(frozen=True)
class MediaItem:
    type: MediaType
    url: str
    thumb: str | None = None


@dataclass(frozen=True)
class ExtractResult:
    url: str
    filename: str
    audio_filename: str
    metadata: FileMetadata = field(default_factory=FileMetadata)
    is_photo: bool = False
    is_gif: bool = False
    is_hls: bool = False
    is_audio_only: bool = False
    audio_url: str | None = None
    subtitles_url: str | None = None
    needs_proxy: bool = False
    needs_remux: bool = False
    best_audio: OutputAudioFormat | None = None
    items: tuple[MediaItem, ...] = ()
    headers: Mapping[str, str] = field(default_factory=dict)
    filename_attributes: FilenameAttributes | None = None


class Extractor(Protocol):
    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError: ...
