import asyncio
import contextlib
from asyncio.subprocess import DEVNULL, PIPE
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Final

import anyio

FFMPEG_BINARY: Final = "ffmpeg"
BASE_ARGS: Final = ("-nostdin", "-loglevel", "-8")
CHUNK_BYTES: Final = 64 * 1024
KILL_GRACE_SECONDS: Final = 5.0


@dataclass(frozen=True)
class FfmpegProcess:
    process: asyncio.subprocess.Process
    stdout: asyncio.StreamReader


async def start_ffmpeg(
    args: Sequence[str], *, binary: str = FFMPEG_BINARY
) -> FfmpegProcess:
    process = await asyncio.create_subprocess_exec(
        binary, *BASE_ARGS, *args, stdin=DEVNULL, stdout=PIPE, stderr=DEVNULL
    )
    if process.stdout is None:
        raise RuntimeError("Failed to start ffmpeg process with stdout pipe")
    return FfmpegProcess(process=process, stdout=process.stdout)


async def stop_ffmpeg(
    process: asyncio.subprocess.Process, *, grace_seconds: float = KILL_GRACE_SECONDS
) -> None:
    with anyio.CancelScope(shield=True):
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.terminate()

        try:
            await asyncio.wait_for(process.wait(), timeout=grace_seconds)
        except TimeoutError:
            process.kill()

        await process.wait()


async def iter_output(
    stdout: asyncio.StreamReader, first: bytes
) -> AsyncIterator[bytes]:
    yield first
    while True:
        chunk = await stdout.read(CHUNK_BYTES)
        if not chunk:
            break
        yield chunk
