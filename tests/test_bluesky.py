# ruff: noqa: E501
import asyncio
from typing import Any

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from support import options

from social_downloader.api.app import app
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult, MediaItem
from social_downloader.extractors.bluesky import API_URL, BlueskyExtractor

PARAMS = {"user": "alice.bsky.social", "post": "3kabc"}
PLAYLIST = "https://video.bsky.app/watch/did%3Aplc%3Aabc/bafy/playlist.m3u8"
MASTER_URL = "https://video.cdn.bsky.app/hls/did%3Aplc%3Aabc/bafy/playlist.m3u8"
MASTER = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=500000,RESOLUTION=480x270
360p/video.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1280x720
720p/video.m3u8
"""


def _thread(embed: dict[str, Any] | None) -> dict[str, Any]:
    post: dict[str, Any] = {}
    if embed is not None:
        post["embed"] = embed
    return {"thread": {"post": post}}


def _run(
    answer: httpx.Response, master: httpx.Response | None = None
) -> tuple[ExtractResult | ExtractError, list[httpx.Request]]:
    async def scenario() -> tuple[ExtractResult | ExtractError, list[httpx.Request]]:
        with respx.mock(assert_all_called=False) as router:
            router.get(url__startswith=API_URL).mock(return_value=answer)
            router.get(MASTER_URL).mock(
                return_value=master or httpx.Response(200, text=MASTER)
            )
            async with httpx.AsyncClient() as client:
                result = await BlueskyExtractor(client).extract(PARAMS, options())
            return result, [c.request for c in router.calls]

    return asyncio.run(scenario())


def _json(body: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json=body)


VIDEO = {"$type": "app.bsky.embed.video#view", "playlist": PLAYLIST}


def test_a_video_post_gives_the_best_hls_variant() -> None:
    result, requests = _run(_json(_thread(VIDEO)))
    assert isinstance(result, ExtractResult)
    assert result.is_hls is True
    assert (
        result.url
        == "https://video.cdn.bsky.app/hls/did%3Aplc%3Aabc/bafy/720p/video.m3u8"
    )
    assert result.filename == "bluesky_alice.bsky.social_3kabc.mp4"
    uri = requests[0].url.params["uri"]
    assert uri == "at://alice.bsky.social/app.bsky.feed.post/3kabc"


def test_a_video_on_another_host_is_refused() -> None:
    embed = {**VIDEO, "playlist": "https://evil.example/playlist.m3u8"}
    result, _ = _run(_json(_thread(embed)))
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_EMPTY


def test_a_failing_master_playlist_is_fetch_empty() -> None:
    result, _ = _run(_json(_thread(VIDEO)), httpx.Response(404))
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_EMPTY


def test_a_video_quoted_with_media_is_found() -> None:
    embed = {"$type": "app.bsky.embed.recordWithMedia#view", "media": VIDEO}
    result, _ = _run(_json(_thread(embed)))
    assert isinstance(result, ExtractResult)
    assert result.is_hls is True


IMAGE = {"fullsize": "https://cdn.bsky/1.jpg", "thumb": "https://cdn.bsky/1t.jpg"}
IMAGE2 = {"fullsize": "https://cdn.bsky/2.jpg", "thumb": "https://cdn.bsky/2t.jpg"}


def test_one_image_is_a_photo() -> None:
    result, _ = _run(
        _json(_thread({"$type": "app.bsky.embed.images#view", "images": [IMAGE]}))
    )
    assert isinstance(result, ExtractResult)
    assert result.is_photo is True
    assert result.url == "https://cdn.bsky/1.jpg"
    assert result.filename == "bluesky_alice.bsky.social_3kabc.jpg"


def test_several_images_are_a_picker() -> None:
    result, _ = _run(
        _json(
            _thread({"$type": "app.bsky.embed.images#view", "images": [IMAGE, IMAGE2]})
        )
    )
    assert isinstance(result, ExtractResult)
    assert result.items == (
        MediaItem(
            type="photo", url="https://cdn.bsky/1.jpg", thumb="https://cdn.bsky/1.jpg"
        ),
        MediaItem(
            type="photo", url="https://cdn.bsky/2.jpg", thumb="https://cdn.bsky/2.jpg"
        ),
    )


@pytest.mark.parametrize("always_proxy", [False, True])
def test_images_picker_tunnels_stream_full_size_images(always_proxy: bool) -> None:
    images = [IMAGE, IMAGE2]
    embed = {"$type": "app.bsky.embed.images#view", "images": images}
    with (
        TestClient(app, headers={"accept": "application/json"}) as client,
        respx.mock(assert_all_called=True) as router,
    ):
        router.get(url__startswith=API_URL).mock(return_value=_json(_thread(embed)))
        for image in images:
            url = image["fullsize"]
            router.get(url).respond(200, content=url.encode())

        response = client.post(
            "/",
            json={
                "url": "https://bsky.app/profile/alice.bsky.social/post/3kabc",
                "alwaysProxy": always_proxy,
            },
        )
        assert response.status_code == 200
        assert response.json()["status"] == "picker"
        for item, image in zip(response.json()["picker"], images, strict=True):
            assert item["type"] == "photo"
            url = image["fullsize"]
            tunnel_links = [item["thumb"]]
            if always_proxy:
                tunnel_links.append(item["url"])
            else:
                assert item["url"] == url
            for link in tunnel_links:
                assert link.startswith("http://testserver/tunnel?")
                download = client.get(link)
                assert download.status_code == 200
                assert download.content == url.encode()


def test_a_tenor_gif_is_a_photo_without_resize_parameters() -> None:
    embed = {
        "$type": "app.bsky.embed.external#view",
        "external": {"uri": "https://media.tenor.com/x/y.gif?hh=498&ww=498"},
    }
    result, _ = _run(_json(_thread(embed)))
    assert isinstance(result, ExtractResult)
    assert result.url == "https://media.tenor.com/x/y.gif"
    assert result.is_photo is True
    assert result.filename.endswith(".gif")


def test_a_gif_quoted_with_media() -> None:
    embed = {
        "$type": "app.bsky.embed.recordWithMedia#view",
        "media": {
            "$type": "app.bsky.embed.external#view",
            "external": {"uri": "https://media.tenor.com/x/y.gif"},
        },
    }
    result, _ = _run(_json(_thread(embed)))
    assert isinstance(result, ExtractResult)
    assert result.is_photo is True


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (_json(_thread(None)), ErrorCode.FETCH_EMPTY),
        (_json(_thread({"$type": "app.bsky.embed.record#view"})), ErrorCode.FETCH_EMPTY),
        (_json(_thread({"$type": "app.bsky.embed.images#view", "images": []})), ErrorCode.FETCH_EMPTY),
        (
            _json(
                _thread(
                    {
                        "$type": "app.bsky.embed.external#view",
                        "external": {"uri": "https://example.com/a.gif"},
                    }
                )
            ),
            ErrorCode.FETCH_EMPTY,
        ),
        (_json({"error": "NotFound"}), ErrorCode.CONTENT_POST_UNAVAILABLE),
        (_json({"error": "InternalServerError"}), ErrorCode.CONTENT_POST_UNAVAILABLE),
        (_json({"error": "Whatever"}), ErrorCode.CONTENT_POST_UNAVAILABLE),
        (_json({"error": "InvalidRequest"}), ErrorCode.LINK_UNSUPPORTED),
        (httpx.Response(200, text="not json"), ErrorCode.FETCH_EMPTY),
    ],
    ids=[
        "no embed", "a quoted record", "no images", "not a tenor gif", "not found",
        "server error", "unknown error", "invalid request", "not json",
    ],
)  # fmt: skip
def test_errors(answer: httpx.Response, code: ErrorCode) -> None:
    result, _ = _run(answer)
    assert isinstance(result, ExtractError)
    assert result.code == code
