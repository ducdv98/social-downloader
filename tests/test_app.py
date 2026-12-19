import asyncio
import json
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack
from importlib.metadata import version
from typing import Annotated, Any
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from social_downloader.api.app import (
    TRUSTED_PROXIES,
    Resolver,
    app,
    get_rate_limit_store,
    get_rate_salt,
    get_resolver,
)
from social_downloader.api.errors import (
    ApiErrorCode,
    critical_response,
    error_response,
)
from social_downloader.api.ratelimit import RATE_SALT_BYTES
from social_downloader.api.schemas import (
    ApiRequest,
    AudioInfo,
    FileMetadata,
    LocalProcessingResponse,
    OutputInfo,
    PickerItem,
    PickerResponse,
    RedirectResponse,
    ResponseModel,
    TunnelResponse,
)
from social_downloader.api.settings import Settings
from social_downloader.domain.action import AudioSettings, TunnelPlan
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import (
    ExtractOptions,
    Extractor,
    ExtractResult,
    MediaItem,
)
from social_downloader.domain.options import AudioFormat
from social_downloader.domain.ratelimit import Hit, RateLimitStore, rate_key
from social_downloader.domain.store import Store
from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.domain.url import SERVICES, Extracted
from social_downloader.infra.memory_ratelimit import MemoryRateLimitStore
from social_downloader.infra.memory_store import MemoryStore
from social_downloader.services.tunnel import verify_tunnel

URL = "https://twitter.com/u/status/1"
# cobalt only accepts these two headers as JSON (api/src/core/api.js line 35).
JSON = {"accept": "application/json", "content-type": "application/json"}


@pytest.fixture
def client() -> Iterator[TestClient]:
    # `with` runs the lifespan: POST / and GET / read app.state.settings (Phase 7).
    with TestClient(app) as c:
        yield c


@pytest.fixture
def bare_client() -> Iterator[TestClient]:
    """A client that sends only the headers a test gives it.

    By default TestClient adds `accept: */*` to every request, so a test could
    never send a request without an Accept header.
    """
    with TestClient(app) as c:
        del c.headers["accept"]
        yield c


