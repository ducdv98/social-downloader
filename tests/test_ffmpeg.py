"""The ffmpeg runner's process side: start_ffmpeg, stop_ffmpeg and iter_output.

The ffmpeg tests need the real binary and no network: lavfi's `testsrc` makes a
tiny video inside ffmpeg itself. stop_ffmpeg works on any process, so its tests
use small Python children instead, which can be made to ignore SIGTERM.

A negative returncode means "killed by that signal": -15 is SIGTERM, -9 is SIGKILL.
"""

import asyncio
import contextlib
import shutil
import signal
import sys
import time

import anyio
import pytest

from social_downloader.infra.ffmpeg import (
    BASE_ARGS,
    CHUNK_BYTES,
    FFMPEG_BINARY,
    KILL_GRACE_SECONDS,
    MAX_FFMPEG_PROCESSES,
    SLOT_WAIT_SECONDS,
    FfmpegSlots,
    iter_output,
    start_ffmpeg,
    stop_ffmpeg,
)

needs_ffmpeg = pytest.mark.skipif(
    shutil.which(FFMPEG_BINARY) is None, reason="ffmpeg is not installed"
)

# One second of a 32x32 test picture at 5 frames per second, as a GIF on stdout.
GIF_ARGS = (
    "-f", "lavfi", "-i", "testsrc=duration=1:size=32x32:rate=5",
    "-f", "gif", "pipe:1",
)  # fmt: skip

# No duration: ffmpeg writes forever, so only a stop can end it.
ENDLESS_GIF_ARGS = (
    "-f", "lavfi", "-i", "testsrc=size=32x32:rate=5",
    "-f", "gif", "pipe:1",
)  # fmt: skip

# An input that doesn't exist: ffmpeg exits without writing a byte.
MISSING_INPUT_ARGS = ("-i", "/nonexistent/input.mp4", "-f", "gif", "pipe:1")


# --- constants ----------------------------------------------------------------------


def test_base_args() -> None:
    # -nostdin: ffmpeg must not read keypresses from the server's terminal.
    # -loglevel -8: cobalt's value (ffmpeg.js:68), fully quiet.
    assert BASE_ARGS == ("-nostdin", "-loglevel", "-8")


def test_chunk_size() -> None:
    assert CHUNK_BYTES == 64 * 1024


# --- start_ffmpeg -------------------------------------------------------------------


@needs_ffmpeg
def test_start_ffmpeg_streams_the_media_on_stdout() -> None:
    async def scenario() -> tuple[bytes, int | None]:
        ffmpeg = await start_ffmpeg(GIF_ARGS)
        output = await ffmpeg.stdout.read()  # no size: read until the end
        await stop_ffmpeg(ffmpeg.process)
        return output, ffmpeg.process.returncode

    output, returncode = asyncio.run(scenario())
    assert output.startswith(b"GIF89a")  # nothing but media, no log lines
    assert returncode == 0


@needs_ffmpeg
def test_stdout_is_the_only_pipe() -> None:
    # stdin and stderr are DEVNULL, so asyncio gives no stream for them. A stderr
    # PIPE that nobody reads would fill up and freeze ffmpeg (a deadlock).
    async def scenario() -> tuple[object, object]:
        ffmpeg = await start_ffmpeg(GIF_ARGS)
        await stop_ffmpeg(ffmpeg.process)
        return ffmpeg.process.stdin, ffmpeg.process.stderr

    stdin, stderr = asyncio.run(scenario())
    assert stdin is None
    assert stderr is None


def test_start_ffmpeg_with_a_missing_binary_raises() -> None:
    with pytest.raises(FileNotFoundError):
        asyncio.run(start_ffmpeg(GIF_ARGS, binary="no-such-ffmpeg-binary"))


@needs_ffmpeg
def test_missing_input_gives_no_output() -> None:
    async def scenario() -> tuple[bytes, int | None]:
        ffmpeg = await start_ffmpeg(MISSING_INPUT_ARGS)
        first = await ffmpeg.stdout.read(CHUNK_BYTES)
        await stop_ffmpeg(ffmpeg.process)
        return first, ffmpeg.process.returncode

    first, returncode = asyncio.run(scenario())
    assert first == b""  # end of stream at once
    assert returncode not in (None, 0)  # ffmpeg reports the failure itself


