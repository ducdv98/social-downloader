"""The proxy: content_disposition (pure) and proxy() against a respx-faked CDN.

proxy() is called directly, without FastAPI: the test reads the StreamingResponse
body itself and runs its background task, the way Starlette would.
"""

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest
import respx
from fastapi import Response
from fastapi.responses import StreamingResponse

from social_downloader.api.tunnel import content_disposition, proxy
from social_downloader.domain.action import TunnelPlan
from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.infra.http import GENERIC_USER_AGENT

# --- content_disposition ----------------------------------------------------------
#
# The first four rows are the exact outputs of cobalt's library
# (content-disposition-header 0.6.0), run with node.

# (filename, expected header)
CONTENT_DISPOSITION_CASES = [
    pytest.param(
        "tiktok_123.mp4",
        'attachment; filename="tiktok_123.mp4"',
        id="ascii",
    ),
    pytest.param(
        "video ünïcode.mp4",
        'attachment; filename="video ünïcode.mp4"',
        id="latin-1 stays in the plain filename",
    ),
    pytest.param(
        "日本語.mp4",
        'attachment; filename="???.mp4"; '
        "filename*=UTF-8''%E6%97%A5%E6%9C%AC%E8%AA%9E.mp4",
        id="non-latin-1 gets a fallback and filename*",
    ),
    pytest.param(
        'a"b.mp4',
        'attachment; filename="a\\"b.mp4"',
        id="quote is escaped",
    ),
    pytest.param(
        "a\\b.mp4",
        'attachment; filename="a\\\\b.mp4"',
        id="backslash is escaped",
    ),
    pytest.param(
        "a\r\nSet-Cookie: x=1.mp4",
        'attachment; filename="a??Set-Cookie: x=1.mp4"; '
        "filename*=UTF-8''a%0D%0ASet-Cookie%3A%20x%3D1.mp4",
        id="CR LF can't start a new header",
    ),
    pytest.param(
        "50%41.mp4",
        "attachment; filename=\"50%41.mp4\"; filename*=UTF-8''50%2541.mp4",
        id="percent plus two hex digits adds filename*",
    ),
    pytest.param(
        "50%.mp4",
        'attachment; filename="50%.mp4"',
        id="a lone percent does not",
    ),
    pytest.param(
        "a/b 日.mp4",
        "attachment; filename=\"a/b ?.mp4\"; filename*=UTF-8''a%2Fb%20%E6%97%A5.mp4",
        # Deviation: cobalt's library first keeps only path.basename ("b 日.mp4").
        # Our filenames never contain "/", so we skip that and only check that
        # quote() doesn't keep it (its default safe is "/").
        id="slash is encoded in filename*",
    ),
    pytest.param(
        "日!~*'().mp4",
        'attachment; filename="?!~*\'().mp4"; '
        "filename*=UTF-8''%E6%97%A5!~%2A%27%28%29.mp4",
        id="only ! and ~ stay unencoded among the marks",
    ),
]


@pytest.mark.parametrize(("filename", "expected"), CONTENT_DISPOSITION_CASES)
def test_content_disposition(filename: str, expected: str) -> None:
    assert content_disposition(filename) == expected


def test_content_disposition_is_latin_1_encodable() -> None:
    # Starlette sends header values as latin-1; anything else would crash there.
    content_disposition("日本語 ünï\r\n.mp4").encode("latin-1")


# --- proxy: helpers ---------------------------------------------------------------

CDN = "https://cdn.example/video.mp4"
COOKIE = "tt_chain_token=abc"
BODY = b"\x00\x01fake mp4 bytes\xff"

RECORD = TunnelRecord(
    plan=TunnelPlan(processing="proxy", urls=(CDN,), filename="tiktok_123.mp4"),
    service="tiktok",
    headers={"cookie": COOKIE},
)


async def _read(response: Response) -> bytes:
    """The body as the client would get it, then the background task, in
    Starlette's order."""
    if not isinstance(response, StreamingResponse):
        return bytes(response.body)
    chunks: list[bytes] = []
    async for chunk in response.body_iterator:
        assert isinstance(chunk, bytes)
        chunks.append(chunk)
    if response.background is not None:
        await response.background()
    return b"".join(chunks)


