"""Replay a YouTube request through the public tunnel and a local range server."""

import asyncio
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx
import pytest
from fastapi import Response
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families
from support import options

from social_downloader.api import tunnel as tunnel_module
from social_downloader.api.app import app
from social_downloader.domain.action import DecideOptions, TunnelPlan
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractOptions, ExtractResult
from social_downloader.domain.tunnel import TransplantRequest, TunnelRecord
from social_downloader.domain.url import Extracted
from social_downloader.extractors.youtube import YoutubeExtractor
from social_downloader.infra.cookies import CookieStore
from social_downloader.infra.ffmpeg import FfmpegSlots
from social_downloader.infra.internal_tunnel import InternalTunnel

VIDEO = bytes(range(45))
AUDIO = bytes(reversed(VIDEO))
URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
TOKEN = "transplant-metrics-token-for-test"
CHUNK_SIZE = 10


@dataclass
class Cdn:
    base: str = ""
    expire_at: int = 30
    refreshed_range_total: int | str = len(VIDEO)
    original_etag: str | None = None
    refreshed_etag: str | None = None
    requests: list[tuple[str, str]] = field(default_factory=list)
    both_expired: threading.Event = field(default_factory=threading.Event)


@pytest.fixture
def cdn() -> Iterator[Cdn]:
    cdn = Cdn()

    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self) -> None:
            self.send_response(200)
            self.send_header("Content-Length", str(len(VIDEO)))
            self.end_headers()

        def do_GET(self) -> None:
            wanted = self.headers["Range"]
            start, end = map(int, wanted.removeprefix("bytes=").split("-"))
            cdn.requests.append((self.path, wanted))
            if self.path.startswith("/old-") and start >= cdn.expire_at:
                if all(
                    (path, "bytes=30-39") in cdn.requests
                    for path in ("/old-video", "/old-audio")
                ):
                    cdn.both_expired.set()
                self.send_response(403)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            data = AUDIO if self.path.endswith("audio") else VIDEO
            part = data[start : end + 1]
            refreshed = self.path.startswith("/new-")
            total = cdn.refreshed_range_total if refreshed else len(data)
            etag = cdn.refreshed_etag if refreshed else cdn.original_etag
            self.send_response(206)
            self.send_header("Content-Length", str(len(part)))
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            if etag is not None:
                self.send_header("ETag", etag)
            self.end_headers()
            self.wfile.write(part)

        def log_message(self, format: str, *args: object) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        cdn.base = f"http://127.0.0.1:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield cdn
        finally:
            server.shutdown()
            thread.join()


@dataclass
class Extractor:
    cdn: Cdn
    outcome: str
    calls: list[tuple[dict[str, str], ExtractOptions]] = field(default_factory=list)

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        self.calls.append((params, options))
        if len(self.calls) == 1:
            return self._result("old", merge=self.outcome in {"parallel", "local"})
        if self.outcome == "parallel":
            assert await asyncio.to_thread(self.cdn.both_expired.wait, 3)
            return self._result("new", merge=True)
        if self.outcome == "error":
            return ExtractError(ErrorCode.FETCH_FAIL)
        if self.outcome == "exception":
            raise RuntimeError("extractor failed")
        return self._result("new", merge=self.outcome in {"mismatch", "local"})

    def _result(self, version: str, *, merge: bool) -> ExtractResult:
        return ExtractResult(
            url=f"{self.cdn.base}/{version}-video",
            audio_url=f"{self.cdn.base}/{version}-audio" if merge else None,
            filename="youtube.mp4",
            audio_filename="youtube_audio",
        )


def _post(client: TestClient, url: str = URL) -> str:
    response = client.post(
        "/",
        headers={"accept": "application/json"},
        json={"url": url, "alwaysProxy": True, "videoQuality": "720"},
    )
    body = response.json()
    assert body["status"] == "tunnel"
    assert isinstance(body["url"], str)
    return body["url"]


