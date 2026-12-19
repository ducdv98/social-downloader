import json
from typing import Any

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from support import run_extractor

from social_downloader.api.app import app
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult, MediaItem
from social_downloader.extractors.snapchat import (
    SHORT_URL,
    SPOTLIGHT_URL,
    STORY_URL,
    SnapchatExtractor,
)

VIDEO = "https://cf-st.sc-cdn.net/d/v.mp4"


def _spotlight_page(href: str = VIDEO) -> str:
    link = f'<link data-react-helmet="true" rel="preload" href="{href}" as="video"/>'
    return f"<head>{link}</head>"


def _snap(
    snap_id: str,
    kind: int,
    url: str,
    preview: str | None = None,
    *,
    timestamp: int | str | None = None,
) -> dict[str, Any]:
    urls: dict[str, Any] = {"mediaUrl": url}
    if preview:
        urls["mediaPreviewUrl"] = {"value": preview}
    snap = {"snapId": {"value": snap_id}, "snapMediaType": kind, "snapUrls": urls}
    if timestamp is not None:
        snap["timestampInSec"] = {"value": timestamp}
    return snap


def _story_page(
    *, wanted: str | None, snaps: list[dict[str, Any]], highlights: bool = True
) -> str:
    props: dict[str, Any] = {"story": {"snapList": snaps}}
    if highlights:
        props["curatedHighlights"] = [{"snapList": snaps}]
    data = {
        "query": {"profileParams": ["bob", wanted] if wanted else ["bob"]},
        "props": {"pageProps": props},
    }
    script = (
        '<script id="__NEXT_DATA__" type="application/json">'
        f"{json.dumps(data)}</script>"
    )
    return f"<body>{script}</body></html>"


def test_spotlight_is_a_video() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(SPOTLIGHT_URL.format(id="S1")).mock(
            return_value=httpx.Response(200, text=_spotlight_page())
        )
        result = run_extractor(SnapchatExtractor, {"spotlightId": "S1"})
    assert result == ExtractResult(
        url=VIDEO, filename="snapchat_S1.mp4", audio_filename="snapchat_S1_audio"
    )


def test_spotlight_from_another_host_is_refused() -> None:
    with respx.mock() as router:
        router.get(SPOTLIGHT_URL.format(id="S1")).mock(
            return_value=httpx.Response(
                200, text=_spotlight_page("https://evil.example/v.mp4")
            )
        )
        result = run_extractor(SnapchatExtractor, {"spotlightId": "S1"})
    assert result == ExtractError(ErrorCode.FETCH_FAIL)


def test_single_story_snap_video_and_photo() -> None:
    snaps = [_snap("a", 0, "https://cf-st.sc-cdn.net/p.jpg"), _snap("b", 1, VIDEO)]
    url = STORY_URL.format(username="bob") + "/b"
    with respx.mock(assert_all_called=True) as router:
        router.get(url).mock(
            return_value=httpx.Response(200, text=_story_page(wanted="b", snaps=snaps))
        )
        video = run_extractor(SnapchatExtractor, {"username": "bob", "storyId": "b"})
    assert isinstance(video, ExtractResult)
    assert video.url == VIDEO
    assert video.filename == "snapchat_b.mp4"
    assert not video.is_photo

    url = STORY_URL.format(username="bob") + "/a"
    with respx.mock(assert_all_called=True) as router:
        router.get(url).mock(
            return_value=httpx.Response(200, text=_story_page(wanted="a", snaps=snaps))
        )
        photo = run_extractor(SnapchatExtractor, {"username": "bob", "storyId": "a"})
    assert isinstance(photo, ExtractResult)
    assert photo.is_photo
    assert photo.filename == "snapchat_a.jpg"


