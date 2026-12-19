from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal, Protocol

from social_downloader.domain.duration import DEFAULT_DURATION_LIMIT_SECONDS
from social_downloader.domain.errors import ExtractError
from social_downloader.domain.filename import FilenameAttributes
from social_downloader.domain.options import (
    AudioFormat,
    OutputAudioFormat,
    VideoQuality,
    YoutubeVideoCodec,
    YoutubeVideoContainer,
)


@dataclass(frozen=True)
class ExtractOptions:
    quality: VideoQuality
    is_audio_only: bool
    full_audio: bool
    allow_h265: bool
    subtitle_lang: str | None
    duration_limit: int = DEFAULT_DURATION_LIMIT_SECONDS
    audio_format: AudioFormat = "best"
    youtube_codec: YoutubeVideoCodec = "h264"
    youtube_container: YoutubeVideoContainer = "auto"
    youtube_dub_lang: str | None = None
    youtube_format_ids: tuple[str, ...] | None = None


@dataclass(frozen=True)
class FileMetadata:
    title: str | None = None
    sublanguage: str | None = None


type MediaType = Literal["photo", "video", "gif"]
# How the best audio of a service becomes a file: sent as it is (`proxy`), copied
# through ffmpeg into a container (`copy`, SoundCloud) or always re-encoded (`encode`,
# Vimeo). cobalt: the `soundcloud`, `vimeo` and `isHLS` branches of match-action.js.
type BestAudioMode = Literal["proxy", "copy", "encode"]


@dataclass(frozen=True)
class MediaItem:
    type: MediaType
    url: str
    thumb: str | None = None
    filename: str | None = None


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
    best_audio_mode: BestAudioMode = "proxy"
    items: tuple[MediaItem, ...] = ()
    headers: Mapping[str, str] = field(default_factory=dict)
    filename_attributes: FilenameAttributes | None = None
    youtube_format_ids: tuple[str, ...] | None = None


class Extractor(Protocol):
    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError: ...
