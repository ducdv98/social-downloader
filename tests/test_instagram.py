"""Instagram: every method of the chain, the fall-through order and the errors."""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from support import options

from social_downloader.api.app import app
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult, MediaItem
from social_downloader.extractors.instagram import (
    EMBED_URL,
    GQL_URL,
    HOME_URL,
    MEDIA_INFO_URL,
    OEMBED_URL,
    POST_URL,
    PROFILE_URL,
    ROUTES_URL,
    RULING_URL,
    STORY_URL,
    InstagramExtractor,
    extract_new_post,
    extract_old_post,
    has_data,
)
from social_downloader.infra.cookies import CookieStore

POST = {"postId": "Cabc123"}

MOBILE_VIDEO = {
    "video_versions": [
        {"url": "https://cdn.ig/small.mp4", "width": 320, "height": 240},
        {"url": "https://cdn.ig/big.mp4", "width": 1280, "height": 720},
    ],
    "image_versions2": {"candidates": [{"url": "https://cdn.ig/thumb.jpg"}]},
}
MOBILE_PHOTO = {"image_versions2": {"candidates": [{"url": "https://cdn.ig/p.jpg"}]}}
MOBILE_CAROUSEL = {
    "carousel_media": [
        {
            "image_versions2": {
                "candidates": [
                    {"url": "https://cdn.ig/1.jpg"},
                    {"url": "https://cdn.ig/1-small.jpg"},
                ]
            },
            "video_versions": [
                {"url": "https://cdn.ig/1-small.mp4", "width": 320, "height": 240},
                {"url": "https://cdn.ig/1.mp4", "width": 1280, "height": 720},
            ],
        },
        {"image_versions2": {"candidates": [{"url": "https://cdn.ig/2.jpg"}]}},
        {"no": "image_versions2"},
    ]
}


def _embed_page(gql_data: dict[str, Any] | None) -> str:
    context = json.dumps({"gql_data": gql_data})
    blob = json.dumps({"contextJSON": context})
    return f'<script>x("init",[],[{blob}]],"z")</script>'


class Site:
    """A scripted Instagram: which method answers and with what."""

    def __init__(self) -> None:
        self.media_id: str | None = "111"
        self.mobile: dict[str, Any] | None = None
        self.embed: dict[str, Any] | None = None
        self.gql: dict[str, Any] | None = None
        self.routes_text = ""
        self.ruling: dict[str, Any] = {}
        self.requests: list[httpx.Request] = []

    def names(self) -> list[str]:
        out: list[str] = []
        for r in self.requests:
            url = str(r.url)
            for name, prefix in (
                ("oembed", OEMBED_URL),
                ("mobile", MEDIA_INFO_URL.format(id="111")),
                ("embed", EMBED_URL.format(id="Cabc123")),
                ("gql", GQL_URL),
                ("routes", ROUTES_URL),
                ("ruling", RULING_URL),
            ):
                if url.startswith(prefix):
                    out.append(name)
        return out

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url.startswith(OEMBED_URL):
            return httpx.Response(
                200, json={"media_id": self.media_id} if self.media_id else {}
            )
        if url.startswith(MEDIA_INFO_URL.format(id="111")):
            items = [self.mobile] if self.mobile else []
            return httpx.Response(200, json={"items": items})
        if url.startswith(EMBED_URL.format(id="Cabc123")):
            return httpx.Response(
                200, text=_embed_page(self.embed) if self.embed else "x"
            )
        if url.startswith(POST_URL.format(id="Cabc123")):
            return httpx.Response(200, text="<html></html>")
        if url == GQL_URL:
            return httpx.Response(200, json={"data": self.gql})
        if url.startswith(ROUTES_URL):
            return httpx.Response(200, text=self.routes_text)
        if url.startswith(RULING_URL):
            return httpx.Response(200, json=self.ruling)
        return httpx.Response(404)


def _run(
    site: Site,
    params: dict[str, str] = POST,
    *,
    cookies: CookieStore | None = None,
    setup: Callable[[respx.MockRouter], None] | None = None,
) -> ExtractResult | ExtractError:
    async def scenario() -> ExtractResult | ExtractError:
        with respx.mock(assert_all_called=False) as router:
            if setup:  # routes added first win over the catch-all below
                setup(router)
            router.route().mock(side_effect=site.handler)
            async with httpx.AsyncClient() as client:
                return await InstagramExtractor(
                    client, cookies or CookieStore()
                ).extract(params, options())

    return asyncio.run(scenario())


