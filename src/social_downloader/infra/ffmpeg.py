import asyncio
import contextlib
import os
from asyncio.subprocess import DEVNULL, PIPE
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Final

import anyio

FFMPEG_BINARY: Final = "ffmpeg"
BASE_ARGS: Final = ("-nostdin", "-loglevel", "-8")
CHUNK_BYTES: Final = 64 * 1024
KILL_GRACE_SECONDS: Final = 5.0

MAX_FFMPEG_PROCESSES: Final = 4
SLOT_WAIT_SECONDS: Final = 5.0


@dataclass(frozen=True)
class FfmpegProcess:
    process: asyncio.subprocess.Process
    stdout: asyncio.StreamReader


class FfmpegSlots:
    def __init__(
        self,
        limit: int = MAX_FFMPEG_PROCESSES,
        *,
        wait_seconds: float = SLOT_WAIT_SECONDS,
    ) -> None:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        self._semaphore = asyncio.BoundedSemaphore(limit)
        self._wait_seconds = wait_seconds

    async def acquire(self) -> bool:
        try:
            async with asyncio.timeout(self._wait_seconds):
                await self._semaphore.acquire()
        except TimeoutError:
            return False
        return True

    def release(self) -> None:
        self._semaphore.release()


async def _discard(stdout: asyncio.StreamReader) -> None:
    while await stdout.read(CHUNK_BYTES):
        pass


async def start_ffmpeg(
    args: Sequence[str], *, binary: str = FFMPEG_BINARY, priority: int | None = None
) -> FfmpegProcess:
    # ffmpeg reads the internal tunnel over loopback. The Python server applies
    # the operator's proxy settings when it fetches the upstream media.
    env = {
        name: value
        for name, value in os.environ.items()
        if name.lower() not in {"http_proxy", "https_proxy", "all_proxy"}
    }
    command = (binary, *BASE_ARGS, *args)
    if priority is not None:
        command = ("nice", "-n", str(priority), *command)
    process = await asyncio.create_subprocess_exec(
        *command, stdin=DEVNULL, stdout=PIPE, stderr=DEVNULL, env=env
    )
    if process.stdout is None:
        raise RuntimeError("Failed to start ffmpeg process with stdout pipe")
    return FfmpegProcess(process=process, stdout=process.stdout)


async def stop_ffmpeg(
    process: asyncio.subprocess.Process, *, grace_seconds: float = KILL_GRACE_SECONDS
) -> None:
    with anyio.CancelScope(shield=True):
        drain = (
            asyncio.create_task(_discard(process.stdout))
            if process.stdout is not None
            else None
        )
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.terminate()

        try:
            await asyncio.wait_for(process.wait(), timeout=grace_seconds)
        except TimeoutError:
            process.kill()

        await process.wait()
        if drain is not None:
            await drain


async def iter_output(
    stdout: asyncio.StreamReader, first: bytes
) -> AsyncIterator[bytes]:
    yield first
    while True:
        chunk = await stdout.read(CHUNK_BYTES)
        if not chunk:
            break
        yield chunk
