"""GET /tunnel on the real app: lifespan, dependencies, probe, statuses, streaming.

Tunnels are created straight into the app's own store with the app's own key, so
these tests don't depend on POST / (test_process.py covers that path).
"""

import asyncio
import time
from collections.abc import Iterator
from typing import Annotated

import httpx
import pytest
import respx
from fastapi import Depends, FastAPI, Response
from fastapi.testclient import TestClient

from social_downloader.api import app as app_module
from social_downloader.api.app import (
    app,
    get_ffmpeg_slots,
    get_hmac_key,
    get_tunnel_store,
    lifespan,
)
from social_downloader.domain.action import AudioSettings, ProcessingType, TunnelPlan
from social_downloader.domain.store import Store
from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.infra.crypto import HMAC_KEY_MIN_BYTES
from social_downloader.infra.ffmpeg import (
    FFMPEG_BINARY,
    MAX_FFMPEG_PROCESSES,
    SLOT_WAIT_SECONDS,
    FfmpegSlots,
)
from social_downloader.infra.internal_tunnel import InternalTunnel
from social_downloader.infra.memory_store import MemoryStore
from social_downloader.services.tunnel import create_tunnel

CDN = "https://cdn.example/video.mp4"
BODY = b"\x00\x01fake mp4 bytes\xff"

RECORD = TunnelRecord(
    plan=TunnelPlan(processing="proxy", urls=(CDN,), filename="tiktok_123.mp4"),
    service="tiktok",
    headers={"cookie": "tt_chain_token=abc"},
)


@pytest.fixture
def client() -> Iterator[TestClient]:
    # `with` runs the lifespan, so the store, the key and the httpx client exist.
    with TestClient(app) as c:
        yield c


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _tunnel(
    *,
    record: TunnelRecord = RECORD,
    store: Store | None = None,
    hmac_key: bytes | None = None,
    now_ms: int | None = None,
) -> str:
    """A tunnel URL for a record (RECORD by default), in the app's store."""
    return asyncio.run(
        create_tunnel(
            record,
            store=store if store is not None else app.state.tunnel_store,
            hmac_key=hmac_key if hmac_key is not None else app.state.hmac_key,
            base_url="http://testserver",
            now_ms=now_ms if now_ms is not None else _now_ms(),
        )
    )


def _change_sig(url: str) -> str:
    # Change the first character of sig (see test_tunnel.py for why not the last).
    before, sig_and_rest = url.split("sig=", 1)
    new_first = "B" if sig_and_rest[0] == "A" else "A"
    return f"{before}sig={new_first}{sig_and_rest[1:]}"


# --- lifespan and dependencies --------------------------------------------------------


def test_lifespan_creates_a_memory_store_and_a_key() -> None:
    with TestClient(app):
        assert isinstance(app.state.tunnel_store, MemoryStore)
        assert isinstance(app.state.hmac_key, bytes)
        assert len(app.state.hmac_key) == HMAC_KEY_MIN_BYTES


def test_lifespan_creates_ffmpeg_slots() -> None:
    with TestClient(app):
        assert isinstance(app.state.ffmpeg_slots, FfmpegSlots)


def test_each_startup_creates_new_ffmpeg_slots() -> None:
    # One pool per worker process, made inside its event loop (ADR 0017).
    with TestClient(app):
        first = app.state.ffmpeg_slots
    with TestClient(app):
        second = app.state.ffmpeg_slots
    assert first is not second


def test_each_startup_creates_a_new_store_and_key() -> None:
    # Without TUNNEL_HMAC_KEY the key is random per start, like cobalt's salt
    # (security/secrets.js line 6). Fine for one worker; Phase 8 needs the variable.
    with TestClient(app):
        first_store, first_key = app.state.tunnel_store, app.state.hmac_key
    with TestClient(app):
        second_store, second_key = app.state.tunnel_store, app.state.hmac_key
    assert first_store is not second_store
    assert first_key != second_key