def _error(code: str, context: dict[str, str] | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": f"error.api.{code}"}
    if context is not None:
        error["context"] = context
    return {"status": "error", "error": error}


def _body(url: str) -> bytes:
    return b'{"url": "' + url.encode() + b'"}'


async def _stub_resolver(
    request: ApiRequest, extracted: Extracted
) -> tuple[int, ResponseModel]:
    """Answers with a redirect that shows which service and params reached it.

    The real resolver calls extractors over the network; tests/test_process.py
    covers it. Here we only test the route, so every test in this file uses the
    stub (see the autouse fixture below).
    """
    query = urlencode(sorted(extracted.params.items()))
    return 200, RedirectResponse(
        url=f"https://stub.example/{extracted.service}?{query}",
        filename=extracted.service,
    )


@pytest.fixture(autouse=True)
def _use_stub_resolver() -> Iterator[None]:
    app.dependency_overrides[get_resolver] = lambda: _stub_resolver
    yield
    app.dependency_overrides.clear()


def _stub(service: str, **params: str) -> dict[str, Any]:
    # What _stub_resolver answers for this service and these params.
    query = urlencode(sorted(params.items()))
    return {
        "status": "redirect",
        "url": f"https://stub.example/{service}?{query}",
        "filename": service,
    }


# Success means alias_url, clean_url and extract all ran: x.com is only known
# as twitter after aliasing, and a leftover query would fail the pattern match.
TWITTER_OK = _stub("twitter", user="u", id="1")
YOUTUBE_OK = _stub("youtube", id="dQw4w9WgXcQ")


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
    # resolver answers with the service and params it received.
    pytest.param(_body(URL), 200, TWITTER_OK, id="valid request"),
    pytest.param(
        b'{"url": "'
        + URL.encode()
        + b'", "downloadMode": "audio", "youtubeHLS": true}',
        200,
        TWITTER_OK,
        id="valid request with options",
    ),
    pytest.param(
        _body("https://x.com/u/status/1?s=20"),
        200,
        TWITTER_OK,
        id="x.com is aliased and the query is cleaned",
    ),
    pytest.param(
        _body("https://youtu.be/dQw4w9WgXcQ"),
        200,
        YOUTUBE_OK,
        id="youtu.be is aliased",
    ),
    # cobalt: normalizeURL does url.replace(/^https\/\//, 'https://')
    # (api/src/processing/url.js lines 184-190).
    pytest.param(
        _body("https//youtu.be/dQw4w9WgXcQ"),
        200,
        YOUTUBE_OK,
        id="https// typo is fixed",
    ),
    # The typo fix must slice the stripped string, not the raw input.
    pytest.param(
        _body("  https//youtu.be/dQw4w9WgXcQ"),
        200,
        YOUTUBE_OK,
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
        TWITTER_OK,
        id="both plain json",
    ),
    pytest.param(
        {"accept": GOOD_UTF8, "content-type": GOOD_UTF8},
        _body(URL),
        200,
        TWITTER_OK,
        id="both json with utf-8 charset",
    ),
    pytest.param(
        {"ACCEPT": GOOD, "Content-Type": GOOD},
        _body(URL),
        200,
        TWITTER_OK,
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
    pytest.param(
        {"accept": "*/*", "content-type": GOOD},
        b"x" * 10_000,
        400,
        _error("header.accept"),
        id="bad accept wins over oversized body",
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


LIMIT = 1024


def _padded(size: int) -> bytes:
    """A valid request body padded with trailing spaces to exactly `size` bytes.

    Trailing whitespace is legal JSON, so the only thing that changes between
    rows is the length: a padded body that passes the size check gets the
    normal redirect answer.
    """
    body = _body(URL)
    assert len(body) <= size
    return body.ljust(size)


def _chunks(body: bytes, size: int = 100) -> Iterator[bytes]:
    """Yield the body in pieces.

    When `content=` is a generator, httpx cannot know the length in advance, so
    it sends `Transfer-Encoding: chunked` and no Content-Length header.
    """
    for start in range(0, len(body), size):
        yield body[start : start + size]


# (raw body, send it chunked?, expected HTTP status, expected JSON response)
# cobalt reference: api/src/core/api.js lines 196-207. express.json({ limit: 1024 })
# rejects when length > limit, and the error handler after it turns every parser
# error into invalid_body with status 400 (not 413).
SIZE_CASES = [
    # with a Content-Length header
    pytest.param(_padded(LIMIT), False, 200, TWITTER_OK, id="exactly the limit"),
    pytest.param(
        _padded(LIMIT + 1), False, 400, _error("invalid_body"), id="one byte over"
    ),
    pytest.param(
        _padded(10_000), False, 400, _error("invalid_body"), id="far over the limit"
    ),
    # chunked: no Content-Length header, so the body itself must be measured
    pytest.param(_body(URL), True, 200, TWITTER_OK, id="chunked, small"),
    pytest.param(_padded(LIMIT), True, 200, TWITTER_OK, id="chunked, at limit"),
    pytest.param(
        _padded(LIMIT + 1), True, 400, _error("invalid_body"), id="chunked, one over"
    ),
    pytest.param(
        _padded(10_000), True, 400, _error("invalid_body"), id="chunked, far over"
    ),
]


@pytest.mark.parametrize(("body", "chunked", "status", "expected"), SIZE_CASES)
def test_post_body_size(
    client: TestClient,
    body: bytes,
    chunked: bool,
    status: int,
    expected: dict[str, Any],
) -> None:
    content = _chunks(body) if chunked else body
    response = client.post("/", content=content, headers=JSON)
    assert response.status_code == status
    assert response.json() == expected


# The header check is only for POST /. Other routes must reach the router,
# which answers 404 for an unknown path.
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_header_check_skips_other_paths(bare_client: TestClient, method: str) -> None:
    response = bare_client.request(method, "/nope")
    assert response.status_code == 404


# GET / returns instance info (cobalt reference: api/src/core/api.js lines 50-66
# build it once at startup, lines 319-322 send it). The key is "cobalt" so that
# existing cobalt clients can read it.
HOUR_MS = 60 * 60 * 1000


def _instance_info(client: TestClient) -> dict[str, Any]:
    response = client.get("/")
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


def test_instance_info_status_and_content_type(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"


def test_instance_info_body(client: TestClient) -> None:
    body = _instance_info(client)
    # startTime is checked in its own test, because its value changes every run.
    start_time = body["cobalt"].pop("startTime")
    assert isinstance(start_time, str)
    assert body == {
        "cobalt": {
            # read from the installed package, so a version bump needs no test edit
            "version": version("social-downloader"),
            "url": "",
            # the order of SERVICES in domain/url.py
            "services": list(SERVICES),
        },
        # no git info until Phase 8; cobalt sends {} when .git is missing
        "git": {},
    }


def test_instance_info_start_time(client: TestClient) -> None:
    start_time = _instance_info(client)["cobalt"]["startTime"]
    now_ms = time.time_ns() // 1_000_000
    # a string of unix milliseconds, like cobalt's `${startTimestamp}`
    assert isinstance(start_time, str)
    assert start_time.isdigit()
    # set when the app module was imported: not in the future, and not older
    # than an hour (no test run takes that long)
    assert now_ms - HOUR_MS <= int(start_time) <= now_ms


def test_instance_info_computed_once(client: TestClient) -> None:
    first = _instance_info(client)
    time.sleep(0.01)  # long enough for the millisecond clock to move
    second = _instance_info(client)
    assert first == second


def test_instance_info_has_no_turnstile_key(client: TestClient) -> None:
    # sessions are off, so the key must be missing (not null), the same as
    # JSON.stringify dropping `undefined` in cobalt
    assert "turnstileSitekey" not in _instance_info(client)["cobalt"]


def test_instance_info_skips_header_checks(bare_client: TestClient) -> None:
    # bare_client sends no Accept header at all; the checks are for POST / only
    response = bare_client.get("/")
    assert response.status_code == 200
    assert "cobalt" in response.json()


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
        with TestClient(app, raise_server_exceptions=False) as c:
            yield c
    finally:
        app.router.routes.pop()


def test_unexpected_exception_gives_generic(crashing_client: TestClient) -> None:
    # cobalt's last app.use() turns any error into fail(res, "error.api.generic"),
    # and fail() always answers 400 (api/src/core/api.js lines 333-335).
    response = crashing_client.post("/_test_crash")
    assert response.status_code == 400
    assert response.json() == _error("generic")


# Every response type through POST /. These tests swap the resolver for a fake
# with app.dependency_overrides, because only redirects exist for real so far.
# tests/test_responses.py already pins each model's JSON keys; here we check
# that the route sends the resolver's status and body unchanged.
type UseResolver = Callable[[Resolver], TestClient]


@pytest.fixture
def use_resolver() -> Iterator[UseResolver]:
    """Give the test a function that installs a fake resolver.

    The override is removed after the test, so the fake never leaks into
    other tests (dependency_overrides is a plain dict on the shared app).
    The client is entered on an ExitStack, so the lifespan runs (POST / reads
    app.state.settings) and stops when the test ends.
    """
    with ExitStack() as stack:

        def install(resolver: Resolver) -> TestClient:
            app.dependency_overrides[get_resolver] = lambda: resolver
            return stack.enter_context(TestClient(app))

        yield install
    app.dependency_overrides.clear()


# (what the fake resolver returns, expected HTTP status, expected JSON response)
RESOLVER_CASES = [
    pytest.param(
        (200, TunnelResponse(url="https://api.example/tunnel?id=1", filename="v.mp4")),
        200,
        {
            "status": "tunnel",
            "url": "https://api.example/tunnel?id=1",
            "filename": "v.mp4",
        },
        id="tunnel",
    ),
    pytest.param(
        (
            200,
            PickerResponse(
                picker=[
                    PickerItem(
                        type="photo", url="https://i/1.jpg", thumb="https://t/1"
                    ),
                    PickerItem(type="video", url="https://v/2.mp4"),
                ],
                audio="https://a/bg.mp3",
                audio_filename="bg.mp3",
            ),
        ),
        200,
        {
            "status": "picker",
            "picker": [
                {"type": "photo", "url": "https://i/1.jpg", "thumb": "https://t/1"},
                {"type": "video", "url": "https://v/2.mp4"},
            ],
            "audio": "https://a/bg.mp3",
            "audioFilename": "bg.mp3",
        },
        id="picker with audio",
    ),
    pytest.param(
        (
            200,
            PickerResponse(picker=[PickerItem(type="gif", url="https://v/3.mp4")]),
        ),
        200,
        {"status": "picker", "picker": [{"type": "gif", "url": "https://v/3.mp4"}]},
        id="picker without audio",
    ),
    pytest.param(
        (
            200,
            LocalProcessingResponse(
                type="merge",
                service="youtube",
                tunnel=["https://api/t?id=1", "https://api/t?id=2"],
                output=OutputInfo(
                    type="video/mp4",
                    filename="v.mp4",
                    metadata=FileMetadata(title="t", album_artist="a"),
                    subtitles=True,
                ),
                audio=AudioInfo(
                    copy=True, format="m4a", bitrate="128", cover=True, crop_cover=True
                ),
                isHLS=True,
            ),
        ),
        200,
        {
            "status": "local-processing",
            "type": "merge",
            "service": "youtube",
            "tunnel": ["https://api/t?id=1", "https://api/t?id=2"],
            "output": {
                "type": "video/mp4",
                "filename": "v.mp4",
                # ffmpeg metadata names, not camelCase (same as cobalt)
                "metadata": {"title": "t", "album_artist": "a"},
                "subtitles": True,
            },
            "audio": {
                "copy": True,
                "format": "m4a",
                "bitrate": "128",
                "cover": True,
                "cropCover": True,
            },
            "isHLS": True,
        },
        id="local-processing full",
    ),
    pytest.param(
        (
            200,
            LocalProcessingResponse(
                type="remux",
                service="twitter",
                tunnel=["https://api/t?id=1"],
                output=OutputInfo(type="video/mp4", filename="v.mp4"),
            ),
        ),
        200,
        {
            "status": "local-processing",
            "type": "remux",
            "service": "twitter",
            "tunnel": ["https://api/t?id=1"],
            "output": {"type": "video/mp4", "filename": "v.mp4"},
        },
        id="local-processing minimal",
    ),
    pytest.param(
        error_response(ErrorCode.LINK_UNSUPPORTED, {"service": "twitter"}),
        400,
        _error("link.unsupported", {"service": "twitter"}),
        id="error with context",
    ),
    pytest.param(
        critical_response(),
        500,
        {
            "status": "error",
            "error": {"code": "error.api.fetch.critical.core"},
            "critical": True,
        },
        id="critical error",
    ),
]


@pytest.mark.parametrize(("result", "status", "expected"), RESOLVER_CASES)
def test_post_sends_resolver_result(
    use_resolver: UseResolver,
    result: tuple[int, ResponseModel],
    status: int,
    expected: dict[str, Any],
) -> None:
    async def fake(
        request: ApiRequest, extracted: Extracted
    ) -> tuple[int, ResponseModel]:
        return result

    client = use_resolver(fake)
    response = client.post("/", content=_body(URL), headers=JSON)
    assert response.status_code == status
    assert response.json() == expected


class SpyResolver:
    """A fake resolver that remembers every call it gets."""

    def __init__(self) -> None:
        self.calls: list[tuple[ApiRequest, Extracted]] = []

    async def __call__(
        self, request: ApiRequest, extracted: Extracted
    ) -> tuple[int, ResponseModel]:
        self.calls.append((request, extracted))
        return 200, TunnelResponse(url="https://api.example/t", filename="f")


def test_resolver_gets_request_and_extracted(use_resolver: UseResolver) -> None:
    spy = SpyResolver()
    client = use_resolver(spy)
    raw = "https://x.com/u/status/1?s=20"
    body = b'{"url": "' + raw.encode() + b'", "videoQuality": "480"}'
    client.post("/", content=body, headers=JSON)
    assert len(spy.calls) == 1
    request, extracted = spy.calls[0]
    # the request arrives as sent; its options reach the resolver
    assert request.url == raw
    assert request.video_quality == "480"
    # alias (x.com) and cleaning (the query string) happened before resolving
    assert extracted == Extracted("twitter", {"user": "u", "id": "1"})


def test_resolver_not_called_when_extract_fails(use_resolver: UseResolver) -> None:
    spy = SpyResolver()
    client = use_resolver(spy)
    response = client.post("/", content=_body("https://twitter.com/u"), headers=JSON)
    assert response.json() == _error("link.unsupported", {"service": "twitter"})
    assert spy.calls == []


HMAC_KEY = b"k" * 32


def _real_resolver(
    extractors: Mapping[str, Extractor],
    store: Store | None = None,
    settings: Settings | None = None,
) -> Resolver:
    """get_resolver called by hand, outside FastAPI.

    Its other dependencies are given directly: a bare request (only used for
    base_url, which is http://testserver/), a fresh store unless the test wants
    to look inside one, a fixed HMAC key, and the default settings unless the
    test builds its own.
    """
    http_request = Request(
        {
            "type": "http",
            "scheme": "http",
            "server": ("testserver", 80),
            "root_path": "",
            "path": "/",
            "query_string": b"",
            "headers": [(b"host", b"testserver")],
        }
    )
    return get_resolver(
        extractors=extractors,
        http_request=http_request,
        store=store if store is not None else MemoryStore(),
        hmac_key=HMAC_KEY,
        settings=settings if settings is not None else Settings(),
    )


# The real resolver turns the request into ExtractOptions. Called directly with
# a spy registry, because a TikTok answer can't show the difference through
# POST /: with or without allowH265 the video ends as a tunnel link.
class SpyExtractor:
    def __init__(self) -> None:
        self.options: list[ExtractOptions] = []

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        self.options.append(options)
        return ExtractError(ErrorCode.FETCH_EMPTY)


# The request's own default (api/schemas.py), copied into ExtractOptions.
AUDIO_FORMAT: AudioFormat = "mp3"

# (request fields besides url, expected ExtractOptions)
EXTRACT_OPTIONS_CASES = [
    pytest.param(
        {},
        ExtractOptions(
            quality="1080",
            is_audio_only=False,
            full_audio=False,
            allow_h265=False,
            audio_format=AUDIO_FORMAT,
            subtitle_lang=None,
        ),
        id="defaults",
    ),
    pytest.param(
        {"allowH265": True},
        ExtractOptions(
            quality="1080",
            is_audio_only=False,
            full_audio=False,
            allow_h265=True,
            audio_format=AUDIO_FORMAT,
            subtitle_lang=None,
        ),
        id="allowH265",
    ),
    pytest.param(
        {"downloadMode": "audio", "tiktokFullAudio": True, "videoQuality": "720"},
        ExtractOptions(
            quality="720",
            is_audio_only=True,
            full_audio=True,
            allow_h265=False,
            audio_format=AUDIO_FORMAT,
            subtitle_lang=None,
        ),
        id="audio, full audio, quality",
    ),
    pytest.param(
        {"downloadMode": "mute", "allowH265": True},
        ExtractOptions(
            quality="1080",
            is_audio_only=False,
            full_audio=False,
            allow_h265=True,
            audio_format=AUDIO_FORMAT,
            subtitle_lang=None,
        ),
        id="mute is not audio-only",
    ),
    # match.js lines 76-77: "none" means no subtitles; anything else is passed
    # on unchanged (the extractor converts it, not the resolver)
    pytest.param(
        {"subtitleLang": "en"},
        ExtractOptions(
            quality="1080",
            is_audio_only=False,
            full_audio=False,
            allow_h265=False,
            audio_format=AUDIO_FORMAT,
            subtitle_lang="en",
        ),
        id="subtitleLang passed on unchanged",
    ),
    pytest.param(
        {"subtitleLang": "en-US"},
        ExtractOptions(
            quality="1080",
            is_audio_only=False,
            full_audio=False,
            allow_h265=False,
            audio_format=AUDIO_FORMAT,
            subtitle_lang="en-US",
        ),
        id="subtitleLang region kept",
    ),
    pytest.param(
        {"subtitleLang": "none"},
        ExtractOptions(
            quality="1080",
            is_audio_only=False,
            full_audio=False,
            allow_h265=False,
            audio_format=AUDIO_FORMAT,
            subtitle_lang=None,
        ),
        id="subtitleLang 'none' becomes None",
    ),
    pytest.param(
        {"subtitleLang": "None"},
        ExtractOptions(
            quality="1080",
            is_audio_only=False,
            full_audio=False,
            allow_h265=False,
            audio_format=AUDIO_FORMAT,
            subtitle_lang="None",
        ),
        id="the 'none' check is case-sensitive, like cobalt's !==",
    ),
]


@pytest.mark.parametrize(("fields", "expected"), EXTRACT_OPTIONS_CASES)
def test_resolver_builds_extract_options(
    fields: dict[str, object], expected: ExtractOptions
) -> None:
    spy = SpyExtractor()
    resolver = _real_resolver({"tiktok": spy})
    request = ApiRequest.model_validate({"url": URL, **fields})

    # asyncio.run wants a coroutine; the Resolver type only promises an Awaitable.
    async def scenario() -> None:
        await resolver(request, Extracted("tiktok", {"postId": "1"}))

    asyncio.run(scenario())
    assert spy.options == [expected]


# --- The real resolver with a picker (tunnels for items, thumbs, audio) ---------
#
# No extractor returns items yet (Twitter comes in 5b), so a fake extractor hands
# the real resolver a fixed result. The rules until Phase 5 (tunnels):
#   - no `thumb` and no `audio` (both need a tunnel in cobalt);
#   - an entry that needs a gif tunnel is sent as a plain video (its mp4);
#   - an entry that needs a proxy tunnel (alwaysProxy) rejects the whole answer.
# The JSON is compared exactly, so a stray `thumb: null` would fail the test.

PICKER_VIDEO = "https://cdn.example/v.mp4"
PICKER_PHOTO = "https://cdn.example/p.jpg"
PICKER_GIF = "https://cdn.example/g.mp4"


class FixedExtractor:
    """A fake extractor that always returns the same result."""

    def __init__(self, result: ExtractResult) -> None:
        self.result = result

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        return self.result


PICKER_RESULT = ExtractResult(
    url=PICKER_VIDEO,
    filename="twitter_1.mp4",
    audio_filename="twitter_1_audio",
    items=(
        MediaItem(type="video", url=PICKER_VIDEO),
        MediaItem(type="photo", url=PICKER_PHOTO),
        MediaItem(type="gif", url=PICKER_GIF),
    ),
)


def _record_at(store: Store, url: str) -> TunnelRecord:
    """The record behind a tunnel URL, read back the way GET /tunnel does."""
    query = dict(pair.split("=", 1) for pair in url.split("?", 1)[1].split("&"))
    record = asyncio.run(
        verify_tunnel(
            query, store=store, hmac_key=HMAC_KEY, now_ms=time.time_ns() // 1_000_000
        )
    )
    assert isinstance(record, TunnelRecord)
    return record


def _proxy(url: str, filename: str) -> TunnelPlan:
    return TunnelPlan(processing="proxy", urls=(url,), filename=filename)


# What each item of PICKER_RESULT becomes: (type, a direct URL or the plan behind
# its tunnel, the plan behind its thumbnail tunnel or None).
_PHOTO_THUMB = _proxy(PICKER_PHOTO, "twitter_1_2_thumb.jpg")
_GIF_TUNNEL = TunnelPlan(
    processing="gif", urls=(PICKER_GIF,), filename="twitter_1_3.gif"
)
_DEFAULT_PICKER = [
    ("video", PICKER_VIDEO, None),
    ("photo", PICKER_PHOTO, _PHOTO_THUMB),
    ("gif", _GIF_TUNNEL, None),
]

# (request fields besides url, expected items)
PICKER_RESPONSE_CASES = [
    pytest.param({}, _DEFAULT_PICKER, id="defaults: a gif tunnel and a photo thumb"),
    pytest.param(
        {"convertGif": False},
        [
            ("video", PICKER_VIDEO, None),
            ("photo", PICKER_PHOTO, _PHOTO_THUMB),
            ("video", PICKER_GIF, None),
        ],
        id="convertGif off: a direct video",
    ),
    pytest.param(
        {"alwaysProxy": True},
        [
            ("video", _proxy(PICKER_VIDEO, "twitter_1_1.mp4"), None),
            ("photo", _proxy(PICKER_PHOTO, "twitter_1_2.jpg"), _PHOTO_THUMB),
            ("gif", _GIF_TUNNEL, None),
        ],
        id="alwaysProxy: photos and videos become proxy tunnels",
    ),
    pytest.param(
        {"localProcessing": "forced"}, _DEFAULT_PICKER, id="forced leaves it alone"
    ),
    pytest.param(
        {"localProcessing": "preferred"},
        _DEFAULT_PICKER,
        id="preferred leaves it alone",
    ),
    pytest.param(
        {"downloadMode": "audio"}, _DEFAULT_PICKER, id="picker beats downloadMode audio"
    ),
    pytest.param(
        {"downloadMode": "mute"}, _DEFAULT_PICKER, id="picker beats downloadMode mute"
    ),
]


@pytest.mark.parametrize(("fields", "expected"), PICKER_RESPONSE_CASES)
def test_resolver_sends_a_picker(
    fields: dict[str, object],
    expected: list[tuple[str, str | TunnelPlan, TunnelPlan | None]],
) -> None:
    store = MemoryStore()
    resolver = _real_resolver({"twitter": FixedExtractor(PICKER_RESULT)}, store)
    status, body = _resolve(resolver, fields)
    assert status == 200
    assert isinstance(body, PickerResponse)
    assert body.audio is None
    assert body.audio_filename is None
    assert len(body.picker) == len(expected)
    for item, (item_type, target, thumb_plan) in zip(
        body.picker, expected, strict=True
    ):
        assert item.type == item_type
        if isinstance(target, TunnelPlan):
            record = _record_at(store, item.url)
            assert record == TunnelRecord(plan=target, service="twitter")
        else:
            assert item.url == target
        if thumb_plan is None:
            assert item.thumb is None
        else:
            assert item.thumb is not None
            assert _record_at(store, item.thumb).plan == thumb_plan


def test_resolver_picker_thumbnails_are_always_proxied() -> None:
    result = ExtractResult(
        url="",
        filename="ig_1",
        audio_filename="ig_1_audio",
        items=(
            MediaItem(
                type="video", url=PICKER_VIDEO, thumb="https://cdn.example/t.jpg"
            ),
        ),
    )
    store = MemoryStore()
    resolver = _real_resolver({"twitter": FixedExtractor(result)}, store)
    _, body = _resolve(resolver)
    assert isinstance(body, PickerResponse)
    assert body.picker[0].url == PICKER_VIDEO
    assert body.picker[0].thumb is not None
    assert _record_at(store, body.picker[0].thumb).plan == _proxy(
        "https://cdn.example/t.jpg", "ig_1_1_thumb.jpg"
    )


def test_resolver_picker_audio_is_a_tunnel() -> None:
    # A picker with a background track (TikTok photos): the audio plan becomes a
    # tunnel, and the answer carries its URL and filename (cobalt createResponse).
    result = ExtractResult(
        url="https://cdn.example/music.mp3",
        filename="",
        audio_filename="tiktok_u_1_audio",
        is_audio_only=True,
        best_audio="mp3",
        headers={"cookie": "c=1"},
        items=(
            MediaItem(type="photo", url=PICKER_PHOTO),
            MediaItem(type="photo", url=PICKER_PHOTO + "?2"),
        ),
    )
    store = MemoryStore()
    resolver = _real_resolver({"twitter": FixedExtractor(result)}, store)
    status, body = _resolve(resolver, {"audioFormat": "best"})
    assert status == 200
    assert isinstance(body, PickerResponse)
    assert body.audio_filename == "tiktok_u_1_audio.mp3"
    assert body.audio is not None
    record = _record_at(store, body.audio)
    assert record.plan.processing == "proxy"
    assert record.plan.urls == ("https://cdn.example/music.mp3",)
    assert record.plan.filename == "tiktok_u_1_audio.mp3"
    assert record.headers == {"cookie": "c=1"}


# --- the resolver hands out tunnel links (Phase 5, item 4) ---------------------------

PROXY_CDN = "https://cdn.example/video.mp4"
PROXY_RESULT = ExtractResult(
    url=PROXY_CDN,
    filename="twitter_1.mp4",
    audio_filename="twitter_1_audio",
    needs_proxy=True,
    headers={"cookie": "c=1"},
)


def _resolve(
    resolver: Resolver, fields: dict[str, object] | None = None
) -> tuple[int, ResponseModel]:
    request = ApiRequest.model_validate({"url": URL, **(fields or {})})

    async def scenario() -> tuple[int, ResponseModel]:
        return await resolver(request, Extracted("twitter", {"user": "u", "id": "1"}))

    return asyncio.run(scenario())


def test_proxy_plan_gives_a_tunnel_response() -> None:
    status, body = _resolve(_real_resolver({"twitter": FixedExtractor(PROXY_RESULT)}))
    assert status == 200
    assert isinstance(body, TunnelResponse)
    assert body.url.startswith("http://testserver/tunnel?id=")
    assert body.filename == "twitter_1.mp4"


def test_tunnel_response_as_json(use_resolver: UseResolver) -> None:
    client = use_resolver(_real_resolver({"twitter": FixedExtractor(PROXY_RESULT)}))
    response = client.post("/", content=_body(URL), headers=JSON)
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"status", "url", "filename"}
    assert body["status"] == "tunnel"
    assert body["filename"] == "twitter_1.mp4"


def test_tunnel_link_holds_plan_service_and_headers() -> None:
    store = MemoryStore()
    resolver = _real_resolver({"twitter": FixedExtractor(PROXY_RESULT)}, store)
    _, body = _resolve(resolver)
    assert isinstance(body, TunnelResponse)
    query = dict(pair.split("=", 1) for pair in body.url.split("?", 1)[1].split("&"))
    record = asyncio.run(
        verify_tunnel(
            query, store=store, hmac_key=HMAC_KEY, now_ms=time.time_ns() // 1_000_000
        )
    )
    assert record == TunnelRecord(
        plan=TunnelPlan(
            processing="proxy", urls=(PROXY_CDN,), filename="twitter_1.mp4"
        ),
        service="twitter",
        headers={"cookie": "c=1"},
    )


def test_always_proxy_turns_a_redirect_into_a_tunnel() -> None:
    redirect_result = ExtractResult(
        url=PROXY_CDN, filename="twitter_1.mp4", audio_filename="twitter_1_audio"
    )
    resolver = _real_resolver({"twitter": FixedExtractor(redirect_result)})
    status, plain = _resolve(resolver)
    assert isinstance(plain, RedirectResponse)
    status, proxied = _resolve(resolver, {"alwaysProxy": True})
    assert status == 200
    assert isinstance(proxied, TunnelResponse)


def _stored_record(store: Store, body: ResponseModel) -> TunnelRecord | None:
    """The record behind a tunnel response, read back the way GET /tunnel does."""
    assert isinstance(body, TunnelResponse)
    query = dict(pair.split("=", 1) for pair in body.url.split("?", 1)[1].split("&"))
    record = asyncio.run(
        verify_tunnel(
            query, store=store, hmac_key=HMAC_KEY, now_ms=time.time_ns() // 1_000_000
        )
    )
    return record if isinstance(record, TunnelRecord) else None


# Phase 6, item 2: merge and remux plans now get a tunnel (ADR 0014).
FFMPEG_AUDIO = "https://cdn.example/a.m4a"
FFMPEG_SUBS = "https://cdn.example/s.vtt"

# (extract result, expected plan in the stored record)
FFMPEG_TUNNEL_CASES = [
    pytest.param(
        ExtractResult(
            url=PROXY_CDN,
            filename="f.mp4",
            audio_filename="f_audio",
            audio_url=FFMPEG_AUDIO,
        ),
        TunnelPlan(
            processing="merge", urls=(PROXY_CDN, FFMPEG_AUDIO), filename="f.mp4"
        ),
        id="merge",
    ),
    pytest.param(
        ExtractResult(
            url=PROXY_CDN,
            filename="f.mp4",
            audio_filename="f_audio",
            subtitles_url=FFMPEG_SUBS,
        ),
        TunnelPlan(
            processing="remux",
            urls=(PROXY_CDN,),
            filename="f.mp4",
            subtitles_url=FFMPEG_SUBS,
        ),
        id="remux for subtitles keeps the subtitles url",
    ),
    pytest.param(
        ExtractResult(
            url=PROXY_CDN, filename="f.mp4", audio_filename="f_audio", needs_remux=True
        ),
        TunnelPlan(processing="remux", urls=(PROXY_CDN,), filename="f.mp4"),
        id="remux for needs_remux",
    ),
]


@pytest.mark.parametrize(("result", "expected_plan"), FFMPEG_TUNNEL_CASES)
def test_merge_and_remux_plans_give_a_tunnel(
    result: ExtractResult, expected_plan: TunnelPlan
) -> None:
    store = MemoryStore()
    resolver = _real_resolver({"twitter": FixedExtractor(result)}, store)
    status, body = _resolve(resolver)
    assert status == 200
    assert isinstance(body, TunnelResponse)
    assert body.filename == "f.mp4"
    assert _stored_record(store, body) == TunnelRecord(
        plan=expected_plan, service="twitter", headers=result.headers
    )


# Phase 6, item 3a: a mute plan gets a tunnel too, with "_mute" in its name.
def test_mute_plan_gives_a_tunnel() -> None:
    result = ExtractResult(
        url=PROXY_CDN,
        filename="f.mp4",
        audio_filename="f_audio",
        subtitles_url=FFMPEG_SUBS,
    )
    store = MemoryStore()
    resolver = _real_resolver({"twitter": FixedExtractor(result)}, store)
    status, body = _resolve(resolver, {"downloadMode": "mute"})
    assert status == 200
    assert isinstance(body, TunnelResponse)
    assert body.filename == "f_mute.mp4"
    assert _stored_record(store, body) == TunnelRecord(
        plan=TunnelPlan(
            processing="mute",
            urls=(PROXY_CDN,),
            filename="f_mute.mp4",
            subtitles_url=FFMPEG_SUBS,
        ),
        service="twitter",
        headers=result.headers,
    )


# Phase 6, item 3b: an audio plan gets a tunnel, with its settings in the record.
# (request fields, expected plan in the stored record)
AUDIO_TUNNEL_CASES = [
    pytest.param(
        {"downloadMode": "audio"},
        TunnelPlan(
            processing="audio",
            urls=(PROXY_CDN,),
            filename="f_audio.mp3",
            audio=AudioSettings(format="mp3", bitrate="128", copy=False),
        ),
        id="defaults: mp3 at 128",
    ),
    pytest.param(
        {"downloadMode": "audio", "audioFormat": "opus", "audioBitrate": "64"},
        TunnelPlan(
            processing="audio",
            urls=(PROXY_CDN,),
            filename="f_audio.opus",
            audio=AudioSettings(format="opus", bitrate="64", copy=False),
        ),
        id="opus at 64",
    ),
    pytest.param(
        {"downloadMode": "audio", "audioFormat": "best"},
        TunnelPlan(
            processing="audio",
            urls=(PROXY_CDN,),
            filename="f_audio.m4a",
            audio=AudioSettings(format="m4a", bitrate="128", copy=True),
        ),
        id="best without a hint: m4a copy",
    ),
]


@pytest.mark.parametrize(("fields", "expected_plan"), AUDIO_TUNNEL_CASES)
def test_audio_plan_gives_a_tunnel(
    fields: dict[str, object], expected_plan: TunnelPlan
) -> None:
    result = ExtractResult(url=PROXY_CDN, filename="f.mp4", audio_filename="f_audio")
    store = MemoryStore()
    resolver = _real_resolver({"twitter": FixedExtractor(result)}, store)
    status, body = _resolve(resolver, fields)
    assert status == 200
    assert isinstance(body, TunnelResponse)
    assert body.filename == expected_plan.filename
    assert _stored_record(store, body) == TunnelRecord(
        plan=expected_plan, service="twitter", headers=result.headers
    )


# Phase 6, item 4: a gif plan gets a tunnel, with ".gif" in its name.
def test_gif_plan_gives_a_tunnel() -> None:
    result = ExtractResult(
        url=PROXY_CDN, filename="f.mp4", audio_filename="f_audio", is_gif=True
    )
    store = MemoryStore()
    resolver = _real_resolver({"twitter": FixedExtractor(result)}, store)
    status, body = _resolve(resolver)
    assert status == 200
    assert isinstance(body, TunnelResponse)
    assert body.filename == "f.gif"
    assert _stored_record(store, body) == TunnelRecord(
        plan=TunnelPlan(processing="gif", urls=(PROXY_CDN,), filename="f.gif"),
        service="twitter",
        headers=result.headers,
    )


def test_gif_without_conversion_is_not_a_gif_tunnel() -> None:
    # convertGif off: the gif branch is skipped and the mp4 is a plain redirect.
    result = ExtractResult(
        url=PROXY_CDN, filename="f.mp4", audio_filename="f_audio", is_gif=True
    )
    store = MemoryStore()
    resolver = _real_resolver({"twitter": FixedExtractor(result)}, store)
    status, body = _resolve(resolver, {"convertGif": False})
    assert status == 200
    assert body == RedirectResponse(url=PROXY_CDN, filename="f.mp4")
    assert len(store) == 0


# Only local processing still answers tunnel_unsupported (ADR 0005); gif left this
# list in item 4. Every ProcessingType is tunneled now.
# (extract result, request fields)
STILL_UNSUPPORTED_CASES = [
    pytest.param(
        PROXY_RESULT,
        {"localProcessing": "forced"},
        id="local processing plan",
    ),
]


@pytest.mark.parametrize(("result", "fields"), STILL_UNSUPPORTED_CASES)
def test_ffmpeg_plans_still_need_phase_6(
    result: ExtractResult, fields: dict[str, object]
) -> None:
    store = MemoryStore()
    resolver = _real_resolver({"twitter": FixedExtractor(result)}, store)
    status, body = _resolve(resolver, fields)
    assert (status, body) == error_response(ApiErrorCode.TUNNEL_UNSUPPORTED)
    assert len(store) == 0  # nothing was stored for a link we didn't hand out


# --- settings (Phase 7, item 1) -------------------------------------------------------
#
# Each test sets its variables first and then starts the app with `with
# TestClient(app)`, because the lifespan reads the environment once, at startup.
# tests/conftest.py clears the variables before every test.


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., TestClient]]:
    """Give the test a function that sets variables, then starts the app."""
    with ExitStack() as stack:

        def start(**variables: str) -> TestClient:
            for name, value in variables.items():
                monkeypatch.setenv(name, value)
            return stack.enter_context(TestClient(app))

        yield start


def test_disabled_service_gives_service_disabled(
    started: Callable[..., TestClient],
) -> None:
    # cobalt: extract() checks `enabledServices.has(host)` (processing/url.js
    # lines 192-203), and env.enabledServices comes from DISABLED_SERVICES.
    c = started(DISABLED_SERVICES="twitter")
    response = c.post("/", content=_body(URL), headers=JSON)
    assert response.status_code == 400
    assert response.json() == _error("service.disabled")


def test_other_services_still_work_when_one_is_disabled(
    started: Callable[..., TestClient],
) -> None:
    c = started(DISABLED_SERVICES="tiktok")
    response = c.post("/", content=_body(URL), headers=JSON)
    assert response.status_code == 200
    assert response.json() == _stub("twitter", user="u", id="1")


def test_disabled_check_runs_before_the_resolver(
    started: Callable[..., TestClient],
) -> None:
    calls: list[Extracted] = []

    async def spy(
        request: ApiRequest, extracted: Extracted
    ) -> tuple[int, ResponseModel]:
        calls.append(extracted)
        return await _stub_resolver(request, extracted)

    app.dependency_overrides[get_resolver] = lambda: spy
    c = started(DISABLED_SERVICES="twitter")
    c.post("/", content=_body(URL), headers=JSON)
    assert calls == []


def test_instance_info_lists_only_enabled_services(
    started: Callable[..., TestClient],
) -> None:
    # cobalt: `services: [...env.enabledServices]` (core/api.js line 58). The
    # order stays the order of SERVICES.
    c = started(DISABLED_SERVICES="youtube,tiktok")
    assert _instance_info(c)["cobalt"]["services"] == [
        key for key in SERVICES if key not in ("youtube", "tiktok")
    ]


def test_instance_info_shows_the_api_url(started: Callable[..., TestClient]) -> None:
    # cobalt: `url: env.apiURL` (core/api.js line 55). HttpUrl adds the "/".
    c = started(API_URL="https://dl.example.com")
    assert _instance_info(c)["cobalt"]["url"] == "https://dl.example.com/"


def test_instance_info_url_is_empty_without_api_url(client: TestClient) -> None:
    assert _instance_info(client)["cobalt"]["url"] == ""


def test_instance_info_start_time_does_not_change_between_starts() -> None:
    # Only the settings part is built per request; the start time is still fixed
    # when the module is imported.
    with TestClient(app) as c:
        first = _instance_info(c)["cobalt"]["startTime"]
    with TestClient(app) as c:
        second = _instance_info(c)["cobalt"]["startTime"]
    assert first == second


def _settings(monkeypatch: pytest.MonkeyPatch, **variables: str) -> Settings:
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    return Settings()


def test_tunnel_links_use_api_url(monkeypatch: pytest.MonkeyPatch) -> None:
    # cobalt builds every tunnel link from API_URL (stream/manage.js line 59),
    # not from the request, which can carry the wrong host behind a proxy.
    settings = _settings(monkeypatch, API_URL="https://dl.example.com")
    resolver = _real_resolver(
        {"twitter": FixedExtractor(PROXY_RESULT)}, settings=settings
    )
    _, body = _resolve(resolver)
    assert isinstance(body, TunnelResponse)
    assert body.url.startswith("https://dl.example.com/tunnel?id=")


def test_tunnel_links_keep_the_api_url_path(monkeypatch: pytest.MonkeyPatch) -> None:
    # A small deviation: cobalt's `new URL('/tunnel', apiURL)` drops a path, so
    # https://example.com/media/ would give https://example.com/tunnel. We keep
    # it, so the API can live under a path behind a reverse proxy (ADR 0018).
    settings = _settings(monkeypatch, API_URL="https://example.com/media/")
    resolver = _real_resolver(
        {"twitter": FixedExtractor(PROXY_RESULT)}, settings=settings
    )
    _, body = _resolve(resolver)
    assert isinstance(body, TunnelResponse)
    assert body.url.startswith("https://example.com/media/tunnel?id=")


def test_tunnel_links_use_the_request_without_api_url() -> None:
    _, body = _resolve(_real_resolver({"twitter": FixedExtractor(PROXY_RESULT)}))
    assert isinstance(body, TunnelResponse)
    assert body.url.startswith("http://testserver/tunnel?id=")


@pytest.mark.parametrize("seconds", [90, 300])
def test_tunnel_links_use_the_tunnel_lifespan(
    monkeypatch: pytest.MonkeyPatch, seconds: int
) -> None:
    # cobalt: `new Date().getTime() + env.streamLifespan * 1000` (stream/manage.js
    # line 25).
    settings = _settings(monkeypatch, TUNNEL_LIFESPAN=str(seconds))
    resolver = _real_resolver(
        {"twitter": FixedExtractor(PROXY_RESULT)}, settings=settings
    )
    before = time.time_ns() // 1_000_000
    _, body = _resolve(resolver)
    after = time.time_ns() // 1_000_000
    assert isinstance(body, TunnelResponse)
    exp = int(parse_qs(urlsplit(body.url).query)["exp"][0])
    assert before + seconds * 1000 <= exp <= after + seconds * 1000


# --- client IP behind a reverse proxy (Phase 7, item 2b) -----------------------------
#
# cobalt: `app.set('trust proxy', ['loopback', 'uniquelocal'])` (core/api.js line
# 112). X-Forwarded-For is read only when the TCP peer is one of those ranges, and
# then from the right, skipping trusted entries. TestClient's `client=` sets the
# peer; a temporary route echoes what the app ended up with.

type ClientFrom = Callable[[str], TestClient]


@pytest.fixture
def client_from() -> Iterator[ClientFrom]:
    """Add GET /_test_ip, then give the test a function: peer address -> client."""

    async def echo_ip(request: Request) -> dict[str, str]:
        assert request.client is not None
        # base_url is what tunnel links are built from when API_URL is not set.
        return {"host": request.client.host, "base_url": str(request.base_url)}

    app.add_api_route("/_test_ip", echo_ip, methods=["GET"])
    try:
        with ExitStack() as stack:

            def make(peer: str) -> TestClient:
                return stack.enter_context(TestClient(app, client=(peer, 50000)))

            yield make
    finally:
        app.router.routes.pop()


def test_trusted_proxies_match_cobalt() -> None:
    # Express's proxy-addr: "loopback" and "uniquelocal" ("linklocal" is not used).
    assert TRUSTED_PROXIES == (
        "127.0.0.0/8",
        "::1/128",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "fc00::/7",
    )


# (peer, X-Forwarded-For or None, expected request.client.host)
CLIENT_IP_CASES = [
    pytest.param(
        "203.0.113.9", "1.2.3.4", "203.0.113.9", id="public-peer-spoof-ignored"
    ),
    pytest.param("127.0.0.1", "1.2.3.4", "1.2.3.4", id="loopback-v4"),
    pytest.param("::1", "1.2.3.4", "1.2.3.4", id="loopback-v6"),
    pytest.param("10.0.0.2", "1.2.3.4", "1.2.3.4", id="10/8"),
    pytest.param("172.16.0.1", "1.2.3.4", "1.2.3.4", id="172.16/12-low-edge"),
    pytest.param("172.31.255.255", "1.2.3.4", "1.2.3.4", id="172.16/12-high-edge"),
    pytest.param("172.32.0.1", "1.2.3.4", "172.32.0.1", id="just-outside-172.16/12"),
    pytest.param("192.168.1.1", "1.2.3.4", "1.2.3.4", id="192.168/16"),
    pytest.param("fd12::1", "1.2.3.4", "1.2.3.4", id="fc00::/7-covers-fd"),
    pytest.param("169.254.1.1", "1.2.3.4", "169.254.1.1", id="link-local-not-trusted"),
    pytest.param("10.0.0.2", "6.6.6.6, 1.2.3.4", "1.2.3.4", id="forged-left-entry"),
    pytest.param("10.0.0.2", "1.2.3.4, 192.168.1.5", "1.2.3.4", id="two-proxies"),
    pytest.param("10.0.0.2", "2001:db8::1", "2001:db8::1", id="ipv6-client"),
    pytest.param("10.0.0.2", None, "10.0.0.2", id="no-header"),
]


@pytest.mark.parametrize(("peer", "forwarded_for", "expected"), CLIENT_IP_CASES)
def test_client_ip_behind_a_proxy(
    client_from: ClientFrom, peer: str, forwarded_for: str | None, expected: str
) -> None:
    headers = {} if forwarded_for is None else {"x-forwarded-for": forwarded_for}
    response = client_from(peer).get("/_test_ip", headers=headers)
    assert response.status_code == 200
    assert response.json()["host"] == expected


def test_trusted_proxy_sets_the_scheme(client_from: ClientFrom) -> None:
    # A TLS proxy talks plain HTTP to us; X-Forwarded-Proto keeps tunnel links https.
    response = client_from("10.0.0.2").get(
        "/_test_ip", headers={"x-forwarded-proto": "https"}
    )
    assert response.json()["base_url"] == "https://testserver/"


def test_untrusted_peer_cannot_set_the_scheme(client_from: ClientFrom) -> None:
    response = client_from("203.0.113.9").get(
        "/_test_ip", headers={"x-forwarded-proto": "https"}
    )
    assert response.json()["base_url"] == "http://testserver/"


def test_proxy_middleware_is_the_outermost_layer() -> None:
    # Starlette puts the last added middleware first in user_middleware, and that
    # one runs first. The IP must be fixed before any other layer (the 2c limiter)
    # reads it.
    # `cls` is typed as a factory Protocol, which mypy says can never be this
    # class; widening it to `object` allows the identity check.
    outermost: object = app.user_middleware[0].cls
    assert outermost is ProxyHeadersMiddleware


# --- rate limiting on the routes (Phase 7, item 2c) -----------------------------------
#
# cobalt: `app.post('/', apiLimiter)` (core/api.js line 195) and
# `app.get('/tunnel', apiTunnelLimiter, ...)` (line 288). express-rate-limit sets the
# draft-6 headers on every limited response, adds Retry-After on a 429, and counts a
# blocked request too. Our order is: proxy headers -> header and body check -> rate
# limit -> route (decision 2), so a request rejected by _check_headers isn't counted.
#
# One lifespan per test (one store, one salt). Extra peers are bare TestClients:
# without `with` they skip the lifespan, so they share the first client's app.state
# instead of replacing its store.

# Small and all different, so a header that mixes them up fails.
API_WINDOW, API_MAX = 30, 2
TUNNEL_WINDOW, TUNNEL_MAX = 45, 3

type Peer = Callable[[str], TestClient]


@pytest.fixture
def small_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RATELIMIT_WINDOW", str(API_WINDOW))
    monkeypatch.setenv("RATELIMIT_MAX", str(API_MAX))
    monkeypatch.setenv("TUNNEL_RATELIMIT_WINDOW", str(TUNNEL_WINDOW))
    monkeypatch.setenv("TUNNEL_RATELIMIT_MAX", str(TUNNEL_MAX))


@pytest.fixture
def peer(small_limits: None) -> Iterator[Peer]:
    """Run the lifespan once, then give the test a function: address -> client."""
    with TestClient(app):
        yield lambda address: TestClient(app, client=(address, 50000))


def _post(c: TestClient, headers: Mapping[str, str] | None = None) -> Any:
    # The stub resolver answers 200 without any network call.
    return c.post("/", json={"url": URL}, headers={**JSON, **(headers or {})})


def _tunnel(c: TestClient, headers: Mapping[str, str] | None = None) -> Any:
    # No query: verify_tunnel answers 400 without touching the store or ffmpeg.
    return c.get("/tunnel", headers=headers or {})


def _limit_headers(response: Any) -> dict[str, str]:
    return {
        name: response.headers[name]
        for name in (
            "ratelimit-policy",
            "ratelimit-limit",
            "ratelimit-remaining",
            "ratelimit-reset",
        )
        if name in response.headers
    }


# ... POST / -------------------------------------------------------------------------


def test_allowed_posts_carry_the_draft_6_headers(peer: Peer) -> None:
    c = peer("203.0.113.1")
    first, second = _post(c), _post(c)
    assert first.status_code == second.status_code == 200
    assert _limit_headers(first) == {
        "ratelimit-policy": "2;w=30",
        "ratelimit-limit": "2",
        "ratelimit-remaining": "1",
        "ratelimit-reset": "30",
    }
    assert _limit_headers(second)["ratelimit-remaining"] == "0"
    assert "retry-after" not in first.headers


def test_post_over_the_limit_is_429_rate_exceeded(peer: Peer) -> None:
    c = peer("203.0.113.1")
    for _ in range(API_MAX):
        _post(c)
    response = _post(c)
    assert response.status_code == 429
    # context.limit is the window (30), not the max (2): cobalt's handleRateExceeded.
    assert response.json() == {
        "status": "error",
        "error": {"code": "error.api.rate_exceeded", "context": {"limit": 30}},
    }
    assert response.headers["retry-after"] == "30"
    assert _limit_headers(response) == {
        "ratelimit-policy": "2;w=30",
        "ratelimit-limit": "2",
        "ratelimit-remaining": "0",
        "ratelimit-reset": "30",
    }


def test_blocked_requests_keep_being_blocked(peer: Peer) -> None:
    c = peer("203.0.113.1")
    statuses = [_post(c).status_code for _ in range(5)]
    assert statuses == [200, 200, 429, 429, 429]


def test_blocked_post_never_reaches_the_route(peer: Peer) -> None:
    calls: list[str] = []

    async def counting(
        request: ApiRequest, extracted: Extracted
    ) -> tuple[int, ResponseModel]:
        calls.append(extracted.service)
        return await _stub_resolver(request, extracted)

    app.dependency_overrides[get_resolver] = lambda: counting
    c = peer("203.0.113.1")
    for _ in range(4):
        _post(c)
    assert calls == ["twitter", "twitter"]


# ... GET /tunnel --------------------------------------------------------------------


def test_tunnel_responses_carry_the_tunnel_headers(peer: Peer) -> None:
    response = _tunnel(peer("203.0.113.1"))
    assert response.status_code == 400  # the route ran: no query
    assert _limit_headers(response) == {
        "ratelimit-policy": "3;w=45",
        "ratelimit-limit": "3",
        "ratelimit-remaining": "2",
        "ratelimit-reset": "45",
    }


def test_tunnel_over_the_limit_is_a_bare_429(peer: Peer) -> None:
    c = peer("203.0.113.1")
    for _ in range(TUNNEL_MAX):
        assert _tunnel(c).status_code == 400
    response = _tunnel(c)
    # cobalt: `handler: (_, res) => res.sendStatus(429)`. Express's sendStatus
    # writes "Too Many Requests" as a text body; we send no body at all.
    assert response.status_code == 429
    assert response.content == b""
    assert response.headers["retry-after"] == "45"
    assert _limit_headers(response)["ratelimit-remaining"] == "0"


def test_api_and_tunnel_count_separately(peer: Peer) -> None:
    c = peer("203.0.113.1")
    for _ in range(API_MAX + 1):
        _post(c)
    assert _post(c).status_code == 429
    tunnel = _tunnel(c)
    assert tunnel.status_code == 400
    assert _limit_headers(tunnel)["ratelimit-remaining"] == "2"


def test_tunnel_limit_does_not_block_post(peer: Peer) -> None:
    c = peer("203.0.113.1")
    for _ in range(TUNNEL_MAX + 1):
        _tunnel(c)
    assert _tunnel(c).status_code == 429
    assert _post(c).status_code == 200


# ... what is not limited ------------------------------------------------------------


def test_get_root_is_not_limited(peer: Peer) -> None:
    c = peer("203.0.113.1")
    responses = [c.get("/") for _ in range(10)]
    assert all(r.status_code == 200 for r in responses)
    assert all(_limit_headers(r) == {} for r in responses)


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [
        pytest.param("GET", "/nothing-here", 404, id="unknown path"),
        pytest.param("POST", "/tunnel", 405, id="POST /tunnel"),
        pytest.param("HEAD", "/tunnel", 405, id="HEAD /tunnel"),
    ],
)
def test_unlimited_requests_get_no_headers(
    peer: Peer, method: str, path: str, status: int
) -> None:
    c = peer("203.0.113.1")
    for _ in range(5):
        response = c.request(method, path)
        assert response.status_code == status
        assert _limit_headers(response) == {}


