"""POST / end to end: real resolver, real client, real extractor, recorded answers.

Only Streamable's API is faked (respx, with the fixtures from
tests/fixtures/streamable/). Everything between the HTTP request and the socket
is the production code, wired by FastAPI's dependencies and lifespan.
"""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from social_downloader.api.app import app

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
    # twitter links route (Phase 1) but no twitter extractor exists yet.
    # respx with no routes: any request to the internet would fail the test.
    with respx.mock:
        response = _post(client, url="https://twitter.com/u/status/1")
    assert response.status_code == 400
    assert response.json() == _error("service.unsupported")


# --- Plans that need a tunnel (ADR 0005) ----------------------------------------------

TUNNEL_CASES = [
    pytest.param({"downloadMode": "audio"}, id="audio"),
    pytest.param({"downloadMode": "mute"}, id="mute"),
    pytest.param({"alwaysProxy": True}, id="alwaysProxy"),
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

# (request options, expected error code)
FULL_AUDIO_CASES = [
    pytest.param(
        {"downloadMode": "audio"},
        "service.tunnel_unsupported",
        id="playAddr audio needs a tunnel",
    ),
    pytest.param(
        {"downloadMode": "audio", "tiktokFullAudio": True},
        "fetch.empty",
        id="tiktokFullAudio picks the empty music url",
    ),
]


@pytest.mark.parametrize(("options", "code"), FULL_AUDIO_CASES)
def test_tiktok_full_audio_reaches_the_extractor(
    client: TestClient, options: dict[str, object], code: str
) -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(TIKTOK_PAGE).mock(return_value=httpx.Response(200, text=TIKTOK_HTML))
        response = _post(client, url=TIKTOK_LINK, **options)
    assert response.status_code == 400
    assert response.json() == _error(code)
