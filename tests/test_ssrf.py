"""Exercise media destination policy through the real HTTP transport."""

import socket

import anyio
import httpcore
import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from social_downloader.api.app import app
from social_downloader.api.settings import Settings
from social_downloader.domain.action import TunnelPlan
from social_downloader.domain.address import is_blocked_address
from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.infra.internal_tunnel import InternalTunnel
from social_downloader.infra.media_http import create_media_client

PUBLIC = "93.184.216.34"
CDN = "https://media.example.test/video.mp4"
REDIRECT = "https://redirect.example.test/video.mp4"
OK = b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nConnection: close\r\n\r\nmedia"


@pytest.mark.parametrize(
    ("address", "blocked"),
    [
        ("10.1.2.3", True),
        ("172.16.2.3", True),
        ("192.168.2.3", True),
        ("169.254.2.3", True),
        ("127.0.0.2", True),
        ("100.64.0.1", True),
        ("224.0.0.1", True),
        ("0.0.0.0", True),
        (PUBLIC, False),
        ("fc00::1", True),
        ("fe80::1", True),
        ("::1", True),
        ("::", True),
        ("ff02::1", True),
        ("2606:4700::1111", False),
        ("::ffff:10.1.2.3", True),
        ("::ffff:169.254.2.3", True),
        ("::ffff:127.0.0.2", True),
        (f"::ffff:{PUBLIC}", False),
    ],
)
def test_address_policy(address: str, blocked: bool) -> None:
    assert is_blocked_address(address) is blocked


def test_loopback_is_enabled_for_tests_only(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings().allow_loopback_media
    monkeypatch.delenv("ALLOW_LOOPBACK_MEDIA")
    assert not Settings().allow_loopback_media


def _fake_network(
    monkeypatch: pytest.MonkeyPatch,
    answers: dict[str, tuple[str, ...]],
    reply: bytes = OK,
) -> list[str]:
    """Fake DNS and the socket, leaving HTTPX redirects and the guard in place."""
    connected: list[str] = []
    for name in ("http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)

    async def lookup(
        host: str, port: int, **_: object
    ) -> list[
        tuple[socket.AddressFamily, socket.SocketKind, int, str, tuple[str, int]]
    ]:
        return [
            (
                socket.AF_INET6 if ":" in address else socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                (address, port),
            )
            for address in answers[host]
        ]

    async def connect(
        self: httpcore.AnyIOBackend, host: str, port: int, **kwargs: object
    ) -> httpcore.AsyncNetworkStream:
        connected.append(host)
        return httpcore.AsyncMockStream([reply])

    monkeypatch.setattr(anyio, "getaddrinfo", lookup)
    monkeypatch.setattr(httpcore.AnyIOBackend, "connect_tcp", connect)
    return connected


def _download() -> httpx.Response:
    with (
        respx.mock(assert_all_called=False) as router,
        TestClient(app) as client,
    ):
        router.get("https://api.streamable.com/videos/p9cln4").respond(
            json={"files": {"mp4": {"url": CDN, "width": 1280, "height": 720}}}
        )
        router.get(CDN).pass_through()
        router.get(REDIRECT).pass_through()
        posted = client.post(
            "/",
            headers={"accept": "application/json"},
            json={"url": "https://streamable.com/p9cln4", "alwaysProxy": True},
        )
        assert posted.status_code == 200
        assert posted.json()["status"] == "tunnel"
        response: httpx.Response = client.get(posted.json()["url"])
        return response


@pytest.mark.parametrize(
    "addresses",
    [("10.1.2.3",), ("169.254.2.3",), ("::1",), (PUBLIC, "10.1.2.3"), ()],
)
def test_proxy_refuses_non_public_dns_answers(
    monkeypatch: pytest.MonkeyPatch, addresses: tuple[str, ...]
) -> None:
    monkeypatch.delenv("ALLOW_LOOPBACK_MEDIA")
    connected = _fake_network(monkeypatch, {"media.example.test": addresses})

    assert _download().status_code == 500
    assert connected == []


@pytest.mark.parametrize("address", [PUBLIC, "127.0.0.1", "::ffff:127.0.0.1"])
def test_proxy_connects_to_the_checked_address(
    monkeypatch: pytest.MonkeyPatch, address: str
) -> None:
    connected = _fake_network(monkeypatch, {"media.example.test": (address,)})
    response = _download()

    assert response.status_code == 200
    assert response.content == b"media"
    assert connected == [address]


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_media_connection_passes_a_stalled_address_and_closes_the_loser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    second_address = "2606:4700::1111"
    _fake_network(monkeypatch, {"media.example.test": (PUBLIC, second_address)})
    monkeypatch.setattr(
        "social_downloader.infra.media_http._CONNECTION_ATTEMPT_DELAY", 0.01
    )
    attempted = []
    loser_closed = anyio.Event()

    class LateStream(httpcore.AsyncMockStream):
        async def aclose(self) -> None:
            loser_closed.set()

    async def connect(
        self: httpcore.AnyIOBackend, host: str, port: int, **kwargs: object
    ) -> httpcore.AsyncNetworkStream:
        attempted.append(host)
        if host == PUBLIC:
            try:
                await anyio.sleep_forever()
            except anyio.get_cancelled_exc_class():
                return LateStream([])
        return httpcore.AsyncMockStream([OK])

    monkeypatch.setattr(httpcore.AnyIOBackend, "connect_tcp", connect)
    async with create_media_client(allow_loopback=False) as client:
        response = await client.get(CDN.replace("https:", "http:"), timeout=0.5)

    assert response.content == b"media"
    assert attempted == [PUBLIC, second_address]
    assert loser_closed.is_set()


def test_proxy_refuses_a_redirect_to_a_private_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reply = (
        f"HTTP/1.1 302 Found\r\nLocation: {REDIRECT}\r\nContent-Length: 0\r\n\r\n"
    ).encode()
    connected = _fake_network(
        monkeypatch,
        {"media.example.test": (PUBLIC,), "redirect.example.test": ("10.1.2.3",)},
        reply,
    )

    assert _download().status_code == 500
    assert connected == [PUBLIC]


def test_internal_tunnel_refuses_non_public_dns_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connected = _fake_network(monkeypatch, {"media.example.test": ("169.254.2.3",)})
    record = TunnelRecord(
        plan=TunnelPlan(processing="proxy", urls=(CDN,), filename="video.mp4"),
        service="streamable",
    )

    with TestClient(app):
        internal = app.state.internal_tunnel
        assert isinstance(internal, InternalTunnel)
        inputs = internal.open(record, (CDN,))
        assert inputs is not None
        with httpx.Client(trust_env=False) as client:
            response = client.get(inputs.urls[0])

    assert response.status_code == 502
    assert connected == []
