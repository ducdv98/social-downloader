"""Regressions found by the Phase 12 code review (see ADR 0040 to 0043)."""

import asyncio
import threading
from typing import Any

import httpx
import pytest
import respx
from support import options
from test_dailymotion import HLS, MASTER, _media
from test_instagram import MOBILE_PHOTO, Site, _embed_page

from social_downloader.api import observe
from social_downloader.api.tunnel import render
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult
from social_downloader.domain.youtube import error_for_message
from social_downloader.extractors import youtube as youtube_module
from social_downloader.extractors.bluesky import BlueskyExtractor
from social_downloader.extractors.dailymotion import DailymotionExtractor
from social_downloader.extractors.instagram import (
    EMBED_URL,
    OEMBED_URL,
    InstagramExtractor,
)
from social_downloader.extractors.soundcloud import _aac_bitrate_rank
from social_downloader.extractors.vimeo import VimeoExtractor
from social_downloader.extractors.youtube import YoutubeExtractor
from social_downloader.infra.cookies import CookieStore
from social_downloader.infra.ffmpeg import FfmpegSlots

# --- render: a cancelled request gives everything back ---


def test_cancelling_while_waiting_for_a_slot_still_cleans_up() -> None:
    async def scenario() -> tuple[int, bool]:
        slots = FfmpegSlots(1, wait_seconds=30)
        assert await slots.acquire()  # the only slot is taken
        calls: list[str] = []
        task = asyncio.create_task(
            render(
                ["-version"], "x.mp4", slots=slots, cleanup=lambda: calls.append("c")
            )
        )
        await asyncio.sleep(0.05)  # now waiting for the slot
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        slots.release()
        free = await slots.acquire()  # the slot count is still right
        return len(calls), free

    assert asyncio.run(scenario()) == (1, True)


# --- YouTube: the slot is held until the thread ends ---


