"""estimate_tunnel_length(), and the multiplier each ffmpeg route passes to it
(Phase 6, item 5a).

cobalt: stream/shared.js lines 56-79 (`estimateTunnelLength`), stream/ffmpeg.js
lines 85-88 (`render` awaits it before the first byte), 152 (remux: the default 1.1),
184-189 (convertAudio), 204-209 (convertGif: 60).

The CDN is respx, so these tests need neither the network nor ffmpeg.
"""

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import httpx
import pytest
import respx
from fastapi import Response

from social_downloader.api import tunnel as tunnel_module
from social_downloader.api.tunnel import (
    convert_audio,
    convert_gif,
    estimate_tunnel_length,
    remux,
)
from social_downloader.domain.action import AudioSettings, ProcessingType, TunnelPlan
from social_downloader.domain.estimate import GIF_MULTIPLIER, REMUX_MULTIPLIER
from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.infra.ffmpeg import FFMPEG_BINARY, FfmpegSlots
from social_downloader.infra.http import GENERIC_USER_AGENT
from social_downloader.infra.internal_tunnel import InternalTunnel

VIDEO = "https://cdn.example/v.mp4"
AUDIO = "https://cdn.example/a.m4a"
MP3_128 = AudioSettings(format="mp3", bitrate="128", copy=False)


def _record(
    processing: ProcessingType = "remux",
    urls: Sequence[str] = (VIDEO,),
    *,
    filename: str = "tiktok_1.mp4",
    is_hls: bool = False,
    audio: AudioSettings | None = None,
    headers: dict[str, str] | None = None,
) -> TunnelRecord:
    return TunnelRecord(
        plan=TunnelPlan(
            processing=processing,
            urls=tuple(urls),
            filename=filename,
            is_hls=is_hls,
            audio=audio,
        ),
        service="tiktok",
        headers={"cookie": "tt=1"} if headers is None else headers,
    )


def _length(size: int) -> httpx.Response:
    return httpx.Response(200, headers={"content-length": str(size)})


def _estimate(record: TunnelRecord, multiplier: float = 1.1) -> int | None:
    async def scenario() -> int | None:
        async with httpx.AsyncClient() as client:
            return await estimate_tunnel_length(client, record, multiplier)

    return asyncio.run(scenario())


# --- estimate_tunnel_length ---------------------------------------------------------


def test_one_input() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.head(VIDEO).mock(return_value=_length(1000))
        assert _estimate(_record()) == 1100


def test_merge_probes_both_inputs_and_adds_them() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.head(VIDEO).mock(return_value=_length(1000))
        router.head(AUDIO).mock(return_value=_length(500))
        assert _estimate(_record("merge", (VIDEO, AUDIO))) == 1650


def test_the_multiplier_is_applied() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.head(VIDEO).mock(return_value=_length(1000))
        assert _estimate(_record("gif", filename="x.gif"), 60.0) == 60_000


def test_one_failed_probe_gives_none() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.head(VIDEO).mock(return_value=_length(1000))
        router.head(AUDIO).mock(return_value=httpx.Response(404))
        assert _estimate(_record("merge", (VIDEO, AUDIO))) is None


def test_hls_gives_none_without_a_request() -> None:
    # cobalt has its own HLS probe; no extractor makes HLS plans before Phase 9.
    with respx.mock(assert_all_called=False) as router:
        route = router.head(VIDEO).mock(return_value=_length(1000))
        assert _estimate(_record(is_hls=True)) is None
    assert not route.called


def test_probes_send_the_upstream_headers() -> None:
    # The same headers ffmpeg sends (ADR 0014), so the CDN answers the probe the
    # way it answers ffmpeg. identity matters: gzip would change content-length.
    with respx.mock(assert_all_called=True) as router:
        video = router.head(VIDEO).mock(return_value=_length(1000))
        audio = router.head(AUDIO).mock(return_value=_length(500))
        _estimate(_record("merge", (VIDEO, AUDIO)))
    for route in (video, audio):
        headers = route.calls.last.request.headers
        assert route.calls.last.request.method == "HEAD"
        assert headers["cookie"] == "tt=1"
        assert headers["user-agent"] == GENERIC_USER_AGENT
        assert headers["referer"] == "https://www.tiktok.com/"
        assert headers["accept-encoding"] == "identity"
        assert "range" not in headers