def _run(
    record: TunnelRecord = RECORD, range_header: str | None = None
) -> tuple[Response, bytes]:
    async def scenario() -> tuple[Response, bytes]:
        async with httpx.AsyncClient() as client:
            response = await proxy(client, record, range_header)
            return response, await _read(response)

    return asyncio.run(scenario())


# --- proxy: the happy path --------------------------------------------------------


def test_proxy_streams_the_cdn_body() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(CDN).mock(return_value=httpx.Response(200, content=BODY))
        response, body = _run()
    assert isinstance(response, StreamingResponse)
    assert response.status_code == 200
    assert body == BODY


def test_proxy_passes_chunks_on_one_by_one() -> None:
    # A chunked CDN answer comes out as the same chunks: nothing is buffered
    # into one big bytes object first.
    async def cdn_chunks() -> AsyncIterator[bytes]:
        for part in (b"one-", b"two-", b"three"):
            yield part

    async def scenario() -> list[bytes]:
        async with httpx.AsyncClient() as client:
            response = await proxy(client, RECORD, None)
            assert isinstance(response, StreamingResponse)
            chunks: list[bytes] = []
            async for chunk in response.body_iterator:
                assert isinstance(chunk, bytes)
                if chunk:  # Starlette may end with an empty chunk
                    chunks.append(chunk)
            if response.background is not None:
                await response.background()
            return chunks

    with respx.mock(assert_all_called=True) as router:
        router.get(CDN).mock(return_value=httpx.Response(200, content=cdn_chunks()))
        chunks = asyncio.run(scenario())
    assert chunks == [b"one-", b"two-", b"three"]


def test_proxy_copies_the_three_headers() -> None:
    cdn_headers = {
        "accept-ranges": "bytes",
        "content-type": "video/mp4",
        "content-length": str(len(BODY)),
    }
    with respx.mock(assert_all_called=True) as router:
        router.get(CDN).mock(
            return_value=httpx.Response(200, content=BODY, headers=cdn_headers)
        )
        response, _ = _run()
    for name, value in cdn_headers.items():
        assert response.headers[name] == value, name


def test_proxy_adds_its_own_headers() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(CDN).mock(return_value=httpx.Response(200, content=BODY))
        response, _ = _run()
    assert response.headers["content-disposition"] == (
        'attachment; filename="tiktok_123.mp4"'
    )
    assert response.headers["cross-origin-resource-policy"] == "cross-origin"


@pytest.mark.parametrize(
    "name",
    ["set-cookie", "server", "x-cache", "content-encoding", "content-range"],
)
def test_proxy_does_not_copy_other_headers(name: str) -> None:
    # cobalt copies only accept-ranges, content-type and content-length
    # (proxy.js:33). content-range is left out too, exactly like cobalt.
    with respx.mock(assert_all_called=True) as router:
        router.get(CDN).mock(
            return_value=httpx.Response(200, content=BODY, headers={name: "x"})
        )
        response, _ = _run()
    assert name not in response.headers


def test_proxy_does_not_invent_missing_headers() -> None:
    # No accept-ranges and no content-type from the CDN: none in the answer, and
    # Starlette must not add its own content-type either.
    with respx.mock(assert_all_called=True) as router:
        router.get(CDN).mock(
            return_value=httpx.Response(200, stream=httpx.ByteStream(BODY))
        )
        response, _ = _run()
    assert "accept-ranges" not in response.headers
    assert "content-type" not in response.headers


@pytest.mark.parametrize("status", [200, 206, 403, 404, 410])
def test_proxy_passes_the_status_through(status: int) -> None:
    # cobalt: res.status(statusCode), whatever the CDN said.
    with respx.mock(assert_all_called=True) as router:
        router.get(CDN).mock(return_value=httpx.Response(status, content=b"body"))
        response, body = _run()
    assert response.status_code == status
    assert body == b"body"