# A separate app with the same lifespan, so test routes stay out of the real app.
probe_app = FastAPI(lifespan=lifespan)


@probe_app.get("/probe")
def _probe(
    store: Annotated[Store, Depends(get_tunnel_store)],
    hmac_key: Annotated[bytes, Depends(get_hmac_key)],
    slots: Annotated[FfmpegSlots, Depends(get_ffmpeg_slots)],
) -> dict[str, int]:
    return {"store": id(store), "key_length": len(hmac_key), "slots": id(slots)}


def test_dependencies_return_the_lifespan_values() -> None:
    with TestClient(probe_app) as c:
        body = c.get("/probe").json()
        assert body["store"] == id(probe_app.state.tunnel_store)
        assert body["key_length"] == HMAC_KEY_MIN_BYTES
        assert body["slots"] == id(probe_app.state.ffmpeg_slots)


# (state attribute, value to put there, or None for "never set")
MISCONFIGURED_CASES = [
    pytest.param("tunnel_store", None, id="no store: lifespan never ran"),
    pytest.param("tunnel_store", "not a store", id="store of the wrong type"),
    pytest.param("hmac_key", None, id="no key: lifespan never ran"),
    pytest.param("hmac_key", "a str, not bytes", id="key of the wrong type"),
    pytest.param("ffmpeg_slots", None, id="no slots: lifespan never ran"),
    pytest.param("ffmpeg_slots", 4, id="slots of the wrong type"),
]


@pytest.mark.parametrize(("attribute", "value"), MISCONFIGURED_CASES)
def test_dependency_without_lifespan_fails_loudly(
    attribute: str, value: object | None
) -> None:
    bare = FastAPI()  # no lifespan
    # The other dependency gets a good value, so only `attribute` can fail.
    bare.state.tunnel_store = MemoryStore()
    bare.state.hmac_key = b"k" * 32
    bare.state.ffmpeg_slots = FfmpegSlots()
    if value is None:
        delattr(bare.state, attribute)
    else:
        setattr(bare.state, attribute, value)
    bare.get("/probe")(_probe)
    with pytest.raises(RuntimeError):
        TestClient(bare).get("/probe")


# --- the probe (?p=) ------------------------------------------------------------------


def test_probe_with_a_valid_shape_gives_200_and_no_body(client: TestClient) -> None:
    with respx.mock:  # no CDN request may happen
        response = client.get(_tunnel() + "&p=1")
    assert response.status_code == 200
    assert response.content == b""


def test_probe_does_not_check_the_signature(client: TestClient) -> None:
    # cobalt answers the probe before verifyStream (core/api.js:303-305).
    with respx.mock:
        response = client.get(_change_sig(_tunnel()) + "&p=1")
    assert response.status_code == 200


def test_probe_with_a_bad_shape_gives_400(client: TestClient) -> None:
    response = client.get("/tunnel?id=short&p=1")
    assert response.status_code == 400
    assert response.content == b""


def test_empty_p_is_not_a_probe(client: TestClient) -> None:
    # JS truthiness: "" is falsy, so the request goes on to verifyStream.
    with respx.mock:
        response = client.get(_change_sig(_tunnel()) + "&p=")
    assert response.status_code == 401


# --- rejected links: status only, empty body ------------------------------------------


def test_no_params_gives_400(client: TestClient) -> None:
    response = client.get("/tunnel")
    assert response.status_code == 400
    assert response.content == b""


def test_forged_signature_gives_401(client: TestClient) -> None:
    with respx.mock:
        response = client.get(_change_sig(_tunnel()))
    assert response.status_code == 401
    assert response.content == b""


def test_link_signed_by_another_instance_gives_401(client: TestClient) -> None:
    # Another start of the server has another key (open question 33).
    with respx.mock:
        response = client.get(_tunnel(hmac_key=b"o" * 32))
    assert response.status_code == 401


def test_expired_link_gives_404(client: TestClient) -> None:
    long_ago = _now_ms() - 10 * 60 * 1000
    with respx.mock:
        response = client.get(_tunnel(now_ms=long_ago))
    assert response.status_code == 404
    assert response.content == b""