def test_probes_run_at_the_same_time() -> None:
    # Each fake CDN answer waits until the other probe has started too. If the
    # probes ran one after the other, the first would wait alone and give up
    # (500), and the estimate would be None.
    started = 0

    async def wait_for_both(request: httpx.Request) -> httpx.Response:
        nonlocal started
        started += 1
        if started == 2:
            both_started.set()
        try:
            await asyncio.wait_for(both_started.wait(), timeout=1.0)
        except TimeoutError:
            return httpx.Response(500)
        return _length(100)

    both_started = asyncio.Event()
    with respx.mock(assert_all_called=True) as router:
        router.head(VIDEO).mock(side_effect=wait_for_both)
        router.head(AUDIO).mock(side_effect=wait_for_both)
        assert _estimate(_record("merge", (VIDEO, AUDIO))) == 220


# --- each route passes its multiplier, then the estimate to render ------------------


@dataclass
class _Spies:
    estimates: list[tuple[TunnelRecord, float]] = field(default_factory=list)
    renders: list[int | None] = field(default_factory=list)
    slots_seen: list[FfmpegSlots] = field(default_factory=list)
    estimate_result: int | None = 4242


@pytest.fixture
def spies(monkeypatch: pytest.MonkeyPatch) -> _Spies:
    """Replace estimate_tunnel_length and render where api/tunnel.py looks them up."""
    spies = _Spies()

    async def fake_estimate(
        client: httpx.AsyncClient, record: TunnelRecord, multiplier: float
    ) -> int | None:
        spies.estimates.append((record, multiplier))
        return spies.estimate_result

    async def fake_render(
        args: Sequence[str],
        filename: str,
        *,
        slots: FfmpegSlots,
        estimated_length: int | None = None,
        binary: str = FFMPEG_BINARY,
        priority: int | None = None,
        cleanup: Callable[[], None] = lambda: None,
    ) -> Response:
        spies.renders.append(estimated_length)
        spies.slots_seen.append(slots)
        return Response(status_code=200)

    monkeypatch.setattr(tunnel_module, "estimate_tunnel_length", fake_estimate)
    monkeypatch.setattr(tunnel_module, "render", fake_render)
    return spies


def _run_remux(record: TunnelRecord, slots: FfmpegSlots | None = None) -> Response:
    async def scenario() -> Response:
        nonlocal slots
        slots = FfmpegSlots() if slots is None else slots
        async with httpx.AsyncClient() as client:
            return await remux(
                client, record, slots=slots, internal=InternalTunnel(client)
            )

    return asyncio.run(scenario())


def _run_audio(record: TunnelRecord, slots: FfmpegSlots | None = None) -> Response:
    async def scenario() -> Response:
        nonlocal slots
        slots = FfmpegSlots() if slots is None else slots
        async with httpx.AsyncClient() as client:
            return await convert_audio(
                client, record, slots=slots, internal=InternalTunnel(client)
            )

    return asyncio.run(scenario())


def _run_gif(record: TunnelRecord, slots: FfmpegSlots | None = None) -> Response:
    async def scenario() -> Response:
        nonlocal slots
        slots = FfmpegSlots() if slots is None else slots
        async with httpx.AsyncClient() as client:
            return await convert_gif(
                client, record, slots=slots, internal=InternalTunnel(client)
            )

    return asyncio.run(scenario())


@pytest.mark.parametrize(
    "record",
    [
        pytest.param(_record("merge", (VIDEO, AUDIO)), id="merge"),
        pytest.param(_record("remux"), id="remux"),
        pytest.param(_record("mute", filename="tiktok_1_mute.mp4"), id="mute"),
    ],
)
def test_remux_uses_the_remux_multiplier(spies: _Spies, record: TunnelRecord) -> None:
    _run_remux(record)
    assert spies.estimates == [(record, REMUX_MULTIPLIER)]
    assert spies.renders == [4242]


