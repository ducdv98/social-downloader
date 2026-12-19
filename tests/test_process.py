"""POST / end to end: real resolver, real client, real extractor, recorded answers.

Only Streamable's API is faked (respx, with the fixtures from
tests/fixtures/streamable/). Everything between the HTTP request and the socket
is the production code, wired by FastAPI's dependencies and lifespan.
"""

import json
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest import mock

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from social_downloader.api.app import app, get_extractors
from social_downloader.api.ratelimit import client_group
from social_downloader.domain.extractor import ExtractResult, FileMetadata
from social_downloader.domain.session import (
    SESSION_IPV6_PREFIX,
    generate_token,
    new_jti,
)

FIXTURES = Path(__file__).parent / "fixtures" / "streamable"
RECORDED: dict[str, Any] = json.loads((FIXTURES / "p9cln4.json").read_text())
NOT_FOUND_BODY = (FIXTURES / "XXXXXX.txt").read_text()
FILES: dict[str, Any] = RECORDED["files"]

JSON = {"accept": "application/json", "content-type": "application/json"}
LINK = "https://streamable.com/p9cln4"
API = "https://api.streamable.com/videos/p9cln4"


@pytest.fixture
def client() -> Iterator[TestClient]:
    # `with` runs the lifespan, so the real shared httpx client exists.
    assert app.dependency_overrides == {}  # the real resolver, not a fake
    with TestClient(app) as c:
        yield c


def _post(client: TestClient, **fields: object) -> httpx.Response:
    body = {"url": LINK, **fields}
    # TestClient.post is typed loosely; name the type so mypy keeps checking.
    response: httpx.Response = client.post(
        "/", content=json.dumps(body).encode(), headers=JSON
    )
    return response