def test_link_missing_from_the_store_gives_404(client: TestClient) -> None:
    # Signed with the app's key, but stored somewhere the app doesn't read.
    with respx.mock:
        response = client.get(_tunnel(store=MemoryStore()))
    assert response.status_code == 404
    assert response.content == b""


def test_post_is_not_allowed_on_tunnel(client: TestClient) -> None:
    response = client.post(_tunnel())
    assert response.status_code == 405


# --- a valid link streams the CDN file ------------------------------------------------


def test_valid_link_streams_the_file(client: TestClient) -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(CDN).mock(
            return_value=httpx.Response(
                200,
                content=BODY,
                headers={"content-type": "video/mp4", "accept-ranges": "bytes"},
            )
        )
        response = client.get(_tunnel())
    assert response.status_code == 200
    assert response.content == BODY
    assert response.headers["content-type"] == "video/mp4"
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["content-length"] == str(len(BODY))
    assert response.headers["content-disposition"] == (
        'attachment; filename="tiktok_123.mp4"'
    )
    assert response.headers["cross-origin-resource-policy"] == "cross-origin"


def test_cdn_gets_the_record_headers(client: TestClient) -> None:
    with respx.mock(assert_all_called=True) as router:
        route = router.get(CDN).mock(return_value=httpx.Response(200, content=BODY))
        client.get(_tunnel())
    sent = route.calls.last.request.headers
    assert sent["cookie"] == "tt_chain_token=abc"
    assert sent["referer"] == "https://www.tiktok.com/"


def test_client_range_reaches_the_cdn_and_206_comes_back(client: TestClient) -> None:
    with respx.mock(assert_all_called=True) as router:
        route = router.get(CDN).mock(return_value=httpx.Response(206, content=BODY[4:]))
        response = client.get(_tunnel(), headers={"range": "bytes=4-"})
    assert route.calls.last.request.headers["range"] == "bytes=4-"
    assert response.status_code == 206
    assert response.content == BODY[4:]


def test_link_works_more_than_once(client: TestClient) -> None:
    # cobalt doesn't delete the entry after use: a player may reconnect, or ask
    # for another range, until the link expires.
    url = _tunnel()
    with respx.mock(assert_all_called=True) as router:
        router.get(CDN).mock(return_value=httpx.Response(200, content=BODY))
        first = client.get(url)
        second = client.get(url)
    assert first.content == second.content == BODY


def test_cdn_down_gives_500(client: TestClient) -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(CDN).mock(side_effect=httpx.ConnectError("refused"))
        response = client.get(_tunnel())
    assert response.status_code == 500
    assert response.content == b""


# --- dispatch on plan.processing (Phase 6) --------------------------------------------
#
# cobalt: stream/stream.js lines 9-26. merge, remux and mute go to ffmpeg's remux
# (mute since item 3a), audio goes to convertAudio (item 3b), gif goes to convertGif
# (item 4). Every ProcessingType now has a handler, so the dispatch ends with
# assert_never instead of a 500.


def _ffmpeg_record(processing: ProcessingType, urls: tuple[str, ...]) -> TunnelRecord:
    return TunnelRecord(
        plan=TunnelPlan(
            processing=processing,
            urls=urls,
            filename="tiktok_123.mp4",
            subtitles_url="https://cdn.example/s.vtt",
        ),
        service="tiktok",
        headers={"cookie": "tt_chain_token=abc"},
    )


@pytest.fixture
def remux_calls(monkeypatch: pytest.MonkeyPatch) -> list[TunnelRecord]:
    """Replace the remux that api/app.py imported, and record each call."""
    calls: list[TunnelRecord] = []

    async def fake_remux(
        client: httpx.AsyncClient,
        record: TunnelRecord,
        *,
        slots: FfmpegSlots,
        internal: InternalTunnel,
        binary: str = FFMPEG_BINARY,
        priority: int | None = None,
    ) -> Response:
        calls.append(record)
        return Response(status_code=200, content=b"remuxed")

    monkeypatch.setattr(app_module, "remux", fake_remux)
    return calls


