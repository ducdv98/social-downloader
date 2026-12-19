"""The internal tunnel's pure parts: registry, playlist rewriting, Range parsing."""

import pytest

from social_downloader.domain.internal import (
    CHUNKED_SERVICES,
    INTERNAL_ID_RE,
    InternalRegistry,
    InternalStream,
    PlaylistRejected,
    is_chunked,
    is_hls_response,
    is_local_host,
    parse_range,
    rewrite_playlist,
)

BASE = "https://cdn.example/path/master.m3u8?token=1"


def _stream(url: str = "https://cdn.example/a.mp4") -> InternalStream:
    return InternalStream(url=url, service="tiktok")


# --- registry -------------------------------------------------------------------------


def _registry(*owners: str) -> InternalRegistry:
    registry = InternalRegistry()
    for owner in owners:
        registry.begin(owner)
    return registry


def _add(registry: InternalRegistry, owner: str) -> str:
    stream_id = registry.add(_stream(), owner)
    assert stream_id is not None
    return stream_id


def test_ids_have_the_length_the_route_checks() -> None:
    assert INTERNAL_ID_RE.fullmatch(_add(_registry("o1"), "o1"))


def test_ids_are_unique() -> None:
    registry = _registry("o1")
    assert len({_add(registry, "o1") for _ in range(50)}) == 50


def test_get_returns_the_stream_and_its_owner() -> None:
    registry = _registry("o1")
    stream = _stream()
    stream_id = registry.add(stream, "o1")
    assert stream_id is not None
    assert registry.get(stream_id) == (stream, "o1")
    assert registry.get("A" * 22) is None


def test_close_removes_only_that_owners_streams() -> None:
    registry = _registry("o1", "o2")
    first, second, other = (
        _add(registry, "o1"),
        _add(registry, "o1"),
        _add(registry, "o2"),
    )
    registry.close("o1")
    assert registry.get(first) is None
    assert registry.get(second) is None
    assert registry.get(other) is not None
    assert len(registry) == 1


def test_closing_an_unknown_owner_is_harmless() -> None:
    registry = InternalRegistry()
    registry.close("nobody")
    assert len(registry) == 0


def test_a_stream_for_an_owner_that_never_began_is_refused() -> None:
    assert InternalRegistry().add(_stream(), "o1") is None


def test_a_stream_for_an_owner_that_already_ended_is_refused() -> None:
    # An HLS playlist read in flight must not leave streams nobody will close.
    registry = _registry("o1")
    registry.close("o1")
    assert registry.add(_stream(), "o1") is None
    assert len(registry) == 0


# --- small checks ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("127.0.0.1", True),
        ("::1", True),
        ("10.0.0.5", False),
        ("203.0.113.9", False),
        ("localhost", False),  # the ASGI server reports an address, never a name
        (None, False),
    ],
)
def test_is_local_host(host: str | None, expected: bool) -> None:
    assert is_local_host(host) is expected


@pytest.mark.parametrize(
    ("service", "is_hls", "expected"),
    [
        ("youtube", False, True),
        ("vk", False, True),
        ("youtube", True, False),  # an HLS playlist is not one big file
        ("tiktok", False, False),
    ],
)
def test_is_chunked(service: str, is_hls: bool, expected: bool) -> None:
    assert is_chunked(service, is_hls=is_hls) is expected
    assert CHUNKED_SERVICES == {"youtube", "vk"}


@pytest.mark.parametrize(
    ("content_type", "url", "expected"),
    [
        ("application/vnd.apple.mpegurl", "https://x/a", True),
        ("application/x-mpegURL", "https://x/a", True),
        ("audio/mpegurl; charset=utf-8", "https://x/a", True),
        ("video/mp4", "https://x/a.mp4", False),
        (None, "https://x/a.mp4", False),
        ("application/octet-stream", "https://x/p/index.m3u8?sig=1", True),
        ("text/plain", "https://x/p/INDEX.M3U8", True),
    ],
)
def test_is_hls_response(content_type: str | None, url: str, expected: bool) -> None:
    assert is_hls_response(content_type, url) is expected


# --- playlist rewriting ---------------------------------------------------------------


def _rewrite(text: str, base: str = BASE) -> tuple[str, list[str]]:
    seen: list[str] = []

    def make_url(url: str) -> str:
        seen.append(url)
        return f"http://127.0.0.1:1/itunnel?id={len(seen)}"

    return rewrite_playlist(text, base, make_url), seen


def test_media_playlist_segments_become_internal() -> None:
    text = (
        "#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXTINF:4.0,\nseg0.ts\n"
        "#EXTINF:4.0,\nseg1.ts\n#EXT-X-ENDLIST\n"
    )
    out, seen = _rewrite(text)
    assert seen == [
        "https://cdn.example/path/seg0.ts",
        "https://cdn.example/path/seg1.ts",
    ]
    assert out.splitlines() == [
        "#EXTM3U",
        "#EXT-X-TARGETDURATION:4",
        "#EXTINF:4.0,",
        "http://127.0.0.1:1/itunnel?id=1",
        "#EXTINF:4.0,",
        "http://127.0.0.1:1/itunnel?id=2",
        "#EXT-X-ENDLIST",
    ]


def test_absolute_and_root_relative_uris_are_resolved() -> None:
    text = "#EXTINF:1,\nhttps://other.example/x.ts\n#EXTINF:1,\n/root/y.ts\n#EXTINF:1,\n../z.ts\n"
    _, seen = _rewrite(text)
    assert seen == [
        "https://other.example/x.ts",
        "https://cdn.example/root/y.ts",
        "https://cdn.example/z.ts",
    ]