def _error(code: str, context: dict[str, str] | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": f"error.api.{code}"}
    if context is not None:
        error["context"] = context
    return {"status": "error", "error": error}


# --- Redirects ---------------------------------------------------------------------

# (request options, file key, size)
REDIRECT_CASES = [
    pytest.param({}, "mp4", "1157x720", id="defaults (1080)"),
    pytest.param({"videoQuality": "max"}, "mp4", "1157x720", id="max"),
    pytest.param({"videoQuality": "480"}, "mp4-mobile", "579x360", id="480"),
    pytest.param({"downloadMode": "auto"}, "mp4", "1157x720", id="auto, explicit"),
    pytest.param(
        {"localProcessing": "preferred"},
        "mp4",
        "1157x720",
        id="preferred keeps the redirect",
    ),
]


@pytest.mark.parametrize(("options", "key", "size"), REDIRECT_CASES)
def test_redirect(
    client: TestClient, options: dict[str, str], key: str, size: str
) -> None:
    with respx.mock(assert_all_called=True) as router:
        route = router.get(API).mock(return_value=httpx.Response(200, json=RECORDED))
        response = _post(client, **options)
    assert route.call_count == 1
    assert response.status_code == 200
    assert response.json() == {
        "status": "redirect",
        "url": FILES[key]["url"],
        "filename": f"streamable_p9cln4_{size}.mp4",
    }


def test_embed_link_routes_to_the_same_api() -> None:
    with TestClient(app) as c, respx.mock(assert_all_called=True) as router:
        api = "https://api.streamable.com/videos/rsmo56"
        router.get(api).mock(return_value=httpx.Response(200, json=RECORDED))
        response = _post(c, url="https://streamable.com/e/rsmo56")
    assert response.status_code == 200
    assert response.json()["filename"] == "streamable_rsmo56_1157x720.mp4"


# --- Errors from the extractor -------------------------------------------------------


def test_not_found_gives_fetch_empty(client: TestClient) -> None:
    api = "https://api.streamable.com/videos/XXXXXX"
    with respx.mock(assert_all_called=True) as router:
        router.get(api).mock(return_value=httpx.Response(404, text=NOT_FOUND_BODY))
        response = _post(client, url="https://streamable.com/XXXXXX")
    assert response.status_code == 400
    assert response.json() == _error("fetch.empty")


def test_no_usable_file_gives_fetch_fail_with_service(client: TestClient) -> None:
    empty = {**RECORDED, "files": {}}
    with respx.mock(assert_all_called=True) as router:
        router.get(API).mock(return_value=httpx.Response(200, json=empty))
        response = _post(client)
    assert response.status_code == 400
    assert response.json() == _error("fetch.fail", {"service": "streamable"})


def test_service_without_extractor(client: TestClient) -> None:
    # Every service has an extractor now, so the registry is emptied for this test:
    # the link routes (Phase 1) but nothing can answer it.
    # respx with no routes: any request to the internet would fail the test.
    app.dependency_overrides[get_extractors] = lambda: {}
    try:
        with respx.mock:
            response = _post(client, url="https://youtube.com/watch?v=dQw4w9WgXcQ")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 400
    assert response.json() == _error("service.unsupported")


# --- Local-processing responses (ADR 0046) ------------------------------------------

# An explicit forced mode can yield a local proxy plan outside the response schema.
TUNNEL_CASES = [
    pytest.param({"localProcessing": "forced"}, id="localProcessing forced"),
]


@pytest.mark.parametrize("options", TUNNEL_CASES)
def test_tunnel_plan_is_rejected(
    client: TestClient, options: dict[str, object]
) -> None:
    # ADR 0005 amendment: the check runs on the plan, after extraction.
    with respx.mock(assert_all_called=False) as router:
        route = router.get(API).mock(return_value=httpx.Response(200, json=RECORDED))
        response = _post(client, **options)
    assert response.status_code == 400
    assert response.json() == _error("service.tunnel_unsupported")
    assert route.called  # the extractor ran, then decide picked a tunnel


@pytest.mark.parametrize(
    ("gate", "auth", "mode", "local", "status"),
    [
        ("always", "none", "mute", "disabled", "local-processing"),
        ("always", "none", "auto", "disabled", "redirect"),
        ("session", "none", "mute", "disabled", "tunnel"),
        ("session", "key", "mute", "disabled", "tunnel"),
        ("session", "session", "mute", "disabled", "local-processing"),
        ("never", "session", "mute", "disabled", "tunnel"),
        ("never", "none", "mute", "preferred", "local-processing"),
        ("always", "none", "auto", "forced", "error"),
    ],
)
def test_force_local_processing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    gate: str,
    auth: str,
    mode: str,
    local: str,
    status: str,
) -> None:
    peer = "203.0.113.7"
    headers = dict(JSON)
    monkeypatch.setenv("FORCE_LOCAL_PROCESSING", gate)
    if auth == "session":
        secret = "0123456789abcdef-test-secret"
        monkeypatch.setenv("JWT_SECRET", secret)
        monkeypatch.setenv("TURNSTILE_SITEKEY", "test-sitekey")
        monkeypatch.setenv("TURNSTILE_SECRET", "test-secret")
        token = generate_token(
            client_group(peer, ipv6_prefix=SESSION_IPV6_PREFIX),
            secret=secret.encode(),
            now=int(time.time()),
            lifetime=120,
            jti=new_jti(),
        ).token
        headers["authorization"] = f"Bearer {token}"
    elif auth == "key":
        key = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        keys_file = tmp_path / "keys.json"
        keys_file.write_text(json.dumps({key: {}}), encoding="utf-8")
        monkeypatch.setenv("API_KEY_URL", keys_file.as_uri())
        headers["authorization"] = f"Api-Key {key}"

    with TestClient(app, client=(peer, 50000)) as c, respx.mock as router:
        router.get(API).respond(200, json=RECORDED)
        response = c.post(
            "/",
            json={"url": LINK, "downloadMode": mode, "localProcessing": local},
            headers=headers,
        )
        assert response.status_code == (400 if status == "error" else 200)
        body = response.json()
        assert body["status"] == status
        if status == "local-processing":
            assert len(body["tunnel"]) == 1
            assert body == {
                "status": "local-processing",
                "type": "mute",
                "service": "streamable",
                "tunnel": body["tunnel"],
                "output": {
                    "type": "video/mp4",
                    "filename": "streamable_p9cln4_1157x720_mute.mp4",
                    "metadata": {"title": RECORDED["title"]},
                },
            }
            router.get(FILES["mp4"]["url"]).respond(200, content=b"original media")
            stream = c.get(body["tunnel"][0])
            assert stream.status_code == 200
            assert stream.content == b"original media"


