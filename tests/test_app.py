from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from social_downloader.api.app import app

URL = "https://twitter.com/u/status/1"
# cobalt only accepts these two headers as JSON (api/src/core/api.js line 35).
JSON = {"accept": "application/json", "content-type": "application/json"}


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def bare_client() -> TestClient:
    """A client that sends only the headers a test gives it.

    By default TestClient adds `accept: */*` to every request, so a test could
    never send a request without an Accept header.
    """
    client = TestClient(app)
    del client.headers["accept"]
    return client


def _error(code: str, context: dict[str, str] | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": f"error.api.{code}"}
    if context is not None:
        error["context"] = context
    return {"status": "error", "error": error}


def _body(url: str) -> bytes:
    return b'{"url": "' + url.encode() + b'"}'


def _redirect(url: str, service: str) -> dict[str, Any]:
    # The stub answers with the normalized url and the service key as filename.
    return {"status": "redirect", "url": url, "filename": service}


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
    # success: the url goes through normalize_url and extract, then the stub
    # answers with a redirect to the normalized url.
    pytest.param(_body(URL), 200, _redirect(URL, "twitter"), id="valid request"),
    pytest.param(
        b'{"url": "'
        + URL.encode()
        + b'", "downloadMode": "audio", "youtubeHLS": true}',
        200,
        _redirect(URL, "twitter"),
        id="valid request with options",
    ),
    pytest.param(
        _body("https://x.com/u/status/1?s=20"),
        200,
        _redirect(URL, "twitter"),
        id="x.com is aliased and the query is cleaned",
    ),
    pytest.param(
        _body("https://youtu.be/dQw4w9WgXcQ"),
        200,
        _redirect("https://youtube.com/watch?v=dQw4w9WgXcQ", "youtube"),
        id="youtu.be is aliased",
    ),
    # cobalt: normalizeURL does url.replace(/^https\/\//, 'https://')
    # (api/src/processing/url.js lines 184-190).
    pytest.param(
        _body("https//youtu.be/dQw4w9WgXcQ"),
        200,
        _redirect("https://youtube.com/watch?v=dQw4w9WgXcQ", "youtube"),
        id="https// typo is fixed",
    ),
    # The typo fix must slice the stripped string, not the raw input.
    pytest.param(
        _body("  https//youtu.be/dQw4w9WgXcQ"),
        200,
        _redirect("https://youtube.com/watch?v=dQw4w9WgXcQ", "youtube"),
        id="https// typo with leading spaces",
    ),
    # pipeline errors (cobalt: api/src/core/api.js lines 248-263)
    pytest.param(
        _body("https://example.com/x"),
        400,
        _error("link.invalid"),
        id="unknown service",
    ),
    pytest.param(_body("abc"), 400, _error("link.invalid"), id="not a url"),
    # Deviation (ADR 0003): urlsplit raises ValueError here. cobalt's new URL()
    # throws inside the zod transform, which gives invalid_body. We answer
    # link.invalid, because the problem is the link, not the body.
    pytest.param(
        _body("https://[abc/"),
        400,
        _error("link.invalid"),
        id="url that urlsplit rejects",
    ),
    pytest.param(
        _body("https://twitter.com/u"),
        400,
        _error("link.unsupported", {"service": "twitter"}),
        id="known service, unsupported path",
    ),
]


@pytest.mark.parametrize(("body", "status", "expected"), POST_CASES)
def test_post(
    client: TestClient, body: bytes, status: int, expected: dict[str, Any]
) -> None:
    response = client.post("/", content=body, headers=JSON)
    assert response.status_code == status
    assert response.json() == expected


GOOD = "application/json"
GOOD_UTF8 = "application/json; charset=utf-8"

# (headers sent, raw body, expected HTTP status, expected JSON response)
# cobalt reference: api/src/core/api.js lines 125-133. Accept is checked first,
# then Content-Type, and both run before the body is parsed.
HEADER_CASES = [
    # accepted values
    pytest.param(
        {"accept": GOOD, "content-type": GOOD},
        _body(URL),
        200,
        _redirect(URL, "twitter"),
        id="both plain json",
    ),
    pytest.param(
        {"accept": GOOD_UTF8, "content-type": GOOD_UTF8},
        _body(URL),
        200,
        _redirect(URL, "twitter"),
        id="both json with utf-8 charset",
    ),
    pytest.param(
        {"ACCEPT": GOOD, "Content-Type": GOOD},
        _body(URL),
        200,
        _redirect(URL, "twitter"),
        id="header names are case-insensitive",
    ),
    # bad Accept
    pytest.param(
        {"content-type": GOOD},
        _body(URL),
        400,
        _error("header.accept"),
        id="accept missing",
    ),
    pytest.param(
        {"accept": "", "content-type": GOOD},
        _body(URL),
        400,
        _error("header.accept"),
        id="accept empty",
    ),
    pytest.param(
        {"accept": "*/*", "content-type": GOOD},
        _body(URL),
        400,
        _error("header.accept"),
        id="accept wildcard",
    ),
    pytest.param(
        {"accept": "Application/JSON", "content-type": GOOD},
        _body(URL),
        400,
        _error("header.accept"),
        id="accept value is case-sensitive",
    ),
    pytest.param(
        {"accept": "application/json;charset=utf-8", "content-type": GOOD},
        _body(URL),
        400,
        _error("header.accept"),
        id="accept charset without the space",
    ),
    pytest.param(
        {"accept": "application/json, text/plain", "content-type": GOOD},
        _body(URL),
        400,
        _error("header.accept"),
        id="accept with a list of types",
    ),
    pytest.param(
        {"accept": "xapplication/json", "content-type": GOOD},
        _body(URL),
        400,
        _error("header.accept"),
        id="accept with text before (fullmatch, not search)",
    ),
    # bad Content-Type
    pytest.param(
        {"accept": GOOD},
        _body(URL),
        400,
        _error("header.content_type"),
        id="content-type missing",
    ),
    pytest.param(
        {"accept": GOOD, "content-type": "text/plain"},
        _body(URL),
        400,
        _error("header.content_type"),
        id="content-type text",
    ),
    pytest.param(
        {"accept": GOOD, "content-type": "application/json; charset=UTF-8"},
        _body(URL),
        400,
        _error("header.content_type"),
        id="content-type charset is case-sensitive",
    ),
    # order: headers before body, Accept before Content-Type
    pytest.param(
        {"accept": "*/*", "content-type": "text/plain"},
        _body(URL),
        400,
        _error("header.accept"),
        id="both bad gives accept first",
    ),
    pytest.param(
        {"accept": "*/*", "content-type": GOOD},
        b"{oops",
        400,
        _error("header.accept"),
        id="bad accept wins over broken json",
    ),
    pytest.param(
        {"accept": GOOD, "content-type": "text/plain"},
        b"",
        400,
        _error("header.content_type"),
        id="bad content-type wins over empty body",
    ),
]


@pytest.mark.parametrize(("headers", "body", "status", "expected"), HEADER_CASES)
def test_post_headers(
    bare_client: TestClient,
    headers: dict[str, str],
    body: bytes,
    status: int,
    expected: dict[str, Any],
) -> None:
    response = bare_client.post("/", content=body, headers=headers)
    assert response.status_code == status
    assert response.json() == expected


# The header check is only for POST /. Other routes must reach the router,
# which answers 404 for an unknown path.
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_header_check_skips_other_paths(bare_client: TestClient, method: str) -> None:
    response = bare_client.request(method, "/nope")
    assert response.status_code == 404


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
