from dataclasses import dataclass
from typing import Literal, assert_never

from social_downloader.domain.extractor import ExtractResult
from social_downloader.domain.options import (
    AudioBitrate,
    AudioFormat,
    DownloadMode,
    LocalProcessing,
    OutputAudioFormat,
)

type Action = Literal["photo", "gif", "audio", "mute", "hls", "video"]
type ProcessingType = Literal["proxy", "merge", "remux", "mute", "gif", "audio"]


@dataclass(frozen=True)
class AudioSettings:
    format: OutputAudioFormat
    bitrate: AudioBitrate
    copy: bool


@dataclass(frozen=True)
class RedirectPlan:
    url: str


@dataclass(frozen=True)
class TunnelPlan:
    processing: ProcessingType
    urls: tuple[str, ...]
    is_hls: bool = False
    audio: AudioSettings | None = None


@dataclass(frozen=True)
class LocalPlan:
    processing: ProcessingType
    urls: tuple[str, ...]
    audio: AudioSettings | None = None


@dataclass(frozen=True)
class DecideOptions:
    convert_gif: bool
    download_mode: DownloadMode
    audio_format: AudioFormat
    audio_bitrate: AudioBitrate
    always_proxy: bool
    local_processing: LocalProcessing


type Plan = RedirectPlan | TunnelPlan | LocalPlan

_EXTRA_PROCESSING: frozenset[ProcessingType] = frozenset(
    {"merge", "remux", "mute", "gif", "audio"}
)


def choose_action(
    result: ExtractResult, *, convert_gif: bool, download_mode: DownloadMode
) -> Action:
    if result.is_photo:
        return "photo"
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
) -> RedirectPlan | TunnelPlan:
    match action:
        case "photo":
            return TunnelPlan(processing="proxy", urls=(result.url,))
        case "gif":
            return TunnelPlan(processing="gif", urls=(result.url,))
        case "hls":
            if result.audio_url is not None:
                return TunnelPlan(
                    processing="merge", urls=(result.url, result.audio_url), is_hls=True
                )
            return TunnelPlan(processing="remux", urls=(result.url,), is_hls=True)
        case "mute":
            if result.audio_url is not None and not result.is_hls:
                return TunnelPlan(processing="proxy", urls=(result.url,))
            return TunnelPlan(
                processing="mute", urls=(result.url,), is_hls=result.is_hls
            )
        case "video":
            if result.audio_url is not None:
                return TunnelPlan(
                    processing="merge", urls=(result.url, result.audio_url)
                )
            if result.subtitles_url is not None or result.needs_remux:
                return TunnelPlan(processing="remux", urls=(result.url,))
            if result.needs_proxy:
                return TunnelPlan(processing="proxy", urls=(result.url,))
            return RedirectPlan(url=result.url)
        case "audio":
            source = result.audio_url if result.audio_url is not None else result.url
            processing: ProcessingType
            fmt: OutputAudioFormat
            copy: bool
            if audio_format == "best":
                if result.best_audio is not None:
                    processing, fmt, copy = "proxy", result.best_audio, False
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
                audio=AudioSettings(format=fmt, bitrate=audio_bitrate, copy=copy),
            )

        case _:
            assert_never(action)


def apply_overrides(
    plan: RedirectPlan | TunnelPlan,
    *,
    always_proxy: bool,
    local_processing: LocalProcessing,
) -> Plan:

    proxy = always_proxy or local_processing == "forced"
    if proxy and isinstance(plan, RedirectPlan):
        plan = TunnelPlan(processing="proxy", urls=(plan.url,))

    if isinstance(plan, RedirectPlan):
        return plan

    if plan.is_hls:
        return plan

    if local_processing == "forced" or (
        local_processing == "preferred" and plan.processing in _EXTRA_PROCESSING
    ):
        return LocalPlan(processing=plan.processing, urls=plan.urls, audio=plan.audio)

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
    )

    return apply_overrides(
        plan,
        always_proxy=options.always_proxy,
        local_processing=options.local_processing,
    )