@pytest.mark.parametrize("disable_metadata", [False, True])
def test_local_merge_lists_video_audio_then_subtitles(
    client: TestClient, disable_metadata: bool
) -> None:
    sources = [
        ("https://media.example/video.mp4", b"video bytes"),
        ("https://media.example/audio.m4a", b"audio bytes"),
        ("https://media.example/subtitles.vtt", b"subtitle bytes"),
    ]
    extractor = mock.Mock()
    extractor.extract = mock.AsyncMock(
        return_value=ExtractResult(
            url=sources[0][0],
            audio_url=sources[1][0],
            subtitles_url=sources[2][0],
            filename="test.mp4",
            audio_filename="test_audio",
            metadata=FileMetadata(title="Test video", sublanguage="en"),
        )
    )
    app.dependency_overrides[get_extractors] = lambda: {"streamable": extractor}
    try:
        with respx.mock as router:
            for url, data in sources:
                router.get(url).respond(200, content=data)
            response = _post(
                client, localProcessing="preferred", disableMetadata=disable_metadata
            )
            assert response.status_code == 200
            body = response.json()
            assert body["status"] == "local-processing"
            assert body["type"] == "merge"
            output: dict[str, object] = {
                "type": "video/mp4",
                "filename": "test.mp4",
                "subtitles": True,
            }
            if not disable_metadata:
                output["metadata"] = {"title": "Test video", "sublanguage": "eng"}
            assert body["output"] == output
            assert len(body["tunnel"]) == len(sources)
            for tunnel_url, (_, data) in zip(body["tunnel"], sources, strict=True):
                stream = client.get(tunnel_url)
                assert stream.status_code == 200
                assert stream.content == data
    finally:
        app.dependency_overrides.pop(get_extractors)


@pytest.mark.parametrize(
    ("audio_format", "media_type"),
    [("mp3", "audio/mpeg"), ("wav", "audio/wav"), ("opus", "audio/ogg")],
)
def test_local_audio_describes_the_requested_conversion(
    client: TestClient, audio_format: str, media_type: str
) -> None:
    with respx.mock as router:
        router.get(API).respond(200, json=RECORDED)
        response = _post(
            client,
            localProcessing="preferred",
            downloadMode="audio",
            audioFormat=audio_format,
            audioBitrate="128",
        )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "local-processing"
    assert body["type"] == "audio"
    assert body["audio"] == {"copy": False, "format": audio_format, "bitrate": "128"}
    assert body["output"]["type"] == media_type


@pytest.mark.skipif(os.name == "nt", reason="cobalt skips nice on Windows")
@pytest.mark.parametrize("priority", ["0", "5"])
def test_processing_priority_wraps_a_tunnel_subprocess(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, priority: str
) -> None:
    # Report the actual argv received by the executable on the service's PATH.
    nice = tmp_path / "nice"
    nice.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n', encoding="utf-8")
    nice.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FFMPEG_BINARY", "configured-ffmpeg")
    monkeypatch.setenv("PROCESSING_PRIORITY", priority)

    with TestClient(app) as c, respx.mock as router:
        router.get(API).respond(200, json=RECORDED)
        router.head(FILES["mp4"]["url"]).respond(200, headers={"content-length": "32"})
        posted = _post(c, downloadMode="mute")
        assert posted.status_code == 200
        streamed = c.get(posted.json()["url"])
    assert streamed.status_code == 200
    assert streamed.text.splitlines()[:4] == [
        "-n",
        priority,
        "configured-ffmpeg",
        "-nostdin",
    ]


# --- Tunnels: POST / hands out a link, GET follows it (Phase 5, item 4) -------------