# ... who counts as one client -------------------------------------------------------


def test_different_ips_count_separately(peer: Peer) -> None:
    a, b = peer("203.0.113.1"), peer("203.0.113.2")
    for _ in range(API_MAX):
        _post(a)
    assert _post(a).status_code == 429
    assert _post(b).status_code == 200


def test_ipv6_addresses_in_one_slash_56_share_a_limit(peer: Peer) -> None:
    _post(peer("2001:db8:0:1::1"))
    _post(peer("2001:db8:0:ff::2"))
    assert _post(peer("2001:db8:0:42::3")).status_code == 429
    # 2001:db8:0:100:: starts the next /56.
    assert _post(peer("2001:db8:0:100::1")).status_code == 200


def test_ipv4_mapped_peer_shares_the_ipv4_limit(peer: Peer) -> None:
    for _ in range(API_MAX):
        _post(peer("198.51.100.7"))
    assert _post(peer("::ffff:198.51.100.7")).status_code == 429


def test_users_behind_a_trusted_proxy_count_separately(peer: Peer) -> None:
    proxy = peer("10.0.0.2")
    _post(proxy, {"x-forwarded-for": "198.51.100.1"})
    _post(proxy, {"x-forwarded-for": "198.51.100.1"})
    assert _post(proxy, {"x-forwarded-for": "198.51.100.1"}).status_code == 429
    other = _post(proxy, {"x-forwarded-for": "198.51.100.2"})
    assert other.status_code == 200
    assert _limit_headers(other)["ratelimit-remaining"] == "1"