@pytest.mark.parametrize(
    "record",
    [
        pytest.param(
            _ffmpeg_record("merge", (CDN, "https://cdn.example/a.m4a")), id="merge"
        ),
        pytest.param(_ffmpeg_record("remux", (CDN,)), id="remux"),
        pytest.param(_ffmpeg_record("mute", (CDN,)), id="mute"),
    ],
)
def test_merge_remux_and_mute_go_to_remux(
    client: TestClient, remux_calls: list[TunnelRecord], record: TunnelRecord
) -> None:
    response = client.get(_tunnel(record=record))
    assert response.status_code == 200
    assert response.content == b"remuxed"
    assert remux_calls == [record]  # the whole record survived the store


@pytest.fixture
def audio_calls(monkeypatch: pytest.MonkeyPatch) -> list[TunnelRecord]:
    """Replace the convert_audio that api/app.py imported, and record each call."""
    calls: list[TunnelRecord] = []

    async def fake_convert_audio(
        client: httpx.AsyncClient,
        record: TunnelRecord,
        *,
        slots: FfmpegSlots,
        internal: InternalTunnel,
        binary: str = FFMPEG_BINARY,
        priority: int | None = None,
    ) -> Response:
        calls.append(record)
        return Response(status_code=200, content=b"converted")

    monkeypatch.setattr(app_module, "convert_audio", fake_convert_audio)
    return calls


def test_audio_goes_to_convert_audio(
    client: TestClient,
    remux_calls: list[TunnelRecord],
    audio_calls: list[TunnelRecord],
) -> None:
    record = TunnelRecord(
        plan=TunnelPlan(
            processing="audio",
            urls=(CDN,),
            filename="tiktok_123_audio.mp3",
            audio=AudioSettings(format="mp3", bitrate="128", copy=False),
        ),
        service="tiktok",
        headers={"cookie": "tt_chain_token=abc"},
    )
    response = client.get(_tunnel(record=record))
    assert response.status_code == 200
    assert response.content == b"converted"
    assert audio_calls == [record]  # the settings survived the store
    assert remux_calls == []


@pytest.mark.parametrize(
    "record",
    [
        pytest.param(
            _ffmpeg_record("merge", (CDN, "https://cdn.example/a.m4a")), id="merge"
        ),
        pytest.param(_ffmpeg_record("remux", (CDN,)), id="remux"),
        pytest.param(_ffmpeg_record("mute", (CDN,)), id="mute"),
    ],
)
def test_remux_plans_do_not_go_to_convert_audio(
    client: TestClient,
    remux_calls: list[TunnelRecord],
    audio_calls: list[TunnelRecord],
    record: TunnelRecord,
) -> None:
    client.get(_tunnel(record=record))
    assert audio_calls == []
    assert remux_calls == [record]


@pytest.fixture
def gif_calls(monkeypatch: pytest.MonkeyPatch) -> list[TunnelRecord]:
    """Replace the convert_gif that api/app.py imported, and record each call."""
    calls: list[TunnelRecord] = []

    async def fake_convert_gif(
        client: httpx.AsyncClient,
        record: TunnelRecord,
        *,
        slots: FfmpegSlots,
        internal: InternalTunnel,
        binary: str = FFMPEG_BINARY,
        priority: int | None = None,
    ) -> Response:
        calls.append(record)
        return Response(status_code=200, content=b"gif bytes")

    monkeypatch.setattr(app_module, "convert_gif", fake_convert_gif)
    return calls