def test_proxy_follows_redirects() -> None:
    final = "https://cdn2.example/video.mp4"
    with respx.mock(assert_all_called=True) as router:
        router.get(CDN).mock(
            return_value=httpx.Response(302, headers={"location": final})
        )
        router.get(final).mock(return_value=httpx.Response(200, content=BODY))
        response, body = _run()
    assert response.status_code == 200
    assert body == BODY


def test_proxy_sets_a_background_task() -> None:
    # The task closes the CDN response once the last byte is sent (step 6).
    with respx.mock(assert_all_called=True) as router:
        router.get(CDN).mock(return_value=httpx.Response(200, content=BODY))

        async def scenario() -> Response:
            async with httpx.AsyncClient() as client:
                response = await proxy(client, RECORD, None)
                await _read(response)
                return response

        response = asyncio.run(scenario())
    assert response.background is not None


# --- proxy: the headers sent to the CDN ---------------------------------------------


def _sent_headers(
    record: TunnelRecord = RECORD, range_header: str | None = None
) -> httpx.Headers:
    with respx.mock(assert_all_called=True) as router:
        route = router.get(record.plan.urls[0]).mock(
            return_value=httpx.Response(200, content=BODY)
        )
        _run(record, range_header)
    return route.calls.last.request.headers


def test_cdn_gets_the_extractor_and_service_headers() -> None:
    headers = _sent_headers()
    assert headers["cookie"] == COOKIE
    assert headers["referer"] == "https://www.tiktok.com/"
    assert headers["user-agent"] == GENERIC_USER_AGENT


def test_cdn_is_asked_not_to_compress() -> None:
    assert _sent_headers()["accept-encoding"] == "identity"


def test_cdn_gets_the_client_range() -> None:
    assert _sent_headers(range_header="bytes=100-")["range"] == "bytes=100-"


def test_cdn_gets_no_range_without_one() -> None:
    assert "range" not in _sent_headers()


def test_service_without_extra_headers_still_gets_the_user_agent() -> None:
    record = TunnelRecord(
        plan=TunnelPlan(processing="proxy", urls=(CDN,), filename="a.mp4"),
        service="twitter",
    )
    headers = _sent_headers(record)
    assert headers["user-agent"] == GENERIC_USER_AGENT
    assert "referer" not in headers
    assert "cookie" not in headers


# --- proxy: failures ----------------------------------------------------------------


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(httpx.ConnectError("refused"), id="connect error"),
        pytest.param(httpx.ConnectTimeout("slow"), id="connect timeout"),
        pytest.param(httpx.ReadTimeout("slow"), id="read timeout"),
    ],
)
def test_network_error_gives_500(error: httpx.HTTPError) -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(CDN).mock(side_effect=error)
        response, body = _run()
    assert response.status_code == 500
    assert body == b""


def test_too_many_redirects_gives_500() -> None:
    # httpx.TooManyRedirects is an httpx.HTTPError too.
    with respx.mock(assert_all_called=True) as router:
        router.get(CDN).mock(
            return_value=httpx.Response(302, headers={"location": CDN})
        )
        response, _ = _run()
    assert response.status_code == 500


@pytest.mark.parametrize(
    "plan",
    [
        pytest.param(
            TunnelPlan(processing="merge", urls=(CDN, CDN), filename="a.mp4"),
            id="merge needs ffmpeg",
        ),
        pytest.param(
            TunnelPlan(processing="gif", urls=(CDN,), filename="a.gif"),
            id="gif needs ffmpeg",
        ),
        pytest.param(
            TunnelPlan(processing="proxy", urls=(CDN, CDN), filename="a.mp4"),
            id="proxy with two urls",
        ),
        pytest.param(
            TunnelPlan(processing="proxy", urls=(), filename="a.mp4"),
            id="proxy with no url",
        ),
    ],
)
def test_record_proxy_cannot_serve_gives_500_without_a_request(
    plan: TunnelPlan,
) -> None:
    # respx with no routes: any request would fail the test.
    with respx.mock:
        response, body = _run(TunnelRecord(plan=plan, service="tiktok"))
    assert response.status_code == 500
    assert body == b""
