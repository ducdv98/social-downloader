from dataclasses import dataclass, replace
from typing import Literal, assert_never

from social_downloader.domain.extractor import ExtractResult, MediaItem, MediaType
from social_downloader.domain.filename import (
    create_filename,
    gif_filename,
    mute_filename,
    split_extension,
)
from social_downloader.domain.options import (
    AudioBitrate,
    AudioFormat,
    DownloadMode,
    FilenameStyle,
    LocalProcessing,
    OutputAudioFormat,
)

type Action = Literal["photo", "gif", "audio", "mute", "hls", "video", "picker"]
type ProcessingType = Literal["proxy", "merge", "remux", "mute", "gif", "audio"]
type PickerProcessing = Literal["proxy", "gif"]


@dataclass(frozen=True)
class AudioSettings:
    format: OutputAudioFormat
    bitrate: AudioBitrate
    copy: bool


@dataclass(frozen=True)
class RedirectPlan:
    url: str
    filename: str


@dataclass(frozen=True)
class TunnelPlan:
    processing: ProcessingType
    urls: tuple[str, ...]
    filename: str
    is_hls: bool = False
    audio: AudioSettings | None = None
    subtitles_url: str | None = None


@dataclass(frozen=True)
class LocalPlan:
    processing: ProcessingType
    urls: tuple[str, ...]
    filename: str
    audio: AudioSettings | None = None
    subtitles_url: str | None = None


@dataclass(frozen=True)
class DecideOptions:
    convert_gif: bool
    download_mode: DownloadMode
    audio_format: AudioFormat
    audio_bitrate: AudioBitrate
    always_proxy: bool
    local_processing: LocalProcessing
    filename_style: FilenameStyle = "classic"


@dataclass(frozen=True)
class PickerEntry:
    type: MediaType
    url: str
    processing: PickerProcessing | None = None  # None means a direct link
    thumb: str | None = None  # a source URL; the resolver always proxies it
    filename: str | None = None  # names the item's tunnel and its thumbnail stem


@dataclass(frozen=True)
class PickerPlan:
    entries: tuple[PickerEntry, ...]
    audio: TunnelPlan | None = None


type Plan = RedirectPlan | TunnelPlan | LocalPlan | PickerPlan

_EXTRA_PROCESSING: frozenset[ProcessingType] = frozenset(
    {"merge", "remux", "mute", "gif", "audio"}
)


_PICKER_STEM_FALLBACK = "picker"


def _picker_entry(
    item: MediaItem, *, convert_gif: bool, stem: str, number: int
) -> PickerEntry:
    # cobalt: a photo's thumbnail is the photo itself (proxied); a video keeps
    # the thumbnail its extractor found, or none.
    thumb = item.thumb if item.thumb is not None or item.type != "photo" else item.url
    match item.type:
        case "photo":
            return PickerEntry(
                type="photo",
                url=item.url,
                thumb=thumb,
                filename=item.filename or f"{stem}_{number}.jpg",
            )
        case "video":
            return PickerEntry(
                type="video",
                url=item.url,
                thumb=thumb,
                filename=item.filename or f"{stem}_{number}.mp4",
            )
        case "gif":
            if convert_gif:
                return PickerEntry(
                    type="gif",
                    url=item.url,
                    processing="gif",
                    thumb=thumb,
                    filename=item.filename or f"{stem}_{number}.gif",
                )
            return PickerEntry(
                type="video",
                url=item.url,
                thumb=thumb,
                filename=item.filename or f"{stem}_{number}.mp4",
            )
        case _:
            assert_never(item.type)


def _file_name(
    result: ExtractResult, style: FilenameStyle, *, muted: bool = False
) -> str:
    attributes = result.filename_attributes
    if attributes is not None:
        return create_filename(
            attributes, style, is_audio_only=False, is_audio_muted=muted
        )
    return mute_filename(result.filename) if muted else result.filename


def _audio_name(result: ExtractResult, style: FilenameStyle) -> str:
    attributes = result.filename_attributes
    if attributes is not None:
        return create_filename(
            attributes, style, is_audio_only=True, is_audio_muted=False
        )
    return result.audio_filename


def _audio_plan(
    result: ExtractResult,
    *,
    audio_format: AudioFormat,
    audio_bitrate: AudioBitrate,
    filename_style: FilenameStyle,
) -> TunnelPlan:
    source = result.audio_url if result.audio_url is not None else result.url
    processing: ProcessingType
    fmt: OutputAudioFormat
    copy: bool
    if audio_format == "best":
        if result.best_audio is not None:
            fmt = result.best_audio
            if result.best_audio_mode == "proxy":
                processing, copy = "proxy", False
            else:
                processing, copy = "audio", result.best_audio_mode == "copy"
        else:
            processing, fmt, copy = "audio", "m4a", True
    else:
        processing, fmt, copy = "audio", audio_format, False

    if result.is_hls:
        processing = "audio"
        copy = False

    return TunnelPlan(
        processing=processing,
        urls=(source,),
        is_hls=result.is_hls,
        filename=f"{_audio_name(result, filename_style)}.{fmt}",
        audio=AudioSettings(format=fmt, bitrate=audio_bitrate, copy=copy),
    )


