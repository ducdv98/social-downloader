"""The internal tunnel's pure parts: registry, HLS playlist rewriting, Range parsing.

No I/O here. ``infra/internal_tunnel.py`` serves these streams to ffmpeg (ADR 0040).
"""

import re
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Final
from urllib.parse import urljoin, urlsplit

INTERNAL_ID_BYTES: Final = 16  # token_urlsafe(16) is 22 characters
INTERNAL_ID_RE: Final = re.compile(r"[A-Za-z0-9_-]{22}")
LOCAL_HOSTS: Final = frozenset({"127.0.0.1", "::1"})

# cobalt `serviceNeedsChunks`: the CDNs that throttle or reject one long download.
CHUNKED_SERVICES: Final = frozenset({"youtube", "vk"})
CHUNK_SIZE: Final = 8_000_000  # cobalt: BigInt(8e6)

HLS_MIME_TYPES: Final = frozenset(
    {
        "application/vnd.apple.mpegurl",
        "audio/mpegurl",
        "audio/x-mpegurl",
        "application/x-mpegurl",
    }
)
HLS_SIGNATURE: Final = b"#EXTM3U"

# an attribute name starts after `:` or `,`, so `DATA-URI="..."` is not a URI
_URI_ATTRIBUTE: Final = re.compile(r'(?<=[:,])URI="([^"]*)"')
_RANGE: Final = re.compile(r"bytes=(\d*)-(\d*)")


@dataclass(frozen=True)
class InternalStream:
    url: str
    service: str
    headers: Mapping[str, str] = field(default_factory=dict)
    chunked: bool = False
    source_index: int | None = None


class OwnerClosed(Exception):
    """A stream was added for an outer tunnel that has already ended."""


class PlaylistRejected(ValueError):
    """A playlist that points at something other than http(s) or inline data."""


class InternalRegistry:
    """Streams that ffmpeg may read, grouped by the outer tunnel that owns them."""

    def __init__(self) -> None:
        self._streams: dict[str, tuple[InternalStream, str]] = {}
        self._owned: dict[str, set[str]] = {}
        self._active: set[str] = set()

    def __len__(self) -> int:
        return len(self._streams)

    def begin(self, owner: str) -> None:
        """An outer tunnel starts: only an active owner may get streams."""
        self._active.add(owner)

    def add(self, stream: InternalStream, owner: str) -> str | None:
        """Register a stream; None when the owner has ended (nothing would close it)."""
        if owner not in self._active:
            return None
        stream_id = secrets.token_urlsafe(INTERNAL_ID_BYTES)
        self._streams[stream_id] = (stream, owner)
        self._owned.setdefault(owner, set()).add(stream_id)
        return stream_id

    def streams(self) -> list[InternalStream]:
        return [stream for stream, _ in self._streams.values()]

    def get(self, stream_id: str) -> tuple[InternalStream, str] | None:
        return self._streams.get(stream_id)

    def close(self, owner: str) -> None:
        self._active.discard(owner)
        for stream_id in self._owned.pop(owner, set()):
            self._streams.pop(stream_id, None)


def is_local_host(host: str | None) -> bool:
    return host in LOCAL_HOSTS


def is_chunked(service: str, *, is_hls: bool) -> bool:
    return service in CHUNKED_SERVICES and not is_hls


def is_hls_response(content_type: str | None, url: str) -> bool:
    """Whether an upstream answer is a playlist (mime type, or a `.m3u8` path).

    cobalt only trusts the file name for Bluesky, whose CDN sends a wrong
    content-type. We trust it for every service: a path ending in `.m3u8` is a
    playlist whoever serves it.
    """
    mime = (content_type or "").split(";")[0].strip().lower()
    return mime in HLS_MIME_TYPES or urlsplit(url).path.lower().endswith(".m3u8")


def _rewrite_uri(uri: str, base_url: str, make_url: Callable[[str], str]) -> str:
    if uri.lower().startswith("data:"):
        return uri
    full = urljoin(base_url, uri)
    scheme = urlsplit(full).scheme
    if scheme not in ("http", "https"):
        raise PlaylistRejected(f"playlist points at a {scheme or 'relative'} URI")
    return make_url(full)


def rewrite_playlist(text: str, base_url: str, make_url: Callable[[str], str]) -> str:
    """Point every URI of an HLS playlist at our own server.

    Two kinds of lines carry a URI: a bare line (a segment or a variant playlist)
    and a tag with a `URI="..."` attribute (EXT-X-KEY, EXT-X-MAP, EXT-X-MEDIA, ...).
    Relative URIs are resolved against ``base_url`` (the playlist's own address).
    ``make_url`` registers one absolute URL and returns the internal URL for it.
    """
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            lines.append(raw)
        elif line.startswith("#EXT"):
            lines.append(
                _URI_ATTRIBUTE.sub(
                    lambda m: f'URI="{_rewrite_uri(m.group(1), base_url, make_url)}"',
                    line,
                )
            )
        elif line.startswith("#"):
            lines.append(raw)  # a comment
        else:
            lines.append(_rewrite_uri(line, base_url, make_url))
    return "\n".join(lines) + "\n"


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """`bytes=a-b`, `bytes=a-` or `bytes=-n` as inclusive (start, end) inside ``size``.

    None means "no usable range": the caller sends the whole file.
    """
    if header is None or size <= 0:
        return None
    match = _RANGE.fullmatch(header.strip().lower())
    if match is None:
        return None
    first, last = match.groups()
    if first == "" and last == "":
        return None
    if first == "":  # the last n bytes
        count = int(last)
        if count == 0:
            return None
        return max(size - count, 0), size - 1
    start = int(first)
    end = size - 1 if last == "" else min(int(last), size - 1)
    if start > end:
        return None
    return start, end
