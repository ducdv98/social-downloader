from dataclasses import dataclass
from typing import Literal, assert_never

from social_downloader.domain.extractor import ExtractResult
from social_downloader.domain.options import (
    AudioBitrate,
    AudioFormat,
    DownloadMode,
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


type Plan = RedirectPlan | TunnelPlan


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
) -> Plan:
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