# --- the pure shapes ---------------------------------------------------------------


def test_the_biggest_video_version_is_chosen() -> None:
    result = extract_new_post(MOBILE_VIDEO, "P")
    assert result is not None
    assert result.url == "https://cdn.ig/big.mp4"
    assert result.filename == "instagram_P.mp4"


def test_a_mobile_photo() -> None:
    result = extract_new_post(MOBILE_PHOTO, "P")
    assert result is not None
    assert result.is_photo is True
    assert result.filename == "instagram_P.jpg"


def test_a_mobile_carousel_mixes_videos_and_photos() -> None:
    result = extract_new_post(MOBILE_CAROUSEL, "P")
    assert result is not None
    assert result.items == (
        MediaItem(
            type="video", url="https://cdn.ig/1.mp4", thumb="https://cdn.ig/1.jpg"
        ),
        MediaItem(
            type="photo", url="https://cdn.ig/2.jpg", thumb="https://cdn.ig/2.jpg"
        ),
    )


def test_an_old_shape_sidecar_is_a_picker() -> None:
    data = {
        "gql_data": {
            "shortcode_media": {
                "edge_sidecar_to_children": {
                    "edges": [
                        {
                            "node": {
                                "display_url": "https://cdn.ig/a.jpg",
                                "is_video": False,
                            }
                        },
                        {
                            "node": {
                                "display_url": "https://cdn.ig/b.jpg",
                                "is_video": True,
                                "video_url": "https://cdn.ig/b.mp4",
                            }
                        },
                        {"node": {"is_video": True}},
                    ]
                }
            }
        }
    }
    result = extract_old_post(data, "P")
    assert result is not None
    assert [(i.type, i.url) for i in result.items] == [
        ("photo", "https://cdn.ig/a.jpg"),
        ("video", "https://cdn.ig/b.mp4"),
    ]


def test_an_old_shape_video_and_photo_for_both_key_names() -> None:
    for key in ("shortcode_media", "xdt_shortcode_media"):
        video = extract_old_post(
            {"gql_data": {key: {"video_url": "https://v/x.mp4"}}}, "P"
        )
        photo = extract_old_post(
            {"gql_data": {key: {"display_url": "https://v/x.jpg"}}}, "P"
        )
        assert video is not None and video.url == "https://v/x.mp4"
        assert photo is not None and photo.is_photo is True


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (None, False),
        ({}, False),
        ({"video_versions": []}, True),
        ({"gql_data": None}, False),
        ({"gql_data": {"xdt_shortcode_media": None}}, False),
        ({"gql_data": {"xdt_shortcode_media": {"a": 1}}}, True),
        ({"gql_data": {"shortcode_media": {"a": 1}}}, True),
    ],
)
def test_has_data(data: dict[str, Any] | None, expected: bool) -> None:
    assert has_data(data) is expected


# --- the chain ---------------------------------------------------------------------


def test_the_mobile_api_answers_first() -> None:
    site = Site()
    site.mobile = MOBILE_VIDEO
    result = _run(site)
    assert isinstance(result, ExtractResult)
    assert result.url == "https://cdn.ig/big.mp4"
    assert site.names() == ["oembed", "mobile"]  # nothing else is tried


def test_without_a_media_id_the_embed_page_is_next() -> None:
    site = Site()
    site.media_id = None
    site.embed = {"shortcode_media": {"video_url": "https://cdn.ig/e.mp4"}}
    result = _run(site)
    assert isinstance(result, ExtractResult)
    assert result.url == "https://cdn.ig/e.mp4"
    assert "mobile" not in site.names()
    assert "gql" not in site.names()


def test_an_empty_mobile_answer_falls_through_to_the_embed() -> None:
    site = Site()
    site.mobile = None
    site.embed = {"shortcode_media": {"display_url": "https://cdn.ig/e.jpg"}}
    result = _run(site)
    assert isinstance(result, ExtractResult)
    assert result.is_photo is True
    assert site.names()[:3] == ["oembed", "mobile", "embed"]