def test_master_playlist_variants_and_renditions() -> None:
    text = (
        "#EXTM3U\n"
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="en",URI="audio/en.m3u8"\n'
        '#EXT-X-STREAM-INF:BANDWIDTH=1000,AUDIO="a"\n'
        "video/720.m3u8\n"
    )
    out, seen = _rewrite(text)
    assert seen == [
        "https://cdn.example/path/audio/en.m3u8",
        "https://cdn.example/path/video/720.m3u8",
    ]
    assert 'URI="http://127.0.0.1:1/itunnel?id=1"' in out
    assert 'GROUP-ID="a",NAME="en"' in out  # the other attributes are untouched
    assert "BANDWIDTH=1000" in out


def test_encrypted_segment_key_and_init_map_are_rewritten() -> None:
    text = (
        '#EXT-X-KEY:METHOD=AES-128,URI="key.bin",IV=0x01\n'
        '#EXT-X-MAP:URI="init.mp4",BYTERANGE="720@0"\n'
        "#EXTINF:4,\nseg0.m4s\n"
    )
    out, seen = _rewrite(text)
    assert seen == [
        "https://cdn.example/path/key.bin",
        "https://cdn.example/path/init.mp4",
        "https://cdn.example/path/seg0.m4s",
    ]
    assert "METHOD=AES-128" in out
    assert "IV=0x01" in out
    assert 'BYTERANGE="720@0"' in out


def test_inline_data_keys_are_left_alone() -> None:
    text = (
        '#EXT-X-KEY:METHOD=AES-128,URI="data:text/plain;base64,AAAA"\n'
        "#EXTINF:1,\ns.ts\n"
    )
    out, seen = _rewrite(text)
    assert seen == ["https://cdn.example/path/s.ts"]
    assert 'URI="data:text/plain;base64,AAAA"' in out


def test_every_http_uri_is_wrapped_even_one_on_localhost() -> None:
    # A playlist never contains one of our own URLs, so there is nothing to skip;
    # a CDN on 127.0.0.1 (as in the ffmpeg tests) must still go through the tunnel.
    _, seen = _rewrite("#EXTINF:1,\nhttp://127.0.0.1:5000/seg.ts\n")
    assert seen == ["http://127.0.0.1:5000/seg.ts"]


@pytest.mark.parametrize(
    "uri",
    [
        "file:///etc/passwd",
        "concat:file:///etc/passwd",
        "ftp://example.com/x",
    ],
)
def test_a_playlist_that_leaves_http_is_rejected(uri: str) -> None:
    with pytest.raises(PlaylistRejected):
        _rewrite(f"#EXTINF:1,\n{uri}\n")


def test_a_rejected_key_uri_is_rejected_too() -> None:
    with pytest.raises(PlaylistRejected):
        _rewrite('#EXT-X-KEY:METHOD=AES-128,URI="file:///etc/shadow"\n')


def test_blank_lines_and_comments_survive() -> None:
    out, seen = _rewrite("#EXTM3U\n\n# a comment\n#EXTINF:1,\ns.ts\n")
    assert seen == ["https://cdn.example/path/s.ts"]
    assert out.splitlines()[1] == ""
    assert "# a comment" in out


def test_windows_line_endings_are_handled() -> None:
    _, seen = _rewrite("#EXTM3U\r\n#EXTINF:1,\r\ns.ts\r\n")
    assert seen == ["https://cdn.example/path/s.ts"]


# --- Range parsing --------------------------------------------------------------------

# (header, size, expected)
RANGE_CASES = [
    pytest.param("bytes=0-9", 100, (0, 9), id="closed range"),
    pytest.param("bytes=10-", 100, (10, 99), id="open end"),
    pytest.param("bytes=90-500", 100, (90, 99), id="end clamped to the size"),
    pytest.param("bytes=-10", 100, (90, 99), id="suffix: the last 10 bytes"),
    pytest.param("bytes=-500", 100, (0, 99), id="suffix longer than the file"),
    pytest.param("BYTES=5-6", 100, (5, 6), id="case does not matter"),
    pytest.param(None, 100, None, id="no header"),
    pytest.param("bytes=100-", 100, None, id="start past the end"),
    pytest.param("bytes=5-2", 100, None, id="reversed"),
    pytest.param("bytes=-", 100, None, id="empty"),
    pytest.param("bytes=-0", 100, None, id="zero-length suffix"),
    pytest.param("items=0-5", 100, None, id="other unit"),
    pytest.param("bytes=0-1,5-6", 100, None, id="several ranges are not supported"),
    pytest.param("bytes=0-9", 0, None, id="empty file"),
]


@pytest.mark.parametrize(("header", "size", "expected"), RANGE_CASES)
def test_parse_range(
    header: str | None, size: int, expected: tuple[int, int] | None
) -> None:
    assert parse_range(header, size) == expected


def test_a_uri_inside_a_comment_or_another_attribute_is_not_rewritten() -> None:
    text = (
        '# a comment with URI="https://evil.example/x"\n'
        '#EXT-X-SESSION-DATA:DATA-ID="a",DATA-URI="https://x/y"\n'
        "#EXTINF:1,\ns.ts\n"
    )
    out, seen = _rewrite(text)
    assert seen == ["https://cdn.example/path/s.ts"]
    assert 'URI="https://evil.example/x"' in out
    assert 'DATA-URI="https://x/y"' in out