# --- stop_ffmpeg --------------------------------------------------------------------

# Both children print "ready" once they are set up, so the test never signals a
# process that hasn't installed its handler yet.
SLEEPER = "import time; print('ready', flush=True); time.sleep(60)"
STUBBORN = (
    "import signal, time; "
    "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
    "print('ready', flush=True); "
    "time.sleep(60)"
)


async def _python_child(code: str) -> asyncio.subprocess.Process:
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", code, stdout=asyncio.subprocess.PIPE
    )
    assert process.stdout is not None
    assert await process.stdout.readline() == b"ready\n"
    return process


def test_stop_on_a_finished_process_does_nothing() -> None:
    async def scenario() -> int | None:
        process = await asyncio.create_subprocess_exec(sys.executable, "-c", "pass")
        await process.wait()
        await stop_ffmpeg(process)
        return process.returncode

    assert asyncio.run(scenario()) == 0


def test_stop_terminates_a_running_process() -> None:
    async def scenario() -> int | None:
        process = await _python_child(SLEEPER)
        await stop_ffmpeg(process)
        return process.returncode

    assert asyncio.run(scenario()) == -signal.SIGTERM


def test_stop_kills_a_process_that_ignores_sigterm() -> None:
    async def scenario() -> tuple[int | None, float]:
        process = await _python_child(STUBBORN)
        started = time.monotonic()
        await stop_ffmpeg(process, grace_seconds=0.2)
        return process.returncode, time.monotonic() - started

    returncode, elapsed = asyncio.run(scenario())
    assert returncode == -signal.SIGKILL
    assert elapsed < 2  # the grace period, not the child's 60-second sleep


def test_stop_finishes_inside_a_cancelled_anyio_scope() -> None:
    # anyio cancels every await inside a cancelled scope, including the waits in
    # stop_ffmpeg. Without its own shield, the SIGKILL would never be sent and the
    # stubborn child would keep running.
    async def scenario() -> int | None:
        process = await _python_child(STUBBORN)
        with anyio.CancelScope() as scope:
            scope.cancel()
            await stop_ffmpeg(process, grace_seconds=0.2)
        return process.returncode

    assert asyncio.run(scenario()) == -signal.SIGKILL


def test_stop_twice_is_safe() -> None:
    async def scenario() -> int | None:
        process = await _python_child(SLEEPER)
        await stop_ffmpeg(process)
        await stop_ffmpeg(process)
        return process.returncode

    assert asyncio.run(scenario()) == -signal.SIGTERM


# --- stop_ffmpeg with a full, unread stdout --------------------------------------
#
# Found in Phase 6, item 5b. When the client leaves, nobody reads ffmpeg's stdout any
# more: the OS pipe (64 KiB) and the StreamReader's buffer fill up, and asyncio stops
# reading the pipe. process.wait() returns only once the process has exited AND its
# pipes are closed, and an unread pipe never closes, so wait() hung forever, even
# after SIGKILL (Python docs: "wait() can deadlock when using stdout=PIPE").
# stop_ffmpeg must read and throw away stdout while it stops the process.

# Both children print "ready", then write to stdout forever.
FLOOD = (
    "import sys\n"
    "print('ready', flush=True)\n"
    "chunk = b'x' * 65536\n"
    "while True: sys.stdout.buffer.write(chunk)"
)
STUBBORN_FLOOD = (
    "import signal, sys\n"
    "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    "print('ready', flush=True)\n"
    "chunk = b'x' * 65536\n"
    "while True: sys.stdout.buffer.write(chunk)"
)

# Long enough for the pipe and the StreamReader buffer to fill up.
FILL_SECONDS = 0.3
# A stop that takes longer than this is a hang, not a slow stop.
HANG_LIMIT = 8.0


