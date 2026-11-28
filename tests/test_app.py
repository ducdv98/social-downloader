from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from social_downloader.api.app import app

URL = "https://twitter.com/u/status/1"
JSON = {"content-type": "application/json"}


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _error(code: str) -> dict[str, Any]:
    return {"status": "error", "error": {"code": f"error.api.{code}"}}


# (raw request body, expected HTTP status, expected JSON response)
# Raw bytes, not `json=`, so broken JSON and empty bodies can be sent too.
# cobalt reference: api/src/core/api.js lines 198-206 (parser errors give
# invalid_body) and lines 236-245 (`!request.url` gives link.missing first).
POST_CASES = [
    # validation errors that mean "no link"
    pytest.param(b"{}", 400, _error("link.missing"), id="no url"),
    pytest.param(
        b'{"downloadMode": "audio"}',
        400,
        _error("link.missing"),
        id="no url, other keys present",
    ),
    pytest.param(b'{"url": ""}', 400, _error("link.missing"), id="empty url"),
    pytest.param(b'{"url": null}', 400, _error("link.missing"), id="null url"),
    pytest.param(b'{"url": false}', 400, _error("link.missing"), id="false url"),
    pytest.param(b'{"url": 0}', 400, _error("link.missing"), id="zero url"),
    pytest.param(
        b'{"url": "", "foo": 1}',
        400,
        _error("link.missing"),
        id="link.missing wins over unknown key",
    ),
    # cobalt: Express turns an empty JSON body into {}, so `!request.url` fires.
    pytest.param(b"", 400, _error("link.missing"), id="empty body"),
    # validation errors that mean "bad body"
    pytest.param(b"{oops", 400, _error("invalid_body"), id="broken json"),
    pytest.param(b'{"url": 123}', 400, _error("invalid_body"), id="url not str"),
    pytest.param(
        b'{"url": "' + URL.encode() + b'", "foo": 1}',
        400,
        _error("invalid_body"),
        id="unknown key",
    ),
    pytest.param(
        b'{"url": "' + URL.encode() + b'", "convertGif": "true"}',
        400,
        _error("invalid_body"),
        id="bad bool",
    ),
    pytest.param(
        b'{"url": "' + URL.encode() + b'", "video_quality": "720"}',
        400,
        _error("invalid_body"),
        id="snake_case key rejected",
    ),
    # Deviation: cobalt gives link.missing here ([].url is undefined).
    # We answer invalid_body, because a list is not a request body.
    pytest.param(b"[1, 2]", 400, _error("invalid_body"), id="body is a list"),
    # success: the stubbed pipeline echoes the url back
    pytest.param(
        b'{"url": "' + URL.encode() + b'"}',
        200,
        {"status": "redirect", "url": URL, "filename": "stub"},
        id="valid request",
    ),
    pytest.param(
        b'{"url": "'
        + URL.encode()
        + b'", "downloadMode": "audio", "youtubeHLS": true}',
        200,
        {"status": "redirect", "url": URL, "filename": "stub"},
        id="valid request with options",
    ),
]


@pytest.mark.parametrize(("body", "status", "expected"), POST_CASES)
def test_post(
    client: TestClient, body: bytes, status: int, expected: dict[str, Any]
) -> None:
    response = client.post("/", content=body, headers=JSON)
    assert response.status_code == status
    assert response.json() == expected


@pytest.fixture
def crashing_client() -> Iterator[TestClient]:
    """Add a route that always raises, then remove it after the test.

    raise_server_exceptions=False: by default TestClient re-raises the crash
    in the test instead of returning the response our handler built.
    """

    async def crash() -> None:
        raise RuntimeError("boom")

    app.add_api_route("/_test_crash", crash, methods=["POST"])
    try:
        yield TestClient(app, raise_server_exceptions=False)
    finally:
        app.router.routes.pop()


def test_unexpected_exception_gives_generic(crashing_client: TestClient) -> None:
    # cobalt's last app.use() turns any error into fail(res, "error.api.generic"),
    # and fail() always answers 400 (api/src/core/api.js lines 333-335).
    response = crashing_client.post("/_test_crash")
    assert response.status_code == 400
    assert response.json() == _error("generic")
