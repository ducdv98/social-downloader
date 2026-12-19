import re
from dataclasses import dataclass
from typing import Final

from social_downloader.domain.options import FilenameStyle


def split_extension(filename: str) -> tuple[str, str]:
    name, dot, ext = filename.rpartition(".")
    if dot == "":
        return (filename, "")
    return (name, ext)


def gif_filename(filename: str) -> str:
    name, _ = split_extension(filename)
    return f"{name}.gif"


def mute_filename(filename: str) -> str:
    name, ext = split_extension(filename)
    if ext == "":
        return f"{name}_mute"
    return f"{name}_mute.{ext}"


# Characters Windows forbids in file names, mapped to full-width lookalikes
# (cobalt `processing/create-filename.js`).
_CHARACTER_MAP: Final = str.maketrans(
    {
        "<": "＜",
        ">": "＞",
        ":": "：",
        '"': "＂",
        "/": "／",
        "\\": "＼",
        "|": "｜",
        "?": "？",
        "*": "＊",
    }
)
_CONTROL_CHARACTERS: Final = re.compile(r"[\u0000-\u001f\u007f-\u009f]")


@dataclass(frozen=True)
class FilenameAttributes:
    service: str
    id: str
    title: str
    author: str | None = None
    resolution: str | None = None
    quality_label: str | None = None
    extension: str = "mp4"
    youtube_format: str | None = None  # the codec family: h264, vp9 or av1
    youtube_dub_name: str | None = None  # the language of a dubbed audio track


def sanitize_string(text: str) -> str:
    return _CONTROL_CHARACTERS.sub("", text).translate(_CHARACTER_MAP)


def create_filename(
    attributes: FilenameAttributes,
    style: FilenameStyle,
    *,
    is_audio_only: bool,
    is_audio_muted: bool,
) -> str:
    """Build a name the way cobalt's `createFilename` does.

    An audio-only name has no extension: the audio plan adds the format.
    """
    info_base = [attributes.service, attributes.id]
    classic_tags = list(info_base)
    basic_tags: list[str] = []

    title = sanitize_string(attributes.title)
    if attributes.author:
        title += f" - {sanitize_string(attributes.author)}"

    if attributes.resolution:
        classic_tags.append(attributes.resolution)
    if attributes.quality_label:
        basic_tags.append(attributes.quality_label)
    if attributes.youtube_format:
        classic_tags.append(attributes.youtube_format)
        basic_tags.append(attributes.youtube_format)
    if is_audio_muted:
        classic_tags.append("mute")
        basic_tags.append("mute")
    elif attributes.youtube_dub_name:
        classic_tags.append(attributes.youtube_dub_name)
        basic_tags.append(attributes.youtube_dub_name)

    match style:
        case "basic":
            if is_audio_only:
                return title
            name = f"{title} ({', '.join(basic_tags)})"
        case "pretty":
            if is_audio_only:
                return f"{title} ({info_base[0]})"
            name = f"{title} ({', '.join([*basic_tags, info_base[0]])})"
        case "nerdy":
            if is_audio_only:
                return f"{title} ({', '.join(info_base)})"
            name = f"{title} ({', '.join(basic_tags + info_base)})"
        case _:
            if is_audio_only:
                return f"{'_'.join(info_base)}_audio"
            name = "_".join(classic_tags)
    return f"{name}.{attributes.extension}"
