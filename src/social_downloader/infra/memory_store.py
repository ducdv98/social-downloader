import heapq
import time
from collections.abc import Callable
from dataclasses import dataclass

type Clock = Callable[[], float]


@dataclass(frozen=True)
class _Entry:
    value: bytes
    expires_at: float


class MemoryStore:
    def __init__(self, clock: Clock = time.monotonic) -> None:
        self._clock = clock
        self._entries: dict[str, _Entry] = {}
        self._expiry_heap: list[tuple[float, str]] = []

    def __len__(self) -> int:
        return len(self._entries)

    def _sweep(self, now: float) -> None:
        while self._expiry_heap and self._expiry_heap[0][0] <= now:
            _, key = heapq.heappop(self._expiry_heap)
            entry = self._entries.get(key)
            if entry is not None and entry.expires_at <= now:
                del self._entries[key]

    async def get(self, key: str) -> bytes | None:
        now = self._clock()
        self._sweep(now)
        entry = self._entries.get(key)
        return None if entry is None else entry.value

    async def set(self, key: str, value: bytes, ttl_seconds: int) -> None:
        if ttl_seconds < 1:
            raise ValueError("ttl_seconds must be at least 1")
        now = self._clock()
        self._sweep(now)
        expires_at = now + ttl_seconds
        self._entries[key] = _Entry(value=value, expires_at=expires_at)
        heapq.heappush(self._expiry_heap, (expires_at, key))