def test_forged_forwarded_for_does_not_escape_the_limit(peer: Peer) -> None:
    # A public peer is not a trusted proxy, so its X-Forwarded-For is ignored.
    c = peer("203.0.113.9")
    statuses = [
        _post(c, {"x-forwarded-for": f"198.51.100.{n}"}).status_code for n in range(3)
    ]
    assert statuses == [200, 200, 429]


def test_garbage_from_a_trusted_proxy_is_still_limited(peer: Peer) -> None:
    # uvicorn copies the entry as it is; group_ip gives None; client_group keeps
    # the raw string (decision 1). cobalt's ipaddr.parse would throw here.
    proxy = peer("10.0.0.2")
    statuses = [
        _post(proxy, {"x-forwarded-for": "garbage"}).status_code for _ in range(3)
    ]
    assert statuses == [200, 200, 429]


def test_testclient_default_peer_is_still_limited(small_limits: None) -> None:
    # TestClient's peer is "testclient", which is not an IP address.
    with TestClient(app) as c:
        statuses = [_post(c).status_code for _ in range(3)]
    assert statuses == [200, 200, 429]


# ... order against _check_headers (decision 2) --------------------------------------


def test_bad_accept_header_is_not_counted(peer: Peer) -> None:
    c = peer("203.0.113.1")
    for _ in range(5):
        rejected = _post(c, {"accept": "text/html"})
        assert rejected.json()["error"]["code"] == "error.api.header.accept"
        assert _limit_headers(rejected) == {}
    response = _post(c)
    assert response.status_code == 200
    assert _limit_headers(response)["ratelimit-remaining"] == "1"