TUNNEL_PREFIX = "http://testserver/tunnel?"


def test_always_proxy_gives_a_tunnel_that_streams_the_file(client: TestClient) -> None:
    cdn = FILES["mp4"]["url"]
    with respx.mock(assert_all_called=True) as router:
        router.get(API).mock(return_value=httpx.Response(200, json=RECORDED))
        posted = _post(client, alwaysProxy=True)
        assert posted.status_code == 200
        body = posted.json()
        assert body == {
            "status": "tunnel",
            "url": body["url"],
            "filename": "streamable_p9cln4_1157x720.mp4",
        }
        assert body["url"].startswith(TUNNEL_PREFIX)

        file_route = router.get(cdn).mock(
            return_value=httpx.Response(
                200, content=b"mp4 bytes", headers={"content-type": "video/mp4"}
            )
        )
        streamed = client.get(body["url"])
    assert streamed.status_code == 200
    assert streamed.content == b"mp4 bytes"
    assert streamed.headers["content-type"] == "video/mp4"
    assert streamed.headers["content-disposition"] == (
        'attachment; filename="streamable_p9cln4_1157x720.mp4"'
    )
    sent = file_route.calls.last.request.headers
    assert "referer" not in sent  # streamable has no service headers
    assert "cookie" not in sent


def test_audio_gives_a_tunnel(client: TestClient) -> None:
    # Phase 6, item 3b: the default request is mp3 at 128 kbps.
    with respx.mock(assert_all_called=True) as router:
        router.get(API).mock(return_value=httpx.Response(200, json=RECORDED))
        response = _post(client, downloadMode="audio")
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "status": "tunnel",
        "url": body["url"],
        "filename": "streamable_p9cln4_audio.mp3",
    }
    assert body["url"].startswith(TUNNEL_PREFIX)


def test_mute_gives_a_tunnel(client: TestClient) -> None:
    # Phase 6, item 3a. Following the link would run the real ffmpeg, which
    # respx can't mock; test_tunnel_remux.py covers that part.
    with respx.mock(assert_all_called=True) as router:
        router.get(API).mock(return_value=httpx.Response(200, json=RECORDED))
        response = _post(client, downloadMode="mute")
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "status": "tunnel",
        "url": body["url"],
        "filename": "streamable_p9cln4_1157x720_mute.mp4",
    }
    assert body["url"].startswith(TUNNEL_PREFIX)


def test_extractor_error_wins_over_tunnel_plan(client: TestClient) -> None:
    # cobalt's order: match.js returns r.error before it calls matchAction.
    api = "https://api.streamable.com/videos/XXXXXX"
    with respx.mock(assert_all_called=True) as router:
        router.get(api).mock(return_value=httpx.Response(404, text=NOT_FOUND_BODY))
        response = _post(
            client, url="https://streamable.com/XXXXXX", downloadMode="audio"
        )
    assert response.status_code == 400
    assert response.json() == _error("fetch.empty")


def test_url_errors_still_win_over_tunnel_check(client: TestClient) -> None:
    # The URL pipeline runs first, so a bad link reports the link problem.
    with respx.mock:
        response = _post(
            client, url="https://streamable.com/abcdefg", downloadMode="audio"
        )
    assert response.json() == _error("link.unsupported", {"service": "streamable"})


# --- TikTok: tiktokFullAudio reaches the extractor (3e-1) ---------------------------

TIKTOK_ID = "7195741644585454894"
TIKTOK_LINK = f"https://www.tiktok.com/@fatfatmillycat/video/{TIKTOK_ID}"
TIKTOK_PAGE = f"https://www.tiktok.com/@i/video/{TIKTOK_ID}"
# The real page has a playAddr but "music": {"playUrl": ""}, so only the
# extractor's choice of source changes the answer.
TIKTOK_HTML = (Path(__file__).parent / "fixtures" / "tiktok" / "video.html").read_text(
    encoding="utf-8"
)


