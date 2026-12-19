"""render(): ffmpeg's output as a tunnel response, and ffmpeg always stopped.

Like test_tunnel_proxy.py, the tests run the response the way a server does,
`await response(scope, receive, send)`, with fake ASGI functions, so that they
can end a stream on purpose and check that the ffmpeg process was stopped.

These tests need the real ffmpeg binary (no network: lavfi makes the input).
"""

import asyncio
import contextlib
import shutil
from collections.abc import Sequence

import pytest
from fastapi import Response
from starlette.requests import ClientDisconnect
from starlette.types import Message, Scope, Send

from social_downloader.api import tunnel as tunnel_module
from social_downloader.api.tunnel import BUSY_RETRY_AFTER, _FfmpegResponse, render
from social_downloader.infra.ffmpeg import (
    FFMPEG_BINARY,
    KILL_GRACE_SECONDS,
    FfmpegProcess,
    FfmpegSlots,
    stop_ffmpeg,
)

pytestmark = pytest.mark.skipif(
    shutil.which(FFMPEG_BINARY) is None, reason="ffmpeg is not installed"
)

GIF_ARGS = (
    "-f", "lavfi", "-i", "testsrc=duration=1:size=32x32:rate=5",
    "-f", "gif", "pipe:1",
)  # fmt: skip

# No duration: ffmpeg would write forever, so only a stop can end it.
ENDLESS_GIF_ARGS = (
    "-f", "lavfi", "-i", "testsrc=size=32x32:rate=5",
    "-f", "gif", "pipe:1",
)  # fmt: skip

MISSING_INPUT_ARGS = ("-i", "/nonexistent/input.mp4", "-f", "gif", "pipe:1")


# --- helpers (the same fakes as in test_tunnel_proxy.py) ----------------------------


def _scope(spec_version: str = "2.3") -> Scope:
    return {"type": "http", "asgi": {"spec_version": spec_version}}


async def _client_stays() -> Message:
    """A receive() for a client that never leaves: it waits until cancelled."""
    await asyncio.Event().wait()
    return {"type": "http.disconnect"}  # never reached


async def _read(response: Response) -> bytes:
    chunks: list[bytes] = []

    async def send(message: Message) -> None:
        if message["type"] == "http.response.body" and message.get("body"):
            chunks.append(message["body"])

    await response(_scope(), _client_stays, send)
    return b"".join(chunks)


def _first_chunk_sender(first_chunk: asyncio.Event) -> Send:
    async def send(message: Message) -> None:
        if message["type"] == "http.response.body" and message.get("body"):
            first_chunk.set()

    return send


def _spy_on_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> list[asyncio.subprocess.Process]:
    """Wrap the stop_ffmpeg that api/tunnel.py imported, and record each call.

    This only works if api/tunnel.py looks the name up in its own module
    (`from social_downloader.infra.ffmpeg import stop_ffmpeg`)."""
    calls: list[asyncio.subprocess.Process] = []

    async def spy(
        process: asyncio.subprocess.Process,
        *,
        grace_seconds: float = KILL_GRACE_SECONDS,
    ) -> None:
        calls.append(process)
        await stop_ffmpeg(process, grace_seconds=grace_seconds)

    monkeypatch.setattr(tunnel_module, "stop_ffmpeg", spy)
    return calls


def _render_and_read(
    args: Sequence[str] = GIF_ARGS, filename: str = "x.gif"
) -> tuple[Response, bytes]:
    async def scenario() -> tuple[Response, bytes]:
        response = await render(args, filename, slots=FfmpegSlots())
        return response, await _read(response)

    return asyncio.run(scenario())


# --- the happy path -----------------------------------------------------------------


def test_render_streams_ffmpeg_output() -> None:
    response, body = _render_and_read()
    assert isinstance(response, _FfmpegResponse)
    assert response.status_code == 200
    assert body.startswith(b"GIF89a")


def test_render_reaps_ffmpeg_after_a_normal_finish() -> None:
    response, _ = _render_and_read()
    assert isinstance(response, _FfmpegResponse)
    assert response.ffmpeg.process.returncode == 0