def test_graphql_is_the_last_method() -> None:
    site = Site()
    site.media_id = None
    site.gql = {"xdt_shortcode_media": {"video_url": "https://cdn.ig/g.mp4"}}
    result = _run(site)
    assert isinstance(result, ExtractResult)
    assert result.url == "https://cdn.ig/g.mp4"
    assert site.names() == ["oembed", "embed", "gql"]


def test_a_cookie_is_used_only_after_the_anonymous_try_fails(tmp_path: Path) -> None:
    path = tmp_path / "cookies.json"
    path.write_text(json.dumps({"instagram": ["sessionid=S; csrftoken=C"]}))
    site = Site()
    site.mobile = None

    def mobile_with_cookie(request: httpx.Request) -> httpx.Response:
        site.requests.append(request)
        if request.headers.get("cookie"):
            return httpx.Response(200, json={"items": [MOBILE_VIDEO]})
        return httpx.Response(200, json={"items": []})

    def setup(router: respx.MockRouter) -> None:
        router.get(url__startswith=MEDIA_INFO_URL.format(id="111")).mock(
            side_effect=mobile_with_cookie
        )

    result = _run(site, cookies=CookieStore.load(path), setup=setup)
    assert isinstance(result, ExtractResult)
    mobile = [r for r in site.requests if "media/111/info" in str(r.url)]
    assert [bool(r.headers.get("cookie")) for r in mobile] == [False, True]
    assert mobile[1].headers["cookie"] == "sessionid=S; csrftoken=C"


def test_the_bearer_token_is_tried_first_when_there_is_one(tmp_path: Path) -> None:
    path = tmp_path / "cookies.json"
    path.write_text(json.dumps({"instagram_bearer": ["token=BEARER"]}))
    site = Site()
    site.mobile = MOBILE_VIDEO
    result = _run(site, cookies=CookieStore.load(path))
    assert isinstance(result, ExtractResult)
    mobile = next(r for r in site.requests if "media/111/info" in str(r.url))
    assert mobile.headers["authorization"] == "Bearer BEARER"


@pytest.mark.parametrize("always_proxy", [False, True])
def test_a_carousel_comes_back_as_a_picker(always_proxy: bool) -> None:
    site = Site()
    site.mobile = MOBILE_CAROUSEL
    expected = [
        ("video", "https://cdn.ig/1.mp4", "https://cdn.ig/1.jpg"),
        ("photo", "https://cdn.ig/2.jpg", "https://cdn.ig/2.jpg"),
    ]
    with (
        TestClient(app, headers={"accept": "application/json"}) as client,
        respx.mock(assert_all_called=True) as router,
    ):
        router.get(url__startswith=OEMBED_URL).mock(side_effect=site.handler)
        router.get(url__startswith=MEDIA_INFO_URL.format(id="111")).mock(
            side_effect=site.handler
        )
        for _, _, image in expected:
            router.get(image).respond(
                200,
                content=image.encode(),
                headers={
                    "content-type": "image/jpeg",
                    "cross-origin-resource-policy": "same-origin",
                },
            )
        if always_proxy:
            video = expected[0][1]
            router.get(video).respond(200, content=video.encode())

        response = client.post(
            "/",
            json={
                "url": POST_URL.format(id="Cabc123"),
                "alwaysProxy": always_proxy,
            },
        )
        assert response.status_code == 200
        assert response.json()["status"] == "picker"
        for item, (kind, media, image) in zip(
            response.json()["picker"], expected, strict=True
        ):
            assert item["type"] == kind
            assert item["thumb"].startswith("http://testserver/tunnel?")
            thumbnail = client.get(item["thumb"])
            assert thumbnail.status_code == 200
            assert thumbnail.content == image.encode()
            assert thumbnail.headers["content-type"] == "image/jpeg"
            assert thumbnail.headers["cross-origin-resource-policy"] == "cross-origin"

            if always_proxy:
                assert item["url"].startswith("http://testserver/tunnel?")
                download = client.get(item["url"])
                assert download.status_code == 200
                assert download.content == media.encode()
            else:
                assert item["url"] == media


# --- when everything fails ---------------------------------------------------------


def test_a_private_post() -> None:
    site = Site()
    site.media_id = None
    site.routes_text = 'for (;;);{"tracePolicy":"polaris.privatePostPage"}'
    result = _run(site)
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.CONTENT_POST_PRIVATE