def test_tiktok_audio_from_play_addr_gives_a_tunnel(client: TestClient) -> None:
    # Phase 6, item 3b. Following the link would run the real ffmpeg, which
    # respx can't mock; test_tunnel_audio.py covers that part.
    with respx.mock(assert_all_called=True) as router:
        router.get(TIKTOK_PAGE).mock(return_value=httpx.Response(200, text=TIKTOK_HTML))
        response = _post(client, url=TIKTOK_LINK, downloadMode="audio")
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "status": "tunnel",
        "url": body["url"],
        "filename": f"tiktok_fatfatmillycat_{TIKTOK_ID}_audio.mp3",
    }
    assert body["url"].startswith(TUNNEL_PREFIX)


def test_tiktok_full_audio_reaches_the_extractor(client: TestClient) -> None:
    # tiktokFullAudio picks the empty music url (3e-1).
    with respx.mock(assert_all_called=True) as router:
        router.get(TIKTOK_PAGE).mock(return_value=httpx.Response(200, text=TIKTOK_HTML))
        response = _post(
            client, url=TIKTOK_LINK, downloadMode="audio", tiktokFullAudio=True
        )
    assert response.status_code == 400
    assert response.json() == _error("fetch.empty")


def _tiktok_play_addr() -> str:
    start = '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
    raw = TIKTOK_HTML.split(start, 1)[1].split("</script>", 1)[0]
    detail = json.loads(raw)["__DEFAULT_SCOPE__"]["webapp.video-detail"]
    play_addr: str = detail["itemInfo"]["itemStruct"]["video"]["playAddr"]
    return play_addr


def test_tiktok_video_tunnel_sends_cookie_and_referer(client: TestClient) -> None:
    # The reason tunnels exist: TikTok's CDN wants the page's cookie and a
    # tiktok.com referer, which a browser can't add (open question 19).
    with respx.mock(assert_all_called=True) as router:
        router.get(TIKTOK_PAGE).mock(
            return_value=httpx.Response(
                200,
                headers=[("set-cookie", "tt_chain_token=abc; Path=/")],
                text=TIKTOK_HTML,
            )
        )
        posted = _post(client, url=TIKTOK_LINK)
        assert posted.status_code == 200
        body = posted.json()
        assert body["status"] == "tunnel"
        assert body["filename"] == f"tiktok_fatfatmillycat_{TIKTOK_ID}.mp4"
        assert body["url"].startswith(TUNNEL_PREFIX)

        cdn = router.get(_tiktok_play_addr()).mock(
            return_value=httpx.Response(200, content=b"tiktok bytes")
        )
        streamed = client.get(body["url"], headers={"range": "bytes=0-"})
    assert streamed.status_code == 200
    assert streamed.content == b"tiktok bytes"
    sent = cdn.calls.last.request.headers
    assert sent["cookie"] == "tt_chain_token=abc"
    assert sent["referer"] == "https://www.tiktok.com/"
    assert sent["range"] == "bytes=0-"
    assert sent["accept-encoding"] == "identity"


# --- TikTok: a photo post is a picker (5c) ----------------------------------------

TIKTOK_PHOTO_ID = "7231234675476532526"
TIKTOK_PHOTO_LINK = f"https://www.tiktok.com/@user/photo/{TIKTOK_PHOTO_ID}"
# cobalt tiktok.js:35: even a photo is fetched from the /video/ page.
TIKTOK_PHOTO_PAGE = f"https://www.tiktok.com/@i/video/{TIKTOK_PHOTO_ID}"
TIKTOK_PHOTO_HTML = (
    Path(__file__).parent / "fixtures" / "tiktok" / "photo.html"
).read_text(encoding="utf-8")


def _tiktok_photo_urls() -> list[str]:
    start = '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
    raw = TIKTOK_PHOTO_HTML.split(start, 1)[1].split("</script>", 1)[0]
    detail = json.loads(raw)["__DEFAULT_SCOPE__"]["webapp.video-detail"]
    images = detail["itemInfo"]["itemStruct"]["imagePost"]["images"]
    return [
        next(url for url in image["imageURL"]["urlList"] if ".jpeg?" in url)
        for image in images
    ]