def test_render_sets_content_disposition() -> None:
    response, _ = _render_and_read(filename="twitter_123.gif")
    assert response.headers["content-disposition"] == (
        'attachment; filename="twitter_123.gif"'
    )


@pytest.mark.parametrize("name", ["content-type", "cross-origin-resource-policy"])
def test_render_sets_only_cobalts_headers(name: str) -> None:
    # cobalt's ffmpeg path sets Connection, Content-Disposition and
    # Estimated-Content-Length only (ffmpeg.js:82-88). Cross-Origin-Resource-Policy
    # is a proxy.js header, and Starlette must not invent a content-type.
    response, _ = _render_and_read()
    assert name not in response.headers


def test_render_sets_no_background_task() -> None:
    # The cleanup lives in a `finally`, like _ProxyResponse: Starlette skips a
    # BackgroundTask when the stream ends with an exception.
    response, _ = _render_and_read()
    assert response.background is None


# --- failures before any output give 500 --------------------------------------------
#
# cobalt's closeResponse (shared.js:32-38) sends 500 only while no header has gone
# out. Starlette sends the status before the first chunk, so render reads that
# chunk first.


def test_missing_binary_gives_500() -> None:
    async def scenario() -> Response:
        return await render(
            GIF_ARGS, "x.gif", slots=FfmpegSlots(), binary="no-such-ffmpeg-binary"
        )

    response = asyncio.run(scenario())
    assert not isinstance(response, _FfmpegResponse)
    assert response.status_code == 500
    assert response.body == b""


def test_no_output_gives_500_and_stops_ffmpeg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _spy_on_stop(monkeypatch)
    response, body = _render_and_read(MISSING_INPUT_ARGS)
    assert not isinstance(response, _FfmpegResponse)
    assert response.status_code == 500
    assert body == b""
    assert len(calls) == 1
    assert calls[0].returncode is not None  # reaped