async def _stop_or_fail(
    process: asyncio.subprocess.Process, *, grace_seconds: float = KILL_GRACE_SECONDS
) -> float:
    """Run stop_ffmpeg, and turn a hang into a failed test instead of a stuck suite."""
    started = time.monotonic()
    try:
        await asyncio.wait_for(
            stop_ffmpeg(process, grace_seconds=grace_seconds), HANG_LIMIT
        )
    except TimeoutError:
        # Clean up what stop_ffmpeg couldn't: kill, read the pipe to its end, reap.
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        if process.stdout is not None:
            while await process.stdout.read(CHUNK_BYTES):
                pass
        await process.wait()
        pytest.fail(f"stop_ffmpeg hung for {HANG_LIMIT} s with a full stdout")
    return time.monotonic() - started


def test_stop_finishes_when_stdout_is_full_and_unread() -> None:
    async def scenario() -> tuple[int | None, float, bool]:
        process = await _python_child(FLOOD)
        await asyncio.sleep(FILL_SECONDS)
        elapsed = await _stop_or_fail(process)
        assert process.stdout is not None
        return process.returncode, elapsed, process.stdout.at_eof()

    returncode, elapsed, at_eof = asyncio.run(scenario())
    assert returncode == -signal.SIGTERM
    assert elapsed < 2  # SIGTERM was enough: no grace period spent
    assert at_eof  # stdout was read to its end


def test_stop_kills_a_stubborn_child_with_a_full_stdout() -> None:
    async def scenario() -> tuple[int | None, float]:
        process = await _python_child(STUBBORN_FLOOD)
        await asyncio.sleep(FILL_SECONDS)
        elapsed = await _stop_or_fail(process, grace_seconds=0.2)
        return process.returncode, elapsed

    returncode, elapsed = asyncio.run(scenario())
    assert returncode == -signal.SIGKILL
    assert elapsed < 2  # the grace period, then SIGKILL, then a quick reap


@needs_ffmpeg
def test_stop_lets_ffmpeg_exit_cleanly_after_the_reader_left() -> None:
    # The real case: an endless GIF whose client left after the first chunk.
    # Blocked on a full pipe, ffmpeg can't finish its own clean exit after SIGTERM;
    # once its output drains, it exits by itself, well before the SIGKILL.
    async def scenario() -> tuple[int | None, float]:
        ffmpeg = await start_ffmpeg(ENDLESS_GIF_ARGS)
        assert await ffmpeg.stdout.read(CHUNK_BYTES)
        await asyncio.sleep(FILL_SECONDS)
        elapsed = await _stop_or_fail(ffmpeg.process)
        return ffmpeg.process.returncode, elapsed

    returncode, elapsed = asyncio.run(scenario())
    assert returncode not in (None, 0, -signal.SIGKILL)  # stopped, not killed
    assert elapsed < KILL_GRACE_SECONDS


# --- iter_output --------------------------------------------------------------------
#
# A StreamReader can be fed by hand, so no process is needed here. It has to be
# created inside a running event loop, which is why it is built in the coroutine.


def _output(first: bytes, rest: bytes) -> list[bytes]:
    async def scenario() -> list[bytes]:
        stdout = asyncio.StreamReader()
        if rest:
            stdout.feed_data(rest)
        stdout.feed_eof()
        return [chunk async for chunk in iter_output(stdout, first)]

    return asyncio.run(scenario())


def test_iter_output_yields_first_then_the_rest() -> None:
    assert _output(b"F", b"abc") == [b"F", b"abc"]


def test_iter_output_with_nothing_after_first() -> None:
    assert _output(b"F", b"") == [b"F"]


def test_iter_output_reads_in_bounded_chunks() -> None:
    rest = b"x" * (CHUNK_BYTES * 2 + 1)
    chunks = _output(b"F", rest)
    assert b"".join(chunks) == b"F" + rest
    assert all(0 < len(chunk) <= CHUNK_BYTES for chunk in chunks)


# --- FfmpegSlots: at most N ffmpeg processes, wait a little, then give up ------------
#
# Phase 6, item 5b. cobalt has no cap (only `nice`, stream/ffmpeg.js:50-55), so this
# is ours. Each test makes its slots inside its own event loop: asyncio's
# semaphores bind to the loop that first waits on them.

# How long a test is willing to wait for a refusal: short, so the suite stays fast.
SHORT_WAIT = 0.05