TUNNEL_PREFIX = "http://testserver/tunnel?"


def _assert_picker(
    client: TestClient,
    response: httpx.Response,
    expected: list[tuple[str, str | None]],
) -> None:
    """Check a picker answer: (type, direct URL or None for a tunnel) per item.

    Every tunnel link must be answered by GET /tunnel's probe (p=1), and every
    item has a thumbnail that is a tunnel (ADR 0008 is superseded).
    """
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "picker"
    assert [(i["type"], i["url"]) for i in body["picker"]] == [
        (t, u if u is not None else mock.ANY) for t, u in expected
    ]
    for item, (_, direct) in zip(body["picker"], expected, strict=True):
        links = [item["thumb"]] + ([item["url"]] if direct is None else [])
        for link in links:
            assert link.startswith(TUNNEL_PREFIX)
            assert client.get(link + "&p=1").status_code == 200


def _direct_or_tunnel(
    urls: list[str], *, proxied: bool
) -> list[tuple[str, str | None]]:
    return [("photo", None if proxied else u) for u in urls]


# (request options, whether the photos are tunnels)
TIKTOK_PHOTO_CASES = [
    # cobalt's test "images" expects a picker
    pytest.param({}, False, id="defaults"),
    pytest.param({"tiktokFullAudio": True}, False, id="tiktokFullAudio"),
    pytest.param({"audioFormat": "best"}, False, id="audioFormat best"),
    pytest.param({"localProcessing": "forced"}, False, id="forced is ignored"),
    pytest.param({"alwaysProxy": True}, True, id="alwaysProxy makes tunnels"),
]


@pytest.mark.parametrize(("options", "proxied"), TIKTOK_PHOTO_CASES)
def test_tiktok_photo_post_gives_a_picker(
    client: TestClient, options: dict[str, object], proxied: bool
) -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(TIKTOK_PHOTO_PAGE).mock(
            return_value=httpx.Response(200, text=TIKTOK_PHOTO_HTML)
        )
        response = _post(client, url=TIKTOK_PHOTO_LINK, **options)
    _assert_picker(
        client, response, _direct_or_tunnel(_tiktok_photo_urls(), proxied=proxied)
    )


def test_tiktok_photo_post_in_audio_mode_has_no_audio_url(client: TestClient) -> None:
    # 3e-1: this page has no audio url, so there is nothing to download.
    with respx.mock(assert_all_called=True) as router:
        router.get(TIKTOK_PHOTO_PAGE).mock(
            return_value=httpx.Response(200, text=TIKTOK_PHOTO_HTML)
        )
        response = _post(client, url=TIKTOK_PHOTO_LINK, downloadMode="audio")
    assert response.status_code == 400
    assert response.json() == _error("fetch.empty")


# --- Twitter: end to end on the recorded syndication answers (4c) ----------------

TWITTER_FIXTURES = Path(__file__).parent / "fixtures" / "twitter"
TWITTER_TOKEN_URL = "https://api.x.com/1.1/guest/activate.json"
TWITTER_SYNDICATION_URL = "https://cdn.syndication.twimg.com/tweet-result"


def _post_tweet(
    client: TestClient, link: str, tweet_id: str, **options: object
) -> httpx.Response:
    body = (TWITTER_FIXTURES / f"syndication-{tweet_id}.json").read_bytes()
    with respx.mock(assert_all_called=True) as router:
        router.post(TWITTER_TOKEN_URL).mock(
            return_value=httpx.Response(200, json={"guest_token": "1"})
        )
        syndication = router.get(TWITTER_SYNDICATION_URL).mock(
            return_value=httpx.Response(200, content=body)
        )
        response = _post(client, url=link, **options)
    assert syndication.calls.last.request.url.params["id"] == tweet_id
    return response