def test_gif_goes_to_convert_gif(
    client: TestClient,
    remux_calls: list[TunnelRecord],
    audio_calls: list[TunnelRecord],
    gif_calls: list[TunnelRecord],
) -> None:
    record = TunnelRecord(
        plan=TunnelPlan(processing="gif", urls=(CDN,), filename="twitter_1.gif"),
        service="twitter",
        headers={},
    )
    with respx.mock(assert_all_called=False) as router:
        cdn_route = router.get(CDN).mock(return_value=httpx.Response(200, content=BODY))
        response = client.get(_tunnel(record=record))
    assert response.status_code == 200
    assert response.content == b"gif bytes"
    assert gif_calls == [record]  # the whole record survived the store
    assert remux_calls == []
    assert audio_calls == []
    assert not cdn_route.called  # not proxied either


@pytest.mark.parametrize(
    "record",
    [
        pytest.param(
            _ffmpeg_record("merge", (CDN, "https://cdn.example/a.m4a")), id="merge"
        ),
        pytest.param(_ffmpeg_record("remux", (CDN,)), id="remux"),
        pytest.param(_ffmpeg_record("mute", (CDN,)), id="mute"),
        pytest.param(
            TunnelRecord(
                plan=TunnelPlan(
                    processing="audio",
                    urls=(CDN,),
                    filename="tiktok_123_audio.mp3",
                    audio=AudioSettings(format="mp3", bitrate="128", copy=False),
                ),
                service="tiktok",
                headers={},
            ),
            id="audio",
        ),
    ],
)
def test_other_ffmpeg_plans_do_not_go_to_convert_gif(
    client: TestClient,
    remux_calls: list[TunnelRecord],
    audio_calls: list[TunnelRecord],
    gif_calls: list[TunnelRecord],
    record: TunnelRecord,
) -> None:
    response = client.get(_tunnel(record=record))
    assert response.status_code == 200
    assert gif_calls == []


def test_proxy_plan_does_not_go_to_remux(
    client: TestClient, remux_calls: list[TunnelRecord]
) -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(CDN).mock(return_value=httpx.Response(200, content=BODY))
        response = client.get(_tunnel())
    assert response.content == BODY
    assert remux_calls == []


# --- the ffmpeg slots (Phase 6, item 5b) ---------------------------------------------

_AUDIO_RECORD = TunnelRecord(
    plan=TunnelPlan(
        processing="audio",
        urls=(CDN,),
        filename="tiktok_123_audio.mp3",
        audio=AudioSettings(format="mp3", bitrate="128", copy=False),
    ),
    service="tiktok",
    headers={},
)
_GIF_RECORD = TunnelRecord(
    plan=TunnelPlan(processing="gif", urls=(CDN,), filename="twitter_1.gif"),
    service="twitter",
    headers={},
)


@pytest.mark.parametrize(
    ("name", "record"),
    [
        pytest.param("remux", _ffmpeg_record("remux", (CDN,)), id="remux"),
        pytest.param("convert_audio", _AUDIO_RECORD, id="audio"),
        pytest.param("convert_gif", _GIF_RECORD, id="gif"),
    ],
)
def test_ffmpeg_routes_get_the_lifespan_slots(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    record: TunnelRecord,
) -> None:
    seen: list[FfmpegSlots] = []

    async def fake(
        client: httpx.AsyncClient,
        record: TunnelRecord,
        *,
        slots: FfmpegSlots,
        internal: InternalTunnel,
        binary: str = FFMPEG_BINARY,
        priority: int | None = None,
    ) -> Response:
        seen.append(slots)
        return Response(status_code=200)

    monkeypatch.setattr(app_module, name, fake)
    client.get(_tunnel(record=record))
    assert seen == [app.state.ffmpeg_slots]  # one shared pool, not one per request


def test_proxy_ignores_the_ffmpeg_cap(client: TestClient) -> None:
    # Proxying is cheap network I/O: it must work while every ffmpeg slot is taken.
    slots = app.state.ffmpeg_slots

    async def take_all() -> list[bool]:
        return [await slots.acquire() for _ in range(MAX_FFMPEG_PROCESSES)]

    assert all(asyncio.run(take_all()))
    try:
        with respx.mock(assert_all_called=True) as router:
            router.get(CDN).mock(return_value=httpx.Response(200, content=BODY))
            response = client.get(_tunnel())
        assert response.status_code == 200
        assert response.content == BODY
    finally:
        for _ in range(MAX_FFMPEG_PROCESSES):
            slots.release()