def _count(client: TestClient, outcome: str) -> float:
    response = client.get("/metrics", headers={"authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200
    return next(
        (
            sample.value
            for family in text_string_to_metric_families(response.text)
            for sample in family.samples
            if sample.name == "social_downloader_tunnel_transplants_total"
            and sample.labels == {"outcome": outcome}
        ),
        0.0,
    )


@pytest.mark.parametrize(
    ("outcome", "expire_at", "attempts"),
    [
        ("success", 30, 1),
        ("mismatch", 30, 1),
        ("error", 30, 1),
        ("exception", 30, 1),
        ("too_early", 20, 0),
        ("vk", 30, 0),
    ],
)
def test_public_proxy_transplant(
    monkeypatch: pytest.MonkeyPatch,
    cdn: Cdn,
    outcome: str,
    expire_at: int,
    attempts: int,
) -> None:
    cdn.expire_at = expire_at
    extractor = Extractor(cdn, outcome)
    service = "vk" if outcome == "vk" else "youtube"
    monkeypatch.setattr(
        "social_downloader.api.app.build_registry", lambda *_: {service: extractor}
    )
    monkeypatch.setenv("METRICS_TOKEN", TOKEN)
    with TestClient(app, raise_server_exceptions=False) as client:
        app.state.internal_tunnel.chunk_size = CHUNK_SIZE
        app.state.internal_tunnel.retry_delay = 0
        before = {label: _count(client, label) for label in ("success", "failure")}
        link = _post(client, "https://vk.com/video-1_2" if service == "vk" else URL)
        response = client.get(link)
        assert response.status_code == 200
        assert len(extractor.calls) == 1 + attempts
        if attempts:
            assert extractor.calls[1] == extractor.calls[0]
        if outcome == "success":
            assert response.content == VIDEO
            assert [r for path, r in cdn.requests if path == "/new-video"] == [
                "bytes=30-39",
                "bytes=40-44",
            ]
        else:
            assert len(response.content) < len(VIDEO)
            assert all(path == "/old-video" for path, _ in cdn.requests)
        assert _count(client, "success") - before["success"] == (outcome == "success")
        assert _count(client, "failure") - before["failure"] == (
            attempts if outcome != "success" else 0
        )


def test_video_and_audio_share_one_refresh(
    monkeypatch: pytest.MonkeyPatch, cdn: Cdn
) -> None:
    extractor = Extractor(cdn, "parallel")
    monkeypatch.setattr(
        "social_downloader.api.app.build_registry", lambda *_: {"youtube": extractor}
    )

    async def read_both(
        args: Sequence[str],
        filename: str,
        *,
        slots: FfmpegSlots,
        estimated_length: int | None = None,
        binary: str = "",
        priority: int | None = None,
        cleanup: Callable[[], None],
    ) -> Response:
        urls = [args[i + 1] for i, arg in enumerate(args) if arg == "-i"]
        assert len(urls) == 2
        try:
            async with httpx.AsyncClient(trust_env=False) as client:
                parts = await asyncio.gather(*(client.get(url) for url in urls))
            for part in parts:
                part.raise_for_status()
            return Response(b"".join(part.content for part in parts))
        finally:
            cleanup()

    monkeypatch.setattr(tunnel_module, "render", read_both)
    with TestClient(app) as client:
        app.state.internal_tunnel.chunk_size = CHUNK_SIZE
        app.state.internal_tunnel.retry_delay = 0
        response = client.get(_post(client))
    assert response.content == VIDEO + AUDIO
    assert len(extractor.calls) == 2
    for track in ("video", "audio"):
        assert [r for path, r in cdn.requests if path == f"/new-{track}"] == [
            "bytes=30-39",
            "bytes=40-44",
        ]


@pytest.mark.parametrize(
    ("total", "original_etag", "refreshed_etag", "accepted"),
    [
        (46, None, None, False),
        ("*", None, None, False),
        (45, '"original"', '"changed"', False),
        (45, '"original"', None, False),
        (45, '"original"', 'W/"original"', False),
        (45, '"original"', '"original"', True),
        (45, 'W/"original"', '"changed"', True),
    ],
)
def test_refreshed_chunks_require_the_original_length_and_strong_etag(
    monkeypatch: pytest.MonkeyPatch,
    cdn: Cdn,
    total: int | str,
    original_etag: str | None,
    refreshed_etag: str | None,
    accepted: bool,
) -> None:
    cdn.refreshed_range_total = total
    cdn.original_etag = original_etag
    cdn.refreshed_etag = refreshed_etag
    extractor = Extractor(cdn, "success")
    monkeypatch.setattr(
        "social_downloader.api.app.build_registry", lambda *_: {"youtube": extractor}
    )
    monkeypatch.setenv("METRICS_TOKEN", TOKEN)

    with TestClient(app, raise_server_exceptions=False) as client:
        app.state.internal_tunnel.chunk_size = CHUNK_SIZE
        app.state.internal_tunnel.retry_delay = 0
        failures = _count(client, "failure")
        successes = _count(client, "success")
        response = client.get(_post(client))
        assert _count(client, "failure") - failures == (not accepted)
        assert _count(client, "success") - successes == accepted

    refreshed_ranges = [r for path, r in cdn.requests if path == "/new-video"]
    if accepted:
        assert response.content == VIDEO
        assert refreshed_ranges == ["bytes=30-39", "bytes=40-44"]
    else:
        assert len(response.content) <= 30
        assert refreshed_ranges == ["bytes=30-39"]


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
@pytest.mark.parametrize("latest_head_ok", [False, True])
async def test_sibling_reprobes_latest_url_after_its_old_head_fails(
    latest_head_ok: bool,
) -> None:
    base = "https://cdn.example.test"
    audio_head_started = asyncio.Event()
    video_refreshed = asyncio.Event()
    audio_requests: list[tuple[str, str, str | None]] = []

    def ranged(request: httpx.Request, data: bytes) -> httpx.Response:
        first, last = map(
            int, request.headers["range"].removeprefix("bytes=").split("-")
        )
        return httpx.Response(
            206,
            stream=httpx.ByteStream(data[first : last + 1]),
            headers={"content-range": f"bytes {first}-{last}/{len(data)}"},
        )

    async def upstream(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("audio"):
            audio_requests.append((request.method, path, request.headers.get("range")))
            if path == "/old-audio":
                assert request.method == "HEAD"
                audio_head_started.set()
                await video_refreshed.wait()
                return httpx.Response(403)
            if request.method == "HEAD" and not latest_head_ok:
                return httpx.Response(405)
            if request.method == "GET":
                if latest_head_ok:
                    return ranged(request, AUDIO)
                return httpx.Response(200, stream=httpx.ByteStream(AUDIO))
        elif request.method == "GET":
            if path == "/old-video" and request.headers["range"] == "bytes=30-39":
                await audio_head_started.wait()
                return httpx.Response(403)
            if path == "/new-video":
                video_refreshed.set()
            return ranged(request, VIDEO)
        return httpx.Response(200, headers={"content-length": str(len(VIDEO))})

    async def refresh(request: TransplantRequest) -> tuple[str, ...]:
        return (f"{base}/new-video", f"{base}/new-audio")

    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as cdn_client:
        tunnel = InternalTunnel(
            cdn_client, chunk_size=CHUNK_SIZE, retries=0, refresh_urls=refresh
        )
        urls = (f"{base}/old-video", f"{base}/old-audio")
        record = TunnelRecord(
            plan=TunnelPlan(processing="merge", urls=urls, filename="video.mp4"),
            service="youtube",
            transplant=TransplantRequest(
                Extracted("youtube", {"id": "video"}),
                options(),
                DecideOptions(
                    convert_gif=False,
                    download_mode="auto",
                    audio_format="best",
                    audio_bitrate="128",
                    always_proxy=False,
                    local_processing="disabled",
                ),
            ),
        )
        inputs = tunnel.open(record, urls)
        assert inputs is not None
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=tunnel.app())
        ) as client:
            async with asyncio.timeout(3):
                video, audio = await asyncio.gather(
                    *(client.get(url) for url in inputs.urls)
                )
        tunnel.close(inputs.owner)

    assert video.content == VIDEO
    assert audio.content == AUDIO
    assert audio_requests[:2] == [
        ("HEAD", "/old-audio", None),
        ("HEAD", "/new-audio", None),
    ]
    assert audio_requests[2] == (
        "GET",
        "/new-audio",
        "bytes=0-9" if latest_head_ok else None,
    )


def test_local_processing_refreshes_the_requested_track(
    monkeypatch: pytest.MonkeyPatch, cdn: Cdn
) -> None:
    extractor = Extractor(cdn, "local")
    monkeypatch.setattr(
        "social_downloader.api.app.build_registry", lambda *_: {"youtube": extractor}
    )
    cdn.expire_at = 32
    with TestClient(app) as client:
        app.state.internal_tunnel.chunk_size = CHUNK_SIZE
        body = client.post(
            "/",
            headers={"accept": "application/json"},
            json={"url": URL, "localProcessing": "preferred"},
        ).json()
        assert body["status"] == "local-processing"
        response = client.get(body["tunnel"][1], headers={"range": "bytes=2-"})
    assert response.status_code == 206
    assert response.headers["content-range"] == "bytes 2-44/45"
    assert response.content == AUDIO[2:]
    assert len(extractor.calls) == 2
    assert [r for path, r in cdn.requests if path == "/new-audio"] == [
        "bytes=32-41",
        "bytes=42-44",
    ]


@pytest.mark.parametrize("keep_original", [True, False])
def test_refresh_uses_the_original_format(
    monkeypatch: pytest.MonkeyPatch, cdn: Cdn, keep_original: bool
) -> None:
    calls: list[str] = []

    def fetch(video_id: str, _: str | None) -> dict[str, Any]:
        calls.append(video_id)
        refreshing = len(calls) > 1
        audio = {
            "format_id": "140",
            "protocol": "https",
            "acodec": "mp4a.40.2",
            "tbr": 100,
            "url": f"{cdn.base}/unused-audio",
        }
        video = {
            "format_id": "136",
            "protocol": "https",
            "vcodec": "avc1",
            "width": 1280,
            "height": 720,
            "tbr": 100,
            "url": f"{cdn.base}/{'new' if refreshing else 'old'}-video",
        }
        formats = [audio]
        if not refreshing or keep_original:
            formats.append(video)
        if refreshing:
            formats.append(
                {**video, "format_id": "298", "tbr": 200, "url": f"{cdn.base}/other"}
            )
        return {"id": video_id, "formats": formats}

    def registry(
        client: httpx.AsyncClient, cookies: CookieStore
    ) -> dict[str, YoutubeExtractor]:
        return {"youtube": YoutubeExtractor(client, cookies, fetch=fetch)}

    monkeypatch.setattr("social_downloader.api.app.build_registry", registry)
    with TestClient(app, raise_server_exceptions=False) as client:
        app.state.internal_tunnel.chunk_size = CHUNK_SIZE
        app.state.internal_tunnel.retry_delay = 0
        posted = client.post(
            "/",
            headers={"accept": "application/json"},
            json={"url": URL, "downloadMode": "mute", "videoQuality": "720"},
        )
        assert posted.json()["status"] == "tunnel"
        response = client.get(posted.json()["url"])
    assert calls == ["dQw4w9WgXcQ"] * 2
    assert all(path != "/other" for path, _ in cdn.requests)
    if keep_original:
        assert response.content == VIDEO
    else:
        assert len(response.content) < len(VIDEO)