def _recorded_mp4(tweet_id: str, item: int, bitrate: int) -> str:
    data = json.loads((TWITTER_FIXTURES / f"syndication-{tweet_id}.json").read_bytes())
    for variant in data["mediaDetails"][item]["video_info"]["variants"]:
        if variant.get("bitrate") == bitrate:
            url: str = variant["url"]
            return url.split("?", 1)[0]
    raise AssertionError(f"no {bitrate} variant in the recording")


# The same tweet through every link shape cobalt's tests use.
TWITTER_VIDEO_LINKS = [
    pytest.param("https://twitter.com/X/status/1697304622749086011", id="twitter.com"),
    pytest.param("https://x.com/X/status/1697304622749086011", id="x.com"),
    pytest.param(
        "https://vxtwitter.com/X/status/1697304622749086011?s=20", id="vxtwitter"
    ),
    pytest.param(
        "https://twitter.com/X/status/1697304622749086011/mediaViewer"
        "?currentTweet=1697304622749086011&currentTweetUser=X",
        id="mediaViewer",
    ),
    pytest.param(
        "https://twitter.com/i/bookmarks?post_id=1697304622749086011", id="bookmark"
    ),
]


@pytest.mark.parametrize("link", TWITTER_VIDEO_LINKS)
def test_twitter_video_redirects(client: TestClient, link: str) -> None:
    # cobalt's test "regular video" expects a redirect, and so do we:
    # match-action.js:158-163 redirects a twitter video unless it needs a remux.
    response = _post_tweet(client, link, "1697304622749086011")
    assert response.status_code == 200
    assert response.json() == {
        "status": "redirect",
        "url": _recorded_mp4("1697304622749086011", 0, 1280000),
        "filename": "twitter_1697304622749086011.mp4",
    }


def test_twitter_photo_gives_a_tunnel(client: TestClient) -> None:
    # cobalt's test "post with 1 image" expects a tunnel, and now we give one.
    response = _post_tweet(
        client,
        "https://x.com/PopCrave/status/1815960083475423235",
        "1815960083475423235",
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "tunnel"
    assert body["url"].startswith(TUNNEL_PREFIX)
    assert body["filename"].startswith("twitter_1815960083475423235.")


def test_twitter_gif_gives_a_gif_tunnel(client: TestClient) -> None:
    # convertGif defaults to true, so the GIF must be converted: a tunnel to
    # convert_gif (Phase 6, item 4). Following it would run the real ffmpeg, which
    # test_tunnel_gif.py covers.
    response = _post_tweet(
        client,
        "https://x.com/thelastromances/status/1897839691212202479",
        "1897839691212202479",
    )
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "status": "tunnel",
        "url": body["url"],
        "filename": "twitter_1897839691212202479.gif",
    }
    assert body["url"].startswith(TUNNEL_PREFIX)


def test_twitter_gif_without_conversion_redirects(client: TestClient) -> None:
    response = _post_tweet(
        client,
        "https://x.com/thelastromances/status/1897839691212202479",
        "1897839691212202479",
        convertGif=False,
    )
    assert response.status_code == 200
    assert response.json() == {
        "status": "redirect",
        "url": _recorded_mp4("1897839691212202479", 0, 0),
        "filename": "twitter_1897839691212202479.mp4",
    }


def test_twitter_video_index_picks_one_item(client: TestClient) -> None:
    response = _post_tweet(
        client,
        "https://x.com/sky_mj26/status/1807756010712428565/video/1",
        "1807756010712428565",
    )
    assert response.status_code == 200
    assert response.json() == {
        "status": "redirect",
        "url": _recorded_mp4("1807756010712428565", 0, 950000),
        "filename": "twitter_1807756010712428565.mp4",
    }


MIXED_LINK = "https://x.com/sky_mj26/status/1807756010712428565"
MIXED_ID = "1807756010712428565"