def test_an_age_restricted_post() -> None:
    site = Site()
    site.media_id = None
    site.routes_text = '"media_id": "5","media_owner_id": "6"'
    site.ruling = {"title": "Restricted video"}
    result = _run(site)
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.CONTENT_POST_AGE
    ruling = next(r for r in site.requests if str(r.url).startswith(RULING_URL))
    assert ruling.url.params["media_id"] == "5"
    assert ruling.url.params["owner_id"] == "6"


def test_a_post_that_is_just_gone() -> None:
    site = Site()
    site.media_id = None
    result = _run(site)
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_EMPTY


def test_data_that_holds_no_media_is_fetch_empty() -> None:
    site = Site()
    site.mobile = {"something": "else"}
    result = _run(site)
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_EMPTY


# --- share links and stories -------------------------------------------------------


def test_a_share_link_is_followed_to_the_post() -> None:
    site = Site()
    site.mobile = MOBILE_VIDEO

    def setup(router: respx.MockRouter) -> None:
        route = router.get("https://www.instagram.com/share/AbCdEf/")
        route.mock(
            return_value=httpx.Response(
                302, headers={"location": "https://www.instagram.com/reel/Cabc123/"}
            )
        )

    result = _run(site, {"shareId": "AbCdEf"}, setup=setup)
    assert isinstance(result, ExtractResult)
    assert result.url == "https://cdn.ig/big.mp4"


def test_a_share_link_that_does_not_redirect() -> None:
    def setup(router: respx.MockRouter) -> None:
        router.get("https://www.instagram.com/share/AbCdEf/").mock(
            return_value=httpx.Response(200, text="<html>")
        )

    result = _run(Site(), {"shareId": "AbCdEf"}, setup=setup)
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_EMPTY


STORY = {"username": "alice", "storyId": "999"}


def _story_setup(items: list[dict[str, Any]]) -> Callable[[respx.MockRouter], None]:
    def setup(router: respx.MockRouter) -> None:
        router.get(url__startswith=PROFILE_URL).mock(
            return_value=httpx.Response(200, json={"data": {"user": {"id": "42"}}})
        )
        router.get(HOME_URL).mock(
            return_value=httpx.Response(200, text='x"dtsg":{"token":"DTSG"}')
        )
        router.post(STORY_URL).mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "xdt_api__v1__feed__reels_media": {
                            "reels_media": [{"id": "42", "items": items}]
                        }
                    }
                },
            )
        )

    return setup


def _cookie_store(tmp_path: Path) -> CookieStore:
    path = tmp_path / "cookies.json"
    path.write_text(json.dumps({"instagram": ["sessionid=S; csrftoken=C"]}))
    return CookieStore.load(path)


def test_a_story_without_a_login_is_unsupported() -> None:
    result = _run(Site(), STORY)
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.LINK_UNSUPPORTED


def test_a_story_video(tmp_path: Path) -> None:
    result = _run(
        Site(),
        STORY,
        cookies=_cookie_store(tmp_path),
        setup=_story_setup([{"pk": "999", **MOBILE_VIDEO}]),
    )
    assert isinstance(result, ExtractResult)
    assert result.url == "https://cdn.ig/big.mp4"
    assert result.filename == "instagram_999.mp4"


def test_a_story_photo(tmp_path: Path) -> None:
    result = _run(
        Site(),
        STORY,
        cookies=_cookie_store(tmp_path),
        setup=_story_setup([{"pk": "999", **MOBILE_PHOTO}]),
    )
    assert isinstance(result, ExtractResult)
    assert result.is_photo is True


def test_a_story_that_is_not_in_the_reel(tmp_path: Path) -> None:
    result = _run(
        Site(),
        STORY,
        cookies=_cookie_store(tmp_path),
        setup=_story_setup([{"pk": "1", **MOBILE_PHOTO}]),
    )
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_EMPTY


def test_a_story_with_an_unknown_user(tmp_path: Path) -> None:
    def setup(router: respx.MockRouter) -> None:
        router.get(url__startswith=PROFILE_URL).mock(
            return_value=httpx.Response(200, json={"data": {"user": None}})
        )

    result = _run(Site(), STORY, cookies=_cookie_store(tmp_path), setup=setup)
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_EMPTY


def test_nothing_to_look_up_is_fetch_empty() -> None:
    result = _run(Site(), {"username": "alice"})
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_EMPTY