def test_oversized_body_is_not_counted(peer: Peer) -> None:
    # cobalt counts it (express.json runs after apiLimiter); we reject it earlier.
    c = peer("203.0.113.1")
    big = json.dumps({"url": "x" * 1100})
    for _ in range(5):
        rejected = c.post("/", content=big, headers=JSON)
        assert rejected.json()["error"]["code"] == "error.api.invalid_body"
        assert _limit_headers(rejected) == {}
    assert _limit_headers(_post(c))["ratelimit-remaining"] == "1"


def test_invalid_body_is_counted(peer: Peer) -> None:
    # Body validation happens in the route, after the limiter, as in cobalt.
    c = peer("203.0.113.1")
    rejected = c.post("/", content="not json", headers=JSON)
    assert rejected.status_code == 400
    assert _limit_headers(rejected)["ratelimit-remaining"] == "1"
    assert _limit_headers(_post(c))["ratelimit-remaining"] == "0"


# ... the window ---------------------------------------------------------------------


def test_the_window_resets(peer: Peer) -> None:
    now = [1000.0]
    app.state.rate_limit_store = MemoryRateLimitStore(clock=lambda: now[0])
    c = peer("203.0.113.1")
    for _ in range(API_MAX):
        _post(c)

    blocked = _post(c)
    assert blocked.status_code == 429
    assert blocked.headers["retry-after"] == "30"

    now[0] += 10
    later = _post(c)
    assert later.status_code == 429
    assert later.headers["retry-after"] == "20"
    assert _limit_headers(later)["ratelimit-reset"] == "20"

    now[0] += 20  # the window that started at 1000 ends at 1030
    fresh = _post(c)
    assert fresh.status_code == 200
    assert _limit_headers(fresh)["ratelimit-remaining"] == "1"
    assert _limit_headers(fresh)["ratelimit-reset"] == "30"