def _mixed_expected(
    *, convert_gif: bool, proxied: bool
) -> list[tuple[str, str | None]]:
    # The recording holds a video, a photo and two animated GIFs, in this order.
    data = json.loads((TWITTER_FIXTURES / f"syndication-{MIXED_ID}.json").read_bytes())
    photo: str = data["mediaDetails"][1]["media_url_https"]
    items: list[tuple[str, str | None]] = [
        ("video", _recorded_mp4(MIXED_ID, 0, 950000)),
        ("photo", f"{photo}?name=4096x4096"),
        ("gif" if convert_gif else "video", _recorded_mp4(MIXED_ID, 2, 0)),
        ("gif" if convert_gif else "video", _recorded_mp4(MIXED_ID, 3, 0)),
    ]
    if proxied:
        # alwaysProxy tunnels photos and videos; a GIF to convert is a tunnel anyway.
        return [(t, None) for t, _ in items]
    # A GIF to convert is a gif tunnel; everything else stays a direct link.
    return [(t, None if t == "gif" else u) for t, u in items]


# (request options, convertGif, alwaysProxy)
TWITTER_PICKER_CASES = [
    # cobalt's test "mixed media (image + gif)" expects a picker
    pytest.param({}, True, False, id="defaults"),
    pytest.param({"convertGif": False}, False, False, id="convertGif off"),
    pytest.param({"downloadMode": "audio"}, True, False, id="picker beats audio"),
    pytest.param({"localProcessing": "forced"}, True, False, id="forced is ignored"),
    pytest.param({"alwaysProxy": True}, True, True, id="alwaysProxy makes tunnels"),
]


@pytest.mark.parametrize(("options", "convert_gif", "proxied"), TWITTER_PICKER_CASES)
def test_twitter_several_items_give_a_picker(
    client: TestClient,
    options: dict[str, object],
    convert_gif: bool,
    proxied: bool,
) -> None:
    response = _post_tweet(client, MIXED_LINK, MIXED_ID, **options)
    _assert_picker(
        client,
        response,
        _mixed_expected(convert_gif=convert_gif, proxied=proxied),
    )


def test_twitter_photo_index_on_several_gives_a_tunnel(client: TestClient) -> None:
    # /photo/2 picks the photo alone, and a single photo is a proxy tunnel.
    response = _post_tweet(client, f"{MIXED_LINK}/photo/2", MIXED_ID)
    assert response.status_code == 200
    assert response.json()["status"] == "tunnel"


def test_twitter_out_of_range_index_gives_a_picker(client: TestClient) -> None:
    response = _post_tweet(client, f"{MIXED_LINK}/video/9", MIXED_ID)
    _assert_picker(client, response, _mixed_expected(convert_gif=True, proxied=False))


def test_twitter_no_media(client: TestClient) -> None:
    # cobalt's test "post with no media content" expects an error.
    response = _post_tweet(
        client,
        "https://twitter.com/elonmusk/status/1604617643973124097",
        "1604617643973124097",
    )
    assert response.status_code == 400
    assert response.json() == _error("fetch.empty")


def test_twitter_picker_tunnels_stream_the_cdn_bytes(client: TestClient) -> None:
    # The whole path: POST / gives a picker, then GET /tunnel on its photo and on
    # its thumbnail streams the CDN's bytes with the filenames we chose.
    expected = _mixed_expected(convert_gif=True, proxied=True)
    response = _post_tweet(client, MIXED_LINK, MIXED_ID, alwaysProxy=True)
    photo = response.json()["picker"][1]
    photo_cdn = _mixed_expected(convert_gif=True, proxied=False)[1][1]
    assert expected[1] == ("photo", None)
    assert photo_cdn is not None
    with respx.mock() as router:
        router.get(photo_cdn).mock(
            return_value=httpx.Response(
                200, content=b"photo-bytes", headers={"content-type": "image/jpeg"}
            )
        )
        full = client.get(photo["url"])
        thumb = client.get(photo["thumb"])
    assert full.status_code == 200
    assert full.content == b"photo-bytes"
    assert "twitter_" in full.headers["content-disposition"]
    assert full.headers["cross-origin-resource-policy"] == "cross-origin"
    assert "_2.jpg" in full.headers["content-disposition"]
    assert thumb.status_code == 200
    assert thumb.content == b"photo-bytes"
    assert "_2_thumb.jpg" in thumb.headers["content-disposition"]