def test_slot_constants() -> None:
    assert MAX_FFMPEG_PROCESSES == 4
    assert SLOT_WAIT_SECONDS == 5.0


@pytest.mark.parametrize("limit", [0, -1, -4])
def test_a_limit_below_one_is_refused(limit: int) -> None:
    # A cap of 0 would answer 503 to everyone; Phase 7 reads it from the environment.
    with pytest.raises(ValueError):
        FfmpegSlots(limit)


@pytest.mark.parametrize("limit", [1, 2, 3])
def test_acquire_succeeds_up_to_the_limit_then_refuses(limit: int) -> None:
    async def scenario() -> list[bool]:
        slots = FfmpegSlots(limit, wait_seconds=SHORT_WAIT)
        return [await slots.acquire() for _ in range(limit + 1)]

    assert asyncio.run(scenario()) == [True] * limit + [False]


def test_the_default_limit_is_max_ffmpeg_processes() -> None:
    async def scenario() -> list[bool]:
        slots = FfmpegSlots(wait_seconds=SHORT_WAIT)
        return [await slots.acquire() for _ in range(MAX_FFMPEG_PROCESSES + 1)]

    assert asyncio.run(scenario()) == [True] * MAX_FFMPEG_PROCESSES + [False]


def test_a_refusal_waits_about_wait_seconds() -> None:
    async def scenario() -> tuple[bool, float]:
        slots = FfmpegSlots(1, wait_seconds=0.2)
        await slots.acquire()
        started = time.monotonic()
        result = await slots.acquire()
        return result, time.monotonic() - started

    result, elapsed = asyncio.run(scenario())
    assert result is False
    assert 0.19 <= elapsed < 1.0  # it waited (asyncio may wake a hair early)


def test_release_frees_a_slot() -> None:
    async def scenario() -> list[bool]:
        slots = FfmpegSlots(1, wait_seconds=SHORT_WAIT)
        first = await slots.acquire()
        slots.release()
        return [first, await slots.acquire(), await slots.acquire()]

    assert asyncio.run(scenario()) == [True, True, False]


def test_a_waiter_gets_the_slot_as_soon_as_it_is_released() -> None:
    async def scenario() -> tuple[bool, bool]:
        slots = FfmpegSlots(1, wait_seconds=2.0)
        await slots.acquire()
        waiter = asyncio.create_task(slots.acquire())
        await asyncio.sleep(0.05)
        still_waiting = not waiter.done()
        slots.release()
        return still_waiting, await waiter

    assert asyncio.run(scenario()) == (True, True)


def test_a_timed_out_wait_takes_no_slot() -> None:
    # After a refusal the pool must still have exactly one slot, not zero or two.
    async def scenario() -> list[bool]:
        slots = FfmpegSlots(1, wait_seconds=SHORT_WAIT)
        await slots.acquire()
        refused = await slots.acquire()
        slots.release()
        return [refused, await slots.acquire(), await slots.acquire()]

    assert asyncio.run(scenario()) == [False, True, False]


def test_a_cancelled_wait_raises_and_takes_no_slot() -> None:
    # A client that leaves while waiting: CancelledError must go through (it is not
    # a refusal, so no False), and the pool must still have exactly one slot.
    async def scenario() -> list[bool]:
        slots = FfmpegSlots(1, wait_seconds=0.2)
        await slots.acquire()
        waiter = asyncio.create_task(slots.acquire())
        await asyncio.sleep(0.01)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        slots.release()
        return [await slots.acquire(), await slots.acquire()]

    assert asyncio.run(scenario()) == [True, False]


def test_releasing_twice_raises() -> None:
    # BoundedSemaphore: a double release is a bug, so it must crash instead of
    # silently raising the cap from 1 to 2.
    async def scenario() -> None:
        slots = FfmpegSlots(1, wait_seconds=SHORT_WAIT)
        await slots.acquire()
        slots.release()
        with pytest.raises(ValueError):
            slots.release()

    asyncio.run(scenario())


def test_release_without_acquire_raises() -> None:
    async def scenario() -> None:
        slots = FfmpegSlots(2, wait_seconds=SHORT_WAIT)
        with pytest.raises(ValueError):
            slots.release()

    asyncio.run(scenario())