# --- settings (Phase 7, item 1) -------------------------------------------------------

HMAC_KEY_VALUE = "a-shared-tunnel-key-for-every-worker"  # 36 bytes


def test_lifespan_uses_the_hmac_key_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TUNNEL_HMAC_KEY", HMAC_KEY_VALUE)
    with TestClient(app):
        assert app.state.hmac_key == HMAC_KEY_VALUE.encode()


def test_every_startup_gets_the_same_key_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # This is what open question 33 asks for: a restart, or a second worker,
    # signs with the same key.
    monkeypatch.setenv("TUNNEL_HMAC_KEY", HMAC_KEY_VALUE)
    with TestClient(app):
        first = app.state.hmac_key
    with TestClient(app):
        second = app.state.hmac_key
    assert first == second


def test_a_link_from_one_start_passes_the_signature_check_after_a_restart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # verify_tunnel checks the signature (401) before it looks in the store (404).
    # The new start has a new, empty MemoryStore, so the record is gone either
    # way. With the same key the link gets as far as the store: 404, not 401.
    # Phase 8's shared Redis store will turn that 404 into a working link.
    monkeypatch.setenv("TUNNEL_HMAC_KEY", HMAC_KEY_VALUE)
    with TestClient(app):
        url = _tunnel()
    with TestClient(app) as c:
        assert c.get(url).status_code == 404


def test_without_the_variable_a_restart_rejects_old_links() -> None:
    # The same scenario with random keys: the signature check fails first.
    with TestClient(app):
        url = _tunnel()
    with TestClient(app) as c:
        assert c.get(url).status_code == 401


@pytest.mark.parametrize("limit", [1, 16])
def test_lifespan_sizes_the_ffmpeg_pool_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, limit: int
) -> None:
    created: list[int] = []

    class SpySlots(FfmpegSlots):
        def __init__(
            self,
            limit: int = MAX_FFMPEG_PROCESSES,
            *,
            wait_seconds: float = SLOT_WAIT_SECONDS,
        ) -> None:
            created.append(limit)
            super().__init__(limit, wait_seconds=wait_seconds)

    monkeypatch.setattr(app_module, "FfmpegSlots", SpySlots)
    monkeypatch.setenv("MAX_FFMPEG_PROCESSES", str(limit))
    with TestClient(app):
        pass
    assert created == [limit]


@pytest.mark.parametrize(
    ("name", "record"),
    [
        pytest.param("remux", _ffmpeg_record("remux", (CDN,)), id="remux"),
        pytest.param("convert_audio", _AUDIO_RECORD, id="audio"),
        pytest.param("convert_gif", _GIF_RECORD, id="gif"),
    ],
)
@pytest.mark.parametrize(
    ("variable", "expected"),
    [
        pytest.param(None, FFMPEG_BINARY, id="default"),
        pytest.param("/opt/ffmpeg/bin/ffmpeg", "/opt/ffmpeg/bin/ffmpeg", id="set"),
    ],
)
def test_ffmpeg_routes_get_the_binary_from_settings(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    record: TunnelRecord,
    variable: str | None,
    expected: str,
) -> None:
    seen: list[str] = []

    async def fake(
        client: httpx.AsyncClient,
        record: TunnelRecord,
        *,
        slots: FfmpegSlots,
        internal: InternalTunnel,
        binary: str = "not passed by the route",
        priority: int | None = None,
    ) -> Response:
        seen.append(binary)
        return Response(status_code=200)

    monkeypatch.setattr(app_module, name, fake)
    if variable is not None:
        monkeypatch.setenv("FFMPEG_BINARY", variable)
    with TestClient(app) as c:
        c.get(_tunnel(record=record))
    # The default row also proves the route passes binary= itself: the fake's
    # own default would show up here otherwise.
    assert seen == [expected]