def choose_action(
    result: ExtractResult, *, convert_gif: bool, download_mode: DownloadMode
) -> Action:
    if result.is_photo:
        return "photo"
    if result.items:
        return "picker"
    if result.is_gif and convert_gif:
        return "gif"
    if result.is_audio_only:
        return "audio"
    if download_mode == "audio":
        return "audio"
    if download_mode == "mute":
        return "mute"
    if result.is_hls:
        return "hls"
    return "video"


def plan_action(
    result: ExtractResult,
    action: Action,
    *,
    audio_format: AudioFormat,
    audio_bitrate: AudioBitrate,
    convert_gif: bool,
    filename_style: FilenameStyle = "classic",
) -> RedirectPlan | TunnelPlan | PickerPlan:
    name = _file_name(result, filename_style)
    match action:
        case "photo":
            return TunnelPlan(processing="proxy", urls=(result.url,), filename=name)
        case "gif":
            return TunnelPlan(
                processing="gif",
                urls=(result.url,),
                filename=gif_filename(result.filename),
            )
        case "hls":
            if result.audio_url is not None:
                return TunnelPlan(
                    processing="merge",
                    urls=(result.url, result.audio_url),
                    is_hls=True,
                    filename=name,
                    subtitles_url=result.subtitles_url,
                )
            return TunnelPlan(
                processing="remux",
                urls=(result.url,),
                is_hls=True,
                filename=name,
                subtitles_url=result.subtitles_url,
            )
        case "mute":
            if result.audio_url is not None and not result.is_hls:
                return TunnelPlan(
                    processing="proxy",
                    urls=(result.url,),
                    filename=_file_name(result, filename_style, muted=True),
                )
            return TunnelPlan(
                processing="mute",
                urls=(result.url,),
                is_hls=result.is_hls,
                filename=_file_name(result, filename_style, muted=True),
                subtitles_url=result.subtitles_url,
            )
        case "video":
            if result.audio_url is not None:
                return TunnelPlan(
                    processing="merge",
                    urls=(result.url, result.audio_url),
                    filename=name,
                    subtitles_url=result.subtitles_url,
                )
            if result.subtitles_url is not None or result.needs_remux:
                return TunnelPlan(
                    processing="remux",
                    urls=(result.url,),
                    filename=name,
                    subtitles_url=result.subtitles_url,
                )
            if result.needs_proxy:
                return TunnelPlan(processing="proxy", urls=(result.url,), filename=name)
            return RedirectPlan(url=result.url, filename=name)
        case "audio":
            return _audio_plan(
                result,
                audio_format=audio_format,
                audio_bitrate=audio_bitrate,
                filename_style=filename_style,
            )
        case "picker":
            audio = (
                _audio_plan(
                    result,
                    audio_format=audio_format,
                    audio_bitrate=audio_bitrate,
                    filename_style=filename_style,
                )
                if result.is_audio_only
                else None
            )
            stem = split_extension(result.filename)[0] or _PICKER_STEM_FALLBACK
            return PickerPlan(
                entries=tuple(
                    _picker_entry(item, convert_gif=convert_gif, stem=stem, number=n)
                    for n, item in enumerate(result.items, start=1)
                ),
                audio=audio,
            )

        case _:
            assert_never(action)


def apply_overrides(
    plan: RedirectPlan | TunnelPlan | PickerPlan,
    *,
    always_proxy: bool,
    local_processing: LocalProcessing,
) -> Plan:
    if isinstance(plan, PickerPlan):
        if always_proxy:
            return replace(
                plan,
                entries=tuple(
                    replace(
                        entry,
                        processing="proxy"
                        if entry.processing is None
                        else entry.processing,
                    )
                    for entry in plan.entries
                ),
            )
        else:
            return plan

    proxy = always_proxy or local_processing == "forced"

    if proxy and isinstance(plan, RedirectPlan):
        plan = TunnelPlan(processing="proxy", urls=(plan.url,), filename=plan.filename)

    if isinstance(plan, RedirectPlan):
        return plan

    if plan.is_hls:
        return plan

    if local_processing == "forced" or (
        local_processing == "preferred" and plan.processing in _EXTRA_PROCESSING
    ):
        return LocalPlan(
            processing=plan.processing,
            urls=plan.urls,
            audio=plan.audio,
            filename=plan.filename,
            subtitles_url=plan.subtitles_url,
        )

    return plan


def decide(result: ExtractResult, options: DecideOptions) -> Plan:
    action = choose_action(
        result, convert_gif=options.convert_gif, download_mode=options.download_mode
    )

    plan = plan_action(
        result,
        action,
        audio_format=options.audio_format,
        audio_bitrate=options.audio_bitrate,
        convert_gif=options.convert_gif,
        filename_style=options.filename_style,
    )

    return apply_overrides(
        plan,
        always_proxy=options.always_proxy,
        local_processing=options.local_processing,
    )
