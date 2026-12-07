import heapq
import time
from dataclasses import dataclass

from social_downloader.domain.ratelimit import Hit
from social_downloader.infra.memory_store import Clock


@dataclass
class _Window:  # not frozen: count changes in place
    count: int
    reset_at: float


class MemoryRateLimitStore:
    def __init__(self, clock: Clock = time.monotonic) -> None:
        self._clock = clock
        self._windows: dict[str, _Window] = {}
        self._expiry_heap: list[tuple[float, str]] = []

    def __len__(self) -> int:
        return len(self._windows)

    def _sweep(self, now: float) -> None:
        while self._expiry_heap and self._expiry_heap[0][0] <= now:
            _, key = heapq.heappop(self._expiry_heap)
            window = self._windows.get(key)
            if window is not None and window.reset_at <= now:
                del self._windows[key]

    async def hit(self, key: str, window_seconds: int) -> Hit:
        if window_seconds < 1:
            raise ValueError("window_seconds must be at least 1")
        now = self._clock()
        self._sweep(now)
        window = self._windows.get(key)
        if window is None:
            window = _Window(count=1, reset_at=now + window_seconds)
            self._windows[key] = window
            heapq.heappush(self._expiry_heap, (window.reset_at, key))
        else:
            window.count += 1
        return Hit(count=window.count, reset_after=window.reset_at - now)