# (audio settings, expected multiplier = audio_multiplier * 1.1)
AUDIO_MULTIPLIER_CASES = [
    pytest.param(MP3_128, 1.1, id="mp3 128"),
    pytest.param(
        AudioSettings(format="mp3", bitrate="320", copy=False), 2.75, id="320"
    ),
    pytest.param(AudioSettings(format="opus", bitrate="64", copy=False), 0.55, id="64"),
    pytest.param(AudioSettings(format="m4a", bitrate="320", copy=True), 1.1, id="copy"),
    pytest.param(
        AudioSettings(format="wav", bitrate="128", copy=False),
        1411 / 128 * 1.1,
        id="wav",
    ),
]


@pytest.mark.parametrize(("audio", "expected"), AUDIO_MULTIPLIER_CASES)
def test_convert_audio_multiplier(
    spies: _Spies, audio: AudioSettings, expected: float
) -> None:
    record = _record("audio", filename="tiktok_1_audio.mp3", audio=audio)
    _run_audio(record)
    assert len(spies.estimates) == 1
    seen_record, multiplier = spies.estimates[0]
    assert seen_record == record
    assert multiplier == pytest.approx(expected)
    assert spies.renders == [4242]


def test_convert_gif_uses_the_gif_multiplier(spies: _Spies) -> None:
    record = _record("gif", filename="twitter_1.gif")
    _run_gif(record)
    assert spies.estimates == [(record, GIF_MULTIPLIER)]
    assert spies.renders == [4242]


def test_unknown_estimate_reaches_render_as_none(spies: _Spies) -> None:
    spies.estimate_result = None
    _run_remux(_record())
    assert spies.renders == [None]


# A refused plan answers 500 before any probe: no request to the CDN for nothing.
CRLF = {"cookie": "c=1\r\nX-Evil: 1"}


def test_refused_remux_plan_sends_no_probe(spies: _Spies) -> None:
    response = _run_remux(_record("merge", (VIDEO,)))
    assert response.status_code == 500
    assert spies.estimates == []


def test_remux_with_bad_headers_sends_no_probe(spies: _Spies) -> None:
    response = _run_remux(_record(headers=CRLF))
    assert response.status_code == 500
    assert spies.estimates == []


def test_refused_audio_plan_sends_no_probe(spies: _Spies) -> None:
    response = _run_audio(_record("audio", filename="x_audio.mp3", audio=None))
    assert response.status_code == 500
    assert spies.estimates == []


def test_audio_with_bad_headers_sends_no_probe(spies: _Spies) -> None:
    record = _record("audio", filename="x_audio.mp3", audio=MP3_128, headers=CRLF)
    response = _run_audio(record)
    assert response.status_code == 500
    assert spies.estimates == []


def test_refused_gif_plan_sends_no_probe(spies: _Spies) -> None:
    response = _run_gif(_record("gif", (VIDEO, AUDIO), filename="x.gif"))
    assert response.status_code == 500
    assert spies.estimates == []


def test_gif_with_bad_headers_sends_no_probe(spies: _Spies) -> None:
    response = _run_gif(_record("gif", filename="x.gif", headers=CRLF))
    assert response.status_code == 500
    assert spies.estimates == []


# --- each route hands its slots to render (Phase 6, item 5b) --------------------------


@pytest.mark.parametrize(
    ("run", "record"),
    [
        pytest.param(_run_remux, _record(), id="remux"),
        pytest.param(
            _run_audio,
            _record("audio", filename="tiktok_1_audio.mp3", audio=MP3_128),
            id="audio",
        ),
        pytest.param(_run_gif, _record("gif", filename="twitter_1.gif"), id="gif"),
    ],
)
def test_each_route_passes_its_slots_to_render(
    spies: _Spies,
    run: Callable[[TunnelRecord, FfmpegSlots | None], Response],
    record: TunnelRecord,
) -> None:
    slots = FfmpegSlots()
    run(record, slots)
    assert len(spies.slots_seen) == 1
    assert spies.slots_seen[0] is slots  # the same pool, not a new one
