"""Reading HLS master playlists (pure)."""

import pytest

from social_downloader.domain.hls import (
    HlsVariant,
    closest_to_height,
    parse_attributes,
    parse_master,
    quality_height,
)

BASE = "https://cdn.example/a/master.m3u8"

MASTER = """#EXTM3U
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="English",LANGUAGE="en",DEFAULT=YES,URI="audio/en.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360,CODECS="avc1.4d401e,mp4a.40.2",AUDIO="aud"
360/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=2500000,RESOLUTION=1280x720,CODECS="avc1.64001f,mp4a.40.2"
https://other.example/720.m3u8
"""


def test_attributes_keep_commas_inside_quotes() -> None:
    assert parse_attributes('BANDWIDTH=1,CODECS="a,b",NAME="x y"') == {
        "BANDWIDTH": "1",
        "CODECS": "a,b",
        "NAME": "x y",
    }


def test_variants_get_absolute_uris_and_sizes() -> None:
    master = parse_master(MASTER, BASE)
    assert [v.uri for v in master.variants] == [
        "https://cdn.example/a/360/index.m3u8",
        "https://other.example/720.m3u8",
    ]
    first, second = master.variants
    assert (first.width, first.height, first.bandwidth) == (640, 360, 800000)
    assert first.codecs == "avc1.4d401e,mp4a.40.2"
    assert first.audio_group == "aud"
    assert second.audio_group is None


def test_renditions() -> None:
    (rendition,) = parse_master(MASTER, BASE).renditions
    assert rendition.type == "AUDIO"
    assert rendition.group_id == "aud"
    assert rendition.language == "en"
    assert rendition.default is True
    assert rendition.uri == "https://cdn.example/a/audio/en.m3u8"


def test_a_media_playlist_has_no_variants() -> None:
    assert parse_master("#EXTM3U\n#EXTINF:4,\nseg.ts\n", BASE).variants == ()


def test_a_variant_without_a_resolution_keeps_none() -> None:
    master = parse_master("#EXT-X-STREAM-INF:BANDWIDTH=5\nv.m3u8\n", BASE)
    assert master.variants[0].height is None


def _v(height: int | None) -> HlsVariant:
    return HlsVariant(
        uri=f"https://x/{height}", bandwidth=1, width=height, height=height
    )


@pytest.mark.parametrize(
    ("heights", "wanted", "expected"),
    [
        ([360, 720, 1080], 720, 720),
        ([360, 720, 1080], 9000, 1080),  # "max"
        ([360, 720, 1080], 100, 360),
        ([360, 720, 1080], 900, 1080),  # 180 away from 720, 180 from 1080: a tie
        ([360, 1080], 720, 1080),  # a tie goes to the later one, like cobalt
        ([480], 1080, 480),
    ],
)
def test_closest_to_height(heights: list[int], wanted: int, expected: int) -> None:
    chosen = closest_to_height([_v(h) for h in heights], wanted)
    assert chosen is not None
    assert chosen.height == expected


def test_closest_skips_variants_without_a_size() -> None:
    chosen = closest_to_height([_v(None), _v(480)], 1080)
    assert chosen is not None
    assert chosen.height == 480
    assert closest_to_height([_v(None)], 1080) is None
    assert closest_to_height([], 1080) is None


@pytest.mark.parametrize(
    ("quality", "expected"),
    [("1080", 1080), ("144", 144), ("max", 9000), ("4320", 4320)],
)
def test_quality_height(quality: str, expected: int) -> None:
    assert quality_height(quality) == expected  # type: ignore[arg-type]
