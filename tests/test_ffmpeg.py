"""The ffmpeg runner's process side: start_ffmpeg, stop_ffmpeg and iter_output.

The ffmpeg tests need the real binary and no network: lavfi's `testsrc` makes a
tiny video inside ffmpeg itself. stop_ffmpeg works on any process, so its tests
use small Python children instead, which can be made to ignore SIGTERM.

A negative returncode means "killed by that signal": -15 is SIGTERM, -9 is SIGKILL.
"""

import asyncio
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