def test_cancel_while_waiting_for_the_first_chunk_stops_ffmpeg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # ffmpeg reads its input from a local server that accepts the connection but
    # never answers, so render is stuck in its first read when the task is
    # cancelled. The handed_over flag must still stop the process.
    calls = _spy_on_stop(monkeypatch)

    async def scenario() -> None:
        connected = asyncio.Event()

        async def silent_server(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            connected.set()
            # read() returns once ffmpeg is gone and the socket closes. The time
            # limit turns a missing stop into a failed test instead of a hang:
            # closing the socket then makes the leftover ffmpeg exit too.
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(reader.read(), 5)
            writer.close()

        server = await asyncio.start_server(silent_server, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        args = ("-i", f"http://127.0.0.1:{port}/video.mp4", "-f", "gif", "pipe:1")

        task = asyncio.create_task(render(args, "x.gif", slots=FfmpegSlots()))
        await connected.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        server.close()
        await server.wait_closed()

    asyncio.run(scenario())
    assert len(calls) == 1
    assert calls[0].returncode is not None


# --- ffmpeg is stopped however the stream ends --------------------------------------
#
# ffmpeg's exit code after a SIGTERM is its own (255 with ffmpeg 8), not -15: it
# catches the signal and exits by itself. A finished run gives 0, so "neither None
# nor 0" means "it was stopped, not left running and not finished".


def test_client_disconnect_stops_ffmpeg() -> None:
    # ASGI 2.3 (uvicorn): the server sends http.disconnect mid-stream.
    async def scenario() -> _FfmpegResponse:
        response = await render(ENDLESS_GIF_ARGS, "x.gif", slots=FfmpegSlots())
        assert isinstance(response, _FfmpegResponse)
        first_chunk = asyncio.Event()

        async def receive() -> Message:
            await first_chunk.wait()
            return {"type": "http.disconnect"}

        await response(_scope("2.3"), receive, _first_chunk_sender(first_chunk))
        return response

    response = asyncio.run(scenario())
    assert response.ffmpeg.process.returncode not in (None, 0)


def test_failing_send_stops_ffmpeg() -> None:
    # ASGI 2.4: send() raises OSError once the client is gone; Starlette turns it
    # into ClientDisconnect, which must still reach the server after the cleanup.
    async def scenario() -> _FfmpegResponse:
        response = await render(ENDLESS_GIF_ARGS, "x.gif", slots=FfmpegSlots())
        assert isinstance(response, _FfmpegResponse)
        body_messages = 0

        async def send(message: Message) -> None:
            nonlocal body_messages
            if message["type"] == "http.response.body":
                body_messages += 1
                if body_messages == 2:
                    raise OSError("connection reset by peer")

        with pytest.raises(ClientDisconnect):
            await response(_scope("2.4"), _client_stays, send)
        return response

    response = asyncio.run(scenario())
    assert response.ffmpeg.process.returncode not in (None, 0)


def test_cancelled_task_stops_ffmpeg() -> None:
    async def scenario() -> _FfmpegResponse:
        response = await render(ENDLESS_GIF_ARGS, "x.gif", slots=FfmpegSlots())
        assert isinstance(response, _FfmpegResponse)
        first_chunk = asyncio.Event()
        task = asyncio.create_task(
            response(_scope(), _client_stays, _first_chunk_sender(first_chunk))
        )
        await first_chunk.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return response

    response = asyncio.run(scenario())
    assert response.ffmpeg.process.returncode not in (None, 0)


# --- Estimated-Content-Length (Phase 6, item 5a) ------------------------------------
#
# cobalt: stream/ffmpeg.js lines 85-88. The header is always sent on an ffmpeg
# tunnel, with -1 when the size can't be guessed (docs/api.md: "returned when real
# Content-Length is not known"). cobalt's web app reads it only when Content-Length
# is missing (web/src/lib/task-manager/workers/fetch.ts lines 38-46).


def _render_with_estimate(estimated_length: int | None) -> Response:
    async def scenario() -> Response:
        response = await render(
            GIF_ARGS, "x.gif", slots=FfmpegSlots(), estimated_length=estimated_length
        )
        await _read(response)  # drain it, so ffmpeg ends and is stopped
        return response

    return asyncio.run(scenario())


# (estimated_length, expected header value)
ESTIMATE_HEADER_CASES = [
    pytest.param(1234, "1234", id="known size"),
    pytest.param(120_000_000, "120000000", id="big gif"),
    pytest.param(None, "-1", id="unknown: -1, as in cobalt"),
]


@pytest.mark.parametrize(("estimated_length", "expected"), ESTIMATE_HEADER_CASES)
def test_estimated_content_length_header(
    estimated_length: int | None, expected: str
) -> None:
    response = _render_with_estimate(estimated_length)
    assert response.status_code == 200
    assert response.headers["estimated-content-length"] == expected


def test_the_default_estimate_is_unknown() -> None:
    # Without estimated_length, render says -1.
    response, _ = _render_and_read()
    assert response.headers["estimated-content-length"] == "-1"


def test_no_real_content_length_on_an_ffmpeg_tunnel() -> None:
    # The estimate is a guess. A real content-length that is wrong would make the
    # client cut the file short or wait forever, so it must never be sent.
    response = _render_with_estimate(estimated_length=1234)
    assert "content-length" not in response.headers


def test_failed_start_has_no_estimate_header() -> None:
    async def scenario() -> Response:
        return await render(
            GIF_ARGS,
            "x.gif",
            slots=FfmpegSlots(),
            estimated_length=1234,
            binary="no-such-ffmpeg-binary",
        )

    response = asyncio.run(scenario())
    assert response.status_code == 500
    assert "estimated-content-length" not in response.headers


# --- the ffmpeg slot: taken before ffmpeg starts, given back once it is dead ---------
#
# Phase 6, item 5b (option C): wait up to wait_seconds for a slot, otherwise 503 with
# Retry-After, and ffmpeg never starts. Every way out of render or of the stream
# must give the slot back exactly once, and only after stop_ffmpeg returned.
#
# Each scenario makes its slots inside its own event loop, and counts the free
# slots at the end with _free_slots.

SHORT_WAIT = 0.05


async def _free_slots(slots: FfmpegSlots) -> int:
    """Take every free slot (each refusal costs one short wait), then give them back."""
    taken = 0
    while await slots.acquire():
        taken += 1
    for _ in range(taken):
        slots.release()
    return taken


async def _stream_until_disconnect(response: Response) -> None:
    """Play a client that reads the first chunk, then leaves."""
    first_chunk = asyncio.Event()

    async def receive() -> Message:
        await first_chunk.wait()
        return {"type": "http.disconnect"}

    await response(_scope("2.3"), receive, _first_chunk_sender(first_chunk))


def test_no_free_slot_gives_503_with_retry_after() -> None:
    async def scenario() -> Response:
        slots = FfmpegSlots(1, wait_seconds=SHORT_WAIT)
        await slots.acquire()  # somebody else's ffmpeg
        return await render(GIF_ARGS, "x.gif", slots=slots)

    response = asyncio.run(scenario())
    assert not isinstance(response, _FfmpegResponse)
    assert response.status_code == 503
    assert response.headers["retry-after"] == BUSY_RETRY_AFTER == "5"
    assert response.body == b""


def test_no_free_slot_never_starts_ffmpeg(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[Sequence[str]] = []

    async def spy(
        args: Sequence[str], *, binary: str = FFMPEG_BINARY, priority: int | None = None
    ) -> FfmpegProcess:
        started.append(args)
        raise AssertionError("ffmpeg must not start without a slot")

    monkeypatch.setattr(tunnel_module, "start_ffmpeg", spy)

    async def scenario() -> Response:
        slots = FfmpegSlots(1, wait_seconds=SHORT_WAIT)
        await slots.acquire()
        return await render(GIF_ARGS, "x.gif", slots=slots)

    assert asyncio.run(scenario()).status_code == 503
    assert started == []


def test_the_slot_is_held_while_the_response_streams() -> None:
    # The route function has returned, but ffmpeg is alive: the slot is still taken.
    async def scenario() -> tuple[bool, int]:
        slots = FfmpegSlots(1, wait_seconds=SHORT_WAIT)
        response = await render(ENDLESS_GIF_ARGS, "x.gif", slots=slots)
        assert isinstance(response, _FfmpegResponse)
        free_before_streaming = await slots.acquire()
        await _stream_until_disconnect(response)
        return free_before_streaming, await _free_slots(slots)

    assert asyncio.run(scenario()) == (False, 1)


def test_the_slot_comes_back_after_a_normal_finish() -> None:
    async def scenario() -> int:
        slots = FfmpegSlots(1, wait_seconds=SHORT_WAIT)
        response = await render(GIF_ARGS, "x.gif", slots=slots)
        await _read(response)
        return await _free_slots(slots)

    assert asyncio.run(scenario()) == 1


def test_the_slot_comes_back_when_ffmpeg_is_missing() -> None:
    async def scenario() -> tuple[int, int]:
        slots = FfmpegSlots(1, wait_seconds=SHORT_WAIT)
        response = await render(
            GIF_ARGS, "x.gif", slots=slots, binary="no-such-ffmpeg-binary"
        )
        return response.status_code, await _free_slots(slots)

    assert asyncio.run(scenario()) == (500, 1)


def test_the_slot_comes_back_when_ffmpeg_writes_nothing() -> None:
    async def scenario() -> tuple[int, int]:
        slots = FfmpegSlots(1, wait_seconds=SHORT_WAIT)
        response = await render(MISSING_INPUT_ARGS, "x.gif", slots=slots)
        return response.status_code, await _free_slots(slots)

    assert asyncio.run(scenario()) == (500, 1)


def test_the_slot_comes_back_after_a_client_disconnect() -> None:
    async def scenario() -> int:
        slots = FfmpegSlots(1, wait_seconds=SHORT_WAIT)
        response = await render(ENDLESS_GIF_ARGS, "x.gif", slots=slots)
        await _stream_until_disconnect(response)
        return await _free_slots(slots)

    assert asyncio.run(scenario()) == 1


def test_the_slot_comes_back_after_a_failing_send() -> None:
    async def scenario() -> int:
        slots = FfmpegSlots(1, wait_seconds=SHORT_WAIT)
        response = await render(ENDLESS_GIF_ARGS, "x.gif", slots=slots)
        body_messages = 0

        async def send(message: Message) -> None:
            nonlocal body_messages
            if message["type"] == "http.response.body":
                body_messages += 1
                if body_messages == 2:
                    raise OSError("connection reset by peer")

        with pytest.raises(ClientDisconnect):
            await response(_scope("2.4"), _client_stays, send)
        return await _free_slots(slots)

    assert asyncio.run(scenario()) == 1


def test_the_slot_comes_back_after_a_cancelled_stream() -> None:
    async def scenario() -> int:
        slots = FfmpegSlots(1, wait_seconds=SHORT_WAIT)
        response = await render(ENDLESS_GIF_ARGS, "x.gif", slots=slots)
        first_chunk = asyncio.Event()
        task = asyncio.create_task(
            response(_scope(), _client_stays, _first_chunk_sender(first_chunk))
        )
        await first_chunk.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return await _free_slots(slots)

    assert asyncio.run(scenario()) == 1


def test_the_slot_comes_back_when_cancelled_before_the_first_chunk() -> None:
    # The same silent server as test_cancel_while_waiting_for_the_first_chunk_*:
    # render is stuck in its first read, so the slot is still render's to give back.
    async def scenario() -> int:
        slots = FfmpegSlots(1, wait_seconds=SHORT_WAIT)
        connected = asyncio.Event()

        async def silent_server(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            connected.set()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(reader.read(), 5)
            writer.close()

        server = await asyncio.start_server(silent_server, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        args = ("-i", f"http://127.0.0.1:{port}/video.mp4", "-f", "gif", "pipe:1")

        task = asyncio.create_task(render(args, "x.gif", slots=slots))
        await connected.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        server.close()
        await server.wait_closed()
        return await _free_slots(slots)

    assert asyncio.run(scenario()) == 1


def test_a_client_that_leaves_while_waiting_takes_no_slot() -> None:
    async def scenario() -> int:
        slots = FfmpegSlots(1, wait_seconds=2.0)
        await slots.acquire()  # somebody else's ffmpeg
        task = asyncio.create_task(render(GIF_ARGS, "x.gif", slots=slots))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        slots.release()
        return await _free_slots(slots)

    assert asyncio.run(scenario()) == 1


def test_the_slot_is_given_back_only_after_ffmpeg_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # While stop_ffmpeg runs (up to 5 s of SIGTERM grace), the dying process still
    # counts: a new ffmpeg must not start next to it.
    free_while_stopping: list[bool] = []
    holder: list[FfmpegSlots] = []

    async def spy(
        process: asyncio.subprocess.Process,
        *,
        grace_seconds: float = KILL_GRACE_SECONDS,
    ) -> None:
        free_while_stopping.append(await holder[0].acquire())
        await stop_ffmpeg(process, grace_seconds=grace_seconds)

    monkeypatch.setattr(tunnel_module, "stop_ffmpeg", spy)

    async def scenario() -> int:
        slots = FfmpegSlots(1, wait_seconds=SHORT_WAIT)
        holder.append(slots)
        response = await render(ENDLESS_GIF_ARGS, "x.gif", slots=slots)
        await _stream_until_disconnect(response)
        return await _free_slots(slots)

    assert asyncio.run(scenario()) == 1
    assert free_while_stopping == [False]


def test_a_waiting_request_starts_when_a_stream_ends() -> None:
    # Option C in action: the second request waits (no 503), and gets the slot as
    # soon as the first ffmpeg is stopped.
    async def scenario() -> tuple[bool, int, bytes, int]:
        slots = FfmpegSlots(1, wait_seconds=5.0)
        first = await render(ENDLESS_GIF_ARGS, "x.gif", slots=slots)
        second_task = asyncio.create_task(render(GIF_ARGS, "y.gif", slots=slots))
        await asyncio.sleep(0.1)
        second_was_waiting = not second_task.done()

        await _stream_until_disconnect(first)
        second = await second_task
        body = await _read(second)
        return second_was_waiting, second.status_code, body, await _free_slots(slots)

    waiting, status, body, free = asyncio.run(scenario())
    assert waiting is True
    assert status == 200
    assert body.startswith(b"GIF89a")
    assert free == 1