def test_profile_without_a_story_id_is_a_picker() -> None:
    snaps = [
        _snap("a", 0, "https://cf-st.sc-cdn.net/p.jpg"),
        _snap("b", 1, VIDEO, preview="https://cf-st.sc-cdn.net/prev.jpg"),
    ]
    with respx.mock(assert_all_called=True) as router:
        router.get(STORY_URL.format(username="bob")).mock(
            return_value=httpx.Response(200, text=_story_page(wanted=None, snaps=snaps))
        )
        result = run_extractor(SnapchatExtractor, {"username": "bob"})
    assert isinstance(result, ExtractResult)
    assert result.items == (
        MediaItem(
            "photo", "https://cf-st.sc-cdn.net/p.jpg", "https://cf-st.sc-cdn.net/p.jpg"
        ),
        MediaItem("video", VIDEO, "https://cf-st.sc-cdn.net/prev.jpg"),
    )


@pytest.mark.parametrize("always_proxy", [False, True])
def test_story_picker_tunnels_stream_the_photo_and_video_preview(
    always_proxy: bool,
) -> None:
    photo = "https://cf-st.sc-cdn.net/p.jpg"
    preview = "https://cf-st.sc-cdn.net/prev.jpg"
    snaps = [
        _snap(
            "a",
            0,
            photo,
            preview="https://cf-st.sc-cdn.net/small.jpg",
            timestamp=1700020000,
        ),
        _snap("b", 1, VIDEO, preview=preview, timestamp="1700010000"),
    ]
    url = STORY_URL.format(username="bob")
    with (
        TestClient(app, headers={"accept": "application/json"}) as client,
        respx.mock(assert_all_called=True) as router,
    ):
        router.get(url).respond(200, text=_story_page(wanted=None, snaps=snaps))
        router.get(photo).respond(200, content=b"full photo")
        router.get(preview).respond(200, content=b"video preview")
        if always_proxy:
            router.get(VIDEO).respond(200, content=b"full video")

        response = client.post("/", json={"url": url, "alwaysProxy": always_proxy})
        assert response.status_code == 200
        assert response.json()["status"] == "picker"
        expected = [
            (
                "photo",
                photo,
                b"full photo",
                b"full photo",
                "snapchat_bob_1700020000.jpg",
            ),
            (
                "video",
                VIDEO,
                b"full video",
                b"video preview",
                "snapchat_bob_1700010000.mp4",
            ),
        ]
        for item, (kind, media, full_bytes, thumb_bytes, filename) in zip(
            response.json()["picker"], expected, strict=True
        ):
            assert item["type"] == kind
            assert item["thumb"].startswith("http://testserver/tunnel?")
            thumbnail = client.get(item["thumb"])
            assert thumbnail.status_code == 200
            assert thumbnail.content == thumb_bytes

            if always_proxy:
                assert item["url"].startswith("http://testserver/tunnel?")
                download = client.get(item["url"])
                assert download.status_code == 200
                assert download.content == full_bytes
                assert filename in download.headers["content-disposition"]
            else:
                assert item["url"] == media


def test_short_link_is_resolved_first() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(SHORT_URL.format(short_link="abc")).mock(
            return_value=httpx.Response(
                302, headers={"location": "https://www.snapchat.com/spotlight/S9"}
            )
        )
        router.get(SPOTLIGHT_URL.format(id="S9")).mock(
            return_value=httpx.Response(200, text=_spotlight_page())
        )
        result = run_extractor(SnapchatExtractor, {"shortLink": "abc"})
    assert isinstance(result, ExtractResult)
    assert result.filename == "snapchat_S9.mp4"


def test_failures_are_fetch_fail() -> None:
    with respx.mock() as router:
        router.get(SPOTLIGHT_URL.format(id="S1")).mock(
            side_effect=httpx.ConnectError("x")
        )
        assert run_extractor(SnapchatExtractor, {"spotlightId": "S1"}) == ExtractError(
            ErrorCode.FETCH_FAIL
        )
    with respx.mock() as router:
        router.get(STORY_URL.format(username="bob")).mock(
            return_value=httpx.Response(200, text="<html>nothing</html>")
        )
        assert run_extractor(SnapchatExtractor, {"username": "bob"}) == ExtractError(
            ErrorCode.FETCH_FAIL
        )