def test_a_timed_out_extraction_keeps_its_slot_until_the_thread_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(youtube_module, "EXTRACT_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(youtube_module, "MAX_CONCURRENT_EXTRACTIONS", 1)
    release = threading.Event()

    def slow(video_id: str, cookie: str | None) -> dict[str, Any]:
        release.wait(5)
        return {}

    async def scenario() -> tuple[bool, bool]:
        async with httpx.AsyncClient() as client:
            extractor = YoutubeExtractor(client, CookieStore(), slow)
            first = await extractor.extract({"id": "jNQXAC9IVRw"}, options())
            assert isinstance(first, ExtractError)  # timed out
            busy = extractor._slots.locked()  # the thread is still running
            release.set()
            for _ in range(100):
                await asyncio.sleep(0.02)
                if not extractor._slots.locked():
                    break
            return busy, extractor._slots.locked()

    assert asyncio.run(scenario()) == (True, False)


def test_a_drm_message_maps_to_the_drm_error() -> None:
    assert error_for_message("This video is DRM protected") == ErrorCode.YOUTUBE_DRM


# --- Instagram: an unusable payload does not stop the chain ---


def test_a_mobile_item_without_media_falls_through_to_the_embed_page() -> None:
    site = Site()
    site.mobile = {"title": "no media in here"}
    site.embed = {"shortcode_media": {"display_url": "https://cdn.ig/e.jpg"}}

    async def scenario() -> ExtractResult | ExtractError:
        with respx.mock(assert_all_called=False) as router:
            router.route().mock(side_effect=site.handler)
            async with httpx.AsyncClient() as client:
                return await InstagramExtractor(client, CookieStore()).extract(
                    {"postId": "Cabc123"}, options()
                )

    result = asyncio.run(scenario())
    assert isinstance(result, ExtractResult)
    assert result.url == "https://cdn.ig/e.jpg"
    assert site.names()[:3] == ["oembed", "mobile", "embed"]


def test_a_carousel_item_without_image_candidates_does_not_crash() -> None:
    from social_downloader.extractors.instagram import extract_new_post

    data = {
        "carousel_media": [
            {"image_versions2": {"candidates": []}},
            {"image_versions2": {"candidates": [{"url": "https://cdn.ig/2.jpg"}]}},
        ]
    }
    result = extract_new_post(data, "P")
    assert result is not None
    assert [i.url for i in result.items] == ["https://cdn.ig/2.jpg"]


def test_the_unused_instagram_helpers_stay_importable() -> None:
    assert MOBILE_PHOTO and EMBED_URL and OEMBED_URL and callable(_embed_page)


# --- Vimeo: one malformed rendition does not hide the good ones ---


def test_a_malformed_vimeo_rendition_is_skipped() -> None:
    info = {
        "name": "n",
        "user": {"name": "u"},
        "files": [
            {"rendition": "unknownp", "link": "https://v/bad.mp4"},
            {
                "rendition": "720p",
                "link": "https://v/720.mp4",
                "width": 1280,
                "height": 720,
            },
            {"rendition": "hls", "link": "https://v/x.m3u8"},
        ],
    }

    async def scenario() -> ExtractResult | ExtractError:
        with respx.mock(assert_all_called=False) as router:
            router.post("https://api.vimeo.com/oauth/authorize/client").mock(
                return_value=httpx.Response(200, json={"access_token": "t"})
            )
            router.get(url__startswith="https://api.vimeo.com/videos/").mock(
                return_value=httpx.Response(200, json=info)
            )
            async with httpx.AsyncClient() as client:
                return await VimeoExtractor(client).extract({"id": "1"}, options())

    result = asyncio.run(scenario())
    assert isinstance(result, ExtractResult)
    assert result.url == "https://v/720.mp4"


# --- metrics: an unexpected outcome is folded ---


def test_an_unexpected_outcome_becomes_other() -> None:
    from prometheus_client import REGISTRY

    def count() -> float:
        return (
            REGISTRY.get_sample_value(
                "social_downloader_requests_total",
                {"service": "vimeo", "outcome": "other"},
            )
            or 0.0
        )

    before = count()
    observe.answer("vimeo", "https://evil.example/" + "x" * 50)
    assert count() == before + 1


# --- Dailymotion: subtitles of the chosen variant's group only ---

MASTER_TWO_GROUPS = """#EXTM3U
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="low",NAME="fr",LANGUAGE="fr",URI="low/fr.m3u8"
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="high",NAME="fr",LANGUAGE="fr",URI="high/fr.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=900000,RESOLUTION=640x360,CODECS="avc1.4d401e",SUBTITLES="low"
360.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=4000000,RESOLUTION=1920x1080,CODECS="avc1.640028",SUBTITLES="high"
1080.m3u8
"""


def test_dailymotion_takes_the_subtitles_of_the_selected_variant() -> None:
    from social_downloader.extractors.dailymotion import GRAPHQL_URL, TOKEN_URL

    async def scenario() -> ExtractResult | ExtractError:
        with respx.mock(assert_all_called=False) as router:
            router.post(TOKEN_URL).mock(
                return_value=httpx.Response(200, json={"access_token": f"h.{'e30'}.s"})
            )
            router.post(GRAPHQL_URL).mock(
                return_value=httpx.Response(200, json=_media())
            )
            router.get(HLS).mock(
                return_value=httpx.Response(200, text=MASTER_TWO_GROUPS)
            )
            async with httpx.AsyncClient() as client:
                return await DailymotionExtractor(client).extract(
                    {"id": "x8abcde"}, options(subtitle_lang="fr")
                )

    result = asyncio.run(scenario())
    assert isinstance(result, ExtractResult)
    assert result.subtitles_url == "https://cdn.dm.example/video/abc/high/fr.m3u8"
    assert MASTER  # the shared fixture stays in use


# --- Bluesky: a quote post with images ---


def test_a_quote_post_with_images_is_a_picker() -> None:
    from social_downloader.extractors.bluesky import API_URL

    embed = {
        "$type": "app.bsky.embed.recordWithMedia#view",
        "media": {
            "$type": "app.bsky.embed.images#view",
            "images": [
                {
                    "fullsize": "https://cdn.bsky/1.jpg",
                    "thumb": "https://cdn.bsky/1t.jpg",
                },
                {
                    "fullsize": "https://cdn.bsky/2.jpg",
                    "thumb": "https://cdn.bsky/2t.jpg",
                },
            ],
        },
    }

    async def scenario() -> ExtractResult | ExtractError:
        with respx.mock(assert_all_called=False) as router:
            router.get(url__startswith=API_URL).mock(
                return_value=httpx.Response(
                    200, json={"thread": {"post": {"embed": embed}}}
                )
            )
            async with httpx.AsyncClient() as client:
                return await BlueskyExtractor(client).extract(
                    {"user": "a.bsky.social", "post": "3k"}, options()
                )

    result = asyncio.run(scenario())
    assert isinstance(result, ExtractResult)
    assert len(result.items) == 2


# --- SoundCloud: the biggest aac preset wins whatever the order ---


def test_the_aac_rank_follows_the_bitrate_not_the_order() -> None:
    entries = [{"preset": "aac_96k"}, {"preset": "aac_160k"}, {"preset": "mp3_0_0"}]
    ranked = sorted(entries, key=_aac_bitrate_rank)
    assert ranked[-1]["preset"] == "aac_160k"
