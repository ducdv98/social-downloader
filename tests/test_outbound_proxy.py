"""Exercise proxy routing with real sockets and the public API."""

import io
import json
import shutil
import socket
import threading
import wave
from collections.abc import Iterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import anyio
import httpcore
import httpx
import pytest
from fastapi.testclient import TestClient

from social_downloader.api.app import app
from social_downloader.extractors import streamable
from social_downloader.infra.ffmpeg import FFMPEG_BINARY
from social_downloader.infra.http import create_http_client
from social_downloader.infra.media_http import create_media_client

LINK = "https://streamable.com/p9cln4"
API_PATH = "/videos/p9cln4"
MEDIA = "http://cdn.example.test/audio.wav"
JSON = {"accept": "application/json"}


@dataclass(frozen=True)
class Proxy:
    url: str
    requests: list[tuple[str, str]]


@pytest.fixture
def proxy(monkeypatch: pytest.MonkeyPatch) -> Iterator[Proxy]:
    requests: list[tuple[str, str]] = []
    api_body = json.dumps(
        {"files": {"mp4": {"url": MEDIA, "width": 1280, "height": 720}}}
    ).encode()
    audio = io.BytesIO()
    with wave.open(audio, "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\0\0" * 800)
    audio_body = audio.getvalue()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append((self.command, self.path))
            if self.path in (API_PATH, f"http://api.example.test{API_PATH}", api_url):
                self.reply("application/json", api_body)
            elif self.path == MEDIA:
                self.reply("audio/wav", audio_body)
            else:
                self.send_error(502)

        def do_HEAD(self) -> None:
            requests.append((self.command, self.path))
            self.reply("audio/wav", audio_body)

        def do_CONNECT(self) -> None:
            requests.append((self.command, self.path))
            self.send_error(502)

        def reply(self, content_type: str, body: bytes) -> None:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        api_url = f"{url}{API_PATH}"
        for name in ("ALL_PROXY", "NO_PROXY", "REQUEST_METHOD"):
            monkeypatch.delenv(name, raising=False)
            monkeypatch.delenv(name.lower(), raising=False)
        monkeypatch.setenv("HTTP_PROXY", url)
        monkeypatch.setenv("http_proxy", url)  # ffmpeg reads the lowercase spelling
        monkeypatch.setenv("HTTPS_PROXY", url)
        monkeypatch.delenv("https_proxy", raising=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield Proxy(url, requests)
        finally:
            server.shutdown()
            thread.join()


def _media_dns(monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    async def resolve(
        host: str, port: int, *, type: int
    ) -> list[
        tuple[socket.AddressFamily, socket.SocketKind, int, str, tuple[str, int]]
    ]:
        assert host == "cdn.example.test"
        assert type == socket.SOCK_STREAM
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (address, port))]

    monkeypatch.setattr(anyio, "getaddrinfo", resolve)


@pytest.mark.parametrize("bypass_proxy", [False, True])
def test_http_service_proxy_routing(
    proxy: Proxy, monkeypatch: pytest.MonkeyPatch, bypass_proxy: bool
) -> None:
    monkeypatch.delenv("http_proxy")
    monkeypatch.setattr(streamable, "API_URL", f"{proxy.url}/videos/{{id}}")
    if bypass_proxy:
        monkeypatch.setenv("NO_PROXY", "127.0.0.1")

    with TestClient(app) as client:
        response = client.post("/", headers=JSON, json={"url": LINK})

    assert response.status_code == 200
    assert response.json()["url"] == MEDIA
    # A proxy gets the full URL. An origin server gets only the path.
    expected_target = API_PATH if bypass_proxy else f"{proxy.url}{API_PATH}"
    assert proxy.requests == [("GET", expected_target)]


def test_https_service_connects_to_proxy(
    proxy: Proxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HTTP_PROXY")
    monkeypatch.delenv("http_proxy")

    with TestClient(app) as client:
        response = client.post("/", headers=JSON, json={"url": LINK})

    # The fake proxy rejects CONNECT after recording it.
    assert response.status_code == 400
    assert proxy.requests == [("CONNECT", "api.streamable.com:443")]


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
@pytest.mark.parametrize("media", [False, True], ids=["service", "media"])
@pytest.mark.parametrize("bypass", [False, True])
async def test_https_falls_back_to_http_proxy(
    proxy: Proxy, monkeypatch: pytest.MonkeyPatch, media: bool, bypass: bool
) -> None:
    monkeypatch.delenv("HTTPS_PROXY")
    monkeypatch.delenv("http_proxy")
    if bypass:
        monkeypatch.setenv("NO_PROXY", "cdn.example.test")
    _media_dns(monkeypatch, "93.184.216.34")

    async def direct_request(
        transport: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        assert type(transport._pool) is httpcore.AsyncConnectionPool
        assert request.url == httpx.URL("https://cdn.example.test/video")
        return httpx.Response(204)

    if bypass:
        monkeypatch.setattr(
            httpx.AsyncHTTPTransport, "handle_async_request", direct_request
        )
    client = (
        create_media_client(allow_loopback=False) if media else create_http_client()
    )
    async with client:
        if bypass:
            assert (
                await client.get("https://cdn.example.test/video")
            ).status_code == 204
        else:
            with pytest.raises(httpx.ProxyError):
                await client.get("https://cdn.example.test/video")

    assert proxy.requests == ([] if bypass else [("CONNECT", "cdn.example.test:443")])


@pytest.mark.skipif(
    shutil.which(FFMPEG_BINARY) is None, reason="ffmpeg is not installed"
)
def test_internal_tunnel_bypasses_proxy(
    proxy: Proxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(streamable, "API_URL", "http://api.example.test/videos/{id}")
    _media_dns(monkeypatch, "93.184.216.34")

    with TestClient(app) as client:
        posted = client.post(
            "/",
            headers=JSON,
            json={"url": LINK, "downloadMode": "audio", "audioFormat": "wav"},
        )
        assert posted.status_code == 200
        assert posted.json()["status"] == "tunnel"
        response = client.get(posted.json()["url"])

    assert response.status_code == 200, proxy.requests
    assert response.content.startswith(b"RIFF")
    assert proxy.requests == [
        ("GET", f"http://api.example.test{API_PATH}"),
        ("HEAD", MEDIA),
        ("GET", MEDIA),
    ]


@pytest.mark.parametrize("options", [{"alwaysProxy": True}, {"downloadMode": "audio"}])
def test_blocked_media_is_never_sent_to_the_proxy(
    proxy: Proxy, monkeypatch: pytest.MonkeyPatch, options: dict[str, object]
) -> None:
    api = "http://api.example.test/videos/{id}"
    monkeypatch.setattr(streamable, "API_URL", api)
    _media_dns(monkeypatch, "10.1.2.3")

    with TestClient(app) as client:
        posted = client.post("/", headers=JSON, json={"url": LINK, **options})
        assert posted.status_code == 200
        response = client.get(posted.json()["url"])

    assert response.status_code == 500
    assert proxy.requests == [("GET", api.format(id="p9cln4"))]