# ... the key ------------------------------------------------------------------------


class _RecordingStore:
    """A RateLimitStore that remembers every call and always answers one hit."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    async def hit(self, key: str, window_seconds: int) -> Hit:
        self.calls.append((key, window_seconds))
        return Hit(count=1, reset_after=float(window_seconds))


def test_the_key_is_the_rule_name_and_the_hashed_group(peer: Peer) -> None:
    store = _RecordingStore()
    app.state.rate_limit_store = store
    salt = app.state.rate_salt
    _post(peer("2001:db8:0:1::1"))
    _tunnel(peer("198.51.100.7"))
    assert store.calls == [
        (f"api:{rate_key('2001:db8::', salt=salt)}", API_WINDOW),
        (f"tunnel:{rate_key('198.51.100.7', salt=salt)}", TUNNEL_WINDOW),
    ]


def test_the_key_does_not_contain_the_ip(peer: Peer) -> None:
    store = _RecordingStore()
    app.state.rate_limit_store = store
    _post(peer("198.51.100.7"))
    [(key, _)] = store.calls
    assert "198.51.100.7" not in key


def test_a_missing_client_is_limited_as_unknown(peer: Peer) -> None:
    # request.client is None when the server gives no peer (a unix socket, say).
    store = _RecordingStore()
    app.state.rate_limit_store = store

    async def no_client_app(scope: Any, receive: Any, send: Any) -> None:
        await app({**scope, "client": None}, receive, send)

    _post(TestClient(no_client_app))
    [(key, _)] = store.calls
    assert key == f"api:{rate_key('unknown', salt=app.state.rate_salt)}"


# ... defaults and the lifespan ------------------------------------------------------


def test_default_limits_on_the_routes(client: TestClient) -> None:
    assert _limit_headers(_post(client))["ratelimit-policy"] == "20;w=60"
    assert _limit_headers(_tunnel(client))["ratelimit-policy"] == "40;w=60"


def test_lifespan_creates_the_store_and_the_salt() -> None:
    with TestClient(app):
        assert isinstance(app.state.rate_limit_store, MemoryRateLimitStore)
        assert isinstance(app.state.rate_salt, bytes)
        assert len(app.state.rate_salt) == RATE_SALT_BYTES


def test_each_startup_starts_counting_again(small_limits: None) -> None:
    with TestClient(app) as c:
        for _ in range(API_MAX):
            _post(c)
        assert _post(c).status_code == 429
        first_salt = app.state.rate_salt
    with TestClient(app) as c:
        assert _post(c).status_code == 200
        # A new random salt per start, like cobalt's rateSalt.
        assert app.state.rate_salt != first_salt


# RATE_SALT (Phase 8, item 3b): the salt comes from the setting when it is set.
RATE_SALT = "rate-salt-long-enough-0123456789abcd"  # 36 bytes


def test_with_rate_salt_the_lifespan_uses_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RATE_SALT", RATE_SALT)
    with TestClient(app):
        assert app.state.rate_salt == RATE_SALT.encode()


def test_with_rate_salt_every_startup_gets_the_same_salt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Two startups stand for two workers, or one process before and after a
    # restart: both must give one client the same rate key.
    monkeypatch.setenv("RATE_SALT", RATE_SALT)
    with TestClient(app):
        first_salt = app.state.rate_salt
        first_key = rate_key("203.0.113.7", salt=first_salt)
    with TestClient(app):
        assert app.state.rate_salt == first_salt
        assert rate_key("203.0.113.7", salt=app.state.rate_salt) == first_key


def test_rate_salt_and_hmac_key_stay_different(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hmac_key = "tunnel-hmac-key-long-enough-0123456789"
    monkeypatch.setenv("RATE_SALT", RATE_SALT)
    monkeypatch.setenv("TUNNEL_HMAC_KEY", hmac_key)
    with TestClient(app):
        assert app.state.rate_salt == RATE_SALT.encode()
        assert app.state.hmac_key == hmac_key.encode()


def _store_probe(
    store: Annotated[RateLimitStore, Depends(get_rate_limit_store)],
) -> dict[str, str]:
    return {"type": type(store).__name__}


def _salt_probe(salt: Annotated[bytes, Depends(get_rate_salt)]) -> dict[str, int]:
    return {"length": len(salt)}


@pytest.mark.parametrize(
    ("attribute", "value", "probe"),
    [
        pytest.param("rate_limit_store", None, _store_probe, id="store: no lifespan"),
        pytest.param("rate_limit_store", {}, _store_probe, id="store: not a store"),
        pytest.param("rate_salt", None, _salt_probe, id="salt: no lifespan"),
        pytest.param("rate_salt", "salt", _salt_probe, id="salt: str, not bytes"),
    ],
)
def test_rate_limit_getters_without_lifespan_fail_loudly(
    attribute: str, value: object | None, probe: Callable[..., Any]
) -> None:
    bare = FastAPI()  # no lifespan
    if value is not None:
        setattr(bare.state, attribute, value)
    bare.get("/probe")(probe)
    with pytest.raises(RuntimeError, match="lifespan"):
        TestClient(bare).get("/probe")
