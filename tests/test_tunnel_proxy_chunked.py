"""`proxy` for YouTube and VK reads the file in `Range` chunks (ADR 0040)."""

import asyncio

import httpx
from test_internal_tunnel import CDN, FakeCdn, reply

from social_downloader.api.tunnel import proxy
from social_downloader.domain.action import TunnelPlan
from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.infra.internal_tunnel import InternalTunnel

DATA = bytes(range(25))


def _record(service: str) -> TunnelRecord:
    return TunnelRecord(
        plan=TunnelPlan(processing="proxy", urls=(f"{CDN}/a.mp4",), filename="v.mp4"),
        service=service,
        headers={"cookie": "c=1"},
    )


async def _call(
    service: str, cdn: FakeCdn, range_header: str | None = None
) -> tuple[int, dict[str, str], bytes]:
    async with httpx.AsyncClient(transport=httpx.MockTransport(cdn)) as client:
        internal = InternalTunnel(client, chunk_size=10, retry_delay=0)
        response = await proxy(
            client, _record(service), range_header, internal=internal
        )
        chunks: list[bytes] = []

        async def receive() -> dict[str, str]:
            await asyncio.Event().wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, object]) -> None:
            body = message.get("body")
            if message["type"] == "http.response.body" and isinstance(body, bytes):
                chunks.append(body)

        await response({"type": "http", "asgi": {"spec_version": "2.3"}}, receive, send)  # type: ignore[arg-type]
        return response.status_code, dict(response.headers), b"".join(chunks)


def test_vk_is_read_in_chunks_with_the_download_headers() -> None:
    cdn = FakeCdn(files={"/a.mp4": DATA})
    status, headers, body = asyncio.run(_call("vk", cdn))
    assert (status, body) == (200, DATA)
    assert headers["content-disposition"] == 'attachment; filename="v.mp4"'
    assert headers["cross-origin-resource-policy"] == "cross-origin"
    gets = [r.headers["range"] for r in cdn.requests if r.method == "GET"]
    assert gets == ["bytes=0-9", "bytes=10-19", "bytes=20-24"]


def test_the_browsers_range_is_honoured() -> None:
    cdn = FakeCdn(files={"/a.mp4": DATA})
    status, headers, body = asyncio.run(_call("youtube", cdn, "bytes=12-"))
    assert (status, body) == (206, DATA[12:])
    assert headers["content-range"] == "bytes 12-24/25"


def test_another_service_keeps_the_single_request() -> None:
    cdn = FakeCdn(files={"/a.mp4": DATA})
    status, _, body = asyncio.run(_call("tiktok", cdn))
    assert (status, body) == (200, DATA)
    assert [r.method for r in cdn.requests] == ["GET"]


def test_a_chunked_service_without_a_known_size_falls_back_to_one_request() -> None:
    def no_head(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD":
            return httpx.Response(405)
        return reply(200, DATA)

    async def scenario() -> tuple[int, bytes]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(no_head)) as client:
            internal = InternalTunnel(client, retry_delay=0)
            response = await proxy(client, _record("vk"), None, internal=internal)
            return response.status_code, b"".join(
                [p async for p in response.body_iterator]  # type: ignore[attr-defined]
            )

    assert asyncio.run(scenario()) == (200, DATA)
