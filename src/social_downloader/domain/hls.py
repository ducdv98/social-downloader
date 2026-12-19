"""Reading an HLS master playlist (pure, no I/O).

HLS is a video split into short segments, listed in a playlist (`.m3u8`). A *master*
playlist lists several versions of the same video (variants: other sizes, other
bitrates) and, optionally, separate audio or subtitle tracks (renditions). Extractors
choose one variant here; the internal tunnel later rewrites that variant's own
playlist (ADR 0040).
"""

import re
from dataclasses import dataclass
from typing import Final
from urllib.parse import urljoin

from social_downloader.domain.options import VideoQuality

DEFAULT_QUALITY_HEIGHT: Final = 9000  # cobalt: `Number(quality) || 9000`, for "max"

_ATTRIBUTE: Final = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')
_RESOLUTION: Final = re.compile(r"(\d+)x(\d+)")


@dataclass(frozen=True)
class HlsVariant:
    uri: str
    bandwidth: int
    width: int | None = None
    height: int | None = None
    codecs: str = ""
    audio_group: str | None = None
    subtitles_group: str | None = None


@dataclass(frozen=True)
class HlsRendition:
    type: str  # AUDIO, SUBTITLES, VIDEO or CLOSED-CAPTIONS
    group_id: str
    name: str
    language: str | None
    uri: str | None
    default: bool
    associated_language: str | None = None


@dataclass(frozen=True)
class HlsMaster:
    variants: tuple[HlsVariant, ...]
    renditions: tuple[HlsRendition, ...]


def parse_attributes(text: str) -> dict[str, str]:
    """`BANDWIDTH=1,CODECS="a,b"` as {"BANDWIDTH": "1", "CODECS": "a,b"}."""
    return {name: value.strip('"') for name, value in _ATTRIBUTE.findall(text)}


def _to_int(value: str | None) -> int:
    try:
        return int(value or "")
    except ValueError:
        return 0


def parse_master(text: str, base_url: str) -> HlsMaster:
    """The variants and renditions of a master playlist; URIs are made absolute.

    A media playlist (no `#EXT-X-STREAM-INF`) gives no variants.
    """
    variants: list[HlsVariant] = []
    renditions: list[HlsRendition] = []
    pending: dict[str, str] | None = None

    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#EXT-X-STREAM-INF:"):
            pending = parse_attributes(line.removeprefix("#EXT-X-STREAM-INF:"))
        elif line.startswith("#EXT-X-MEDIA:"):
            attrs = parse_attributes(line.removeprefix("#EXT-X-MEDIA:"))
            uri = attrs.get("URI")
            renditions.append(
                HlsRendition(
                    type=attrs.get("TYPE", ""),
                    group_id=attrs.get("GROUP-ID", ""),
                    name=attrs.get("NAME", ""),
                    language=attrs.get("LANGUAGE"),
                    uri=urljoin(base_url, uri) if uri else None,
                    default=attrs.get("DEFAULT") == "YES",
                    associated_language=attrs.get("ASSOC-LANGUAGE"),
                )
            )
        elif pending is not None and line and not line.startswith("#"):
            size = _RESOLUTION.fullmatch(pending.get("RESOLUTION", ""))
            variants.append(
                HlsVariant(
                    uri=urljoin(base_url, line),
                    bandwidth=_to_int(pending.get("BANDWIDTH")),
                    width=int(size.group(1)) if size else None,
                    height=int(size.group(2)) if size else None,
                    codecs=pending.get("CODECS", ""),
                    audio_group=pending.get("AUDIO"),
                    subtitles_group=pending.get("SUBTITLES"),
                )
            )
            pending = None
    return HlsMaster(tuple(variants), tuple(renditions))


def quality_height(quality: VideoQuality) -> int:
    """The height a quality option asks for ("max" asks for the biggest)."""
    return int(quality) if quality.isdigit() else DEFAULT_QUALITY_HEIGHT


def closest_to_height(variants: list[HlsVariant], height: int) -> HlsVariant | None:
    """The variant whose height is nearest to ``height`` (a tie goes to the later one).

    cobalt Rutube: `reduce((prev, next) => delta(prev) < delta(next) ? prev : next)`.
    Variants with no `RESOLUTION` can't be compared and are skipped.
    """
    best: HlsVariant | None = None
    for variant in variants:
        if variant.height is None:
            continue
        if best is None or best.height is None:
            best = variant
        elif abs(variant.height - height) <= abs(best.height - height):
            best = variant
    return best
