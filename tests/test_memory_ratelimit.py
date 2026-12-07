import asyncio

import pytest

from social_downloader.domain.ratelimit import Hit, RateLimitStore
from social_downloader.infra.memory_ratelimit import MemoryRateLimitStore

# --- helpers --------------------------------------------------------------------------
#
# The store reads the time through the clock it is given, so a test moves time
# forward by changing `clock.now` instead of sleeping.


class FakeClock:
    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _make() -> tuple[MemoryRateLimitStore, FakeClock]:
    clock = FakeClock()
    return MemoryRateLimitStore(clock=clock), clock


def _hit(store: MemoryRateLimitStore, key: str, window_seconds: int = 60) -> Hit:
    return asyncio.run(store.hit(key, window_seconds))


# --- the Protocol ---------------------------------------------------------------------


def test_memory_store_fits_the_rate_limit_store_protocol() -> None:
    # mypy checks this line: the store must have the Protocol's hit shape.
    store: RateLimitStore = MemoryRateLimitStore()
    assert store is not None


def test_protocol_can_be_checked_at_runtime() -> None:
    # get_rate_limit_store (api/app.py) checks app.state with isinstance, which
    # only works on a Protocol marked @runtime_checkable (Phase 7, item 2c).
    assert isinstance(MemoryRateLimitStore(), RateLimitStore)


def test_runtime_check_rejects_an_object_without_hit() -> None:
    assert not isinstance(object(), RateLimitStore)


def test_default_clock_works() -> None:
    # No fake clock: time.monotonic is used. 60 seconds can't pass during the test.
    store = MemoryRateLimitStore()
    assert _hit(store, "x").count == 1
    assert _hit(store, "x").count == 2


# --- counting inside one window ---------------------------------------------------


def test_first_hit_starts_a_window() -> None:
    store, _ = _make()
    assert _hit(store, "x") == Hit(count=1, reset_after=60.0)


def test_hits_at_the_same_time_count_up() -> None:
    store, _ = _make()
    counts = [_hit(store, "x").count for _ in range(5)]
    assert counts == [1, 2, 3, 4, 5]


def test_store_counts_past_any_limit() -> None:
    # The store knows no limit: blocked requests still count, as in cobalt
    # (express-rate-limit increments before it compares with the limit).
    store, _ = _make()
    for _ in range(24):
        _hit(store, "x")
    assert _hit(store, "x").count == 25


def test_reset_after_shrinks_as_time_passes() -> None:
    store, clock = _make()
    _hit(store, "x")
    clock.now = 10.0
    assert _hit(store, "x") == Hit(count=2, reset_after=50.0)


def test_later_hits_do_not_extend_the_window() -> None:
    # Fixed window: the end is set by the first hit only. A sliding or "reset on
    # every hit" window would answer 60.0 here.
    store, clock = _make()
    _hit(store, "x")
    clock.now = 30.0
    _hit(store, "x")
    clock.now = 59.0
    assert _hit(store, "x") == Hit(count=3, reset_after=1.0)


def test_window_starts_at_the_first_hit_not_at_zero() -> None:
    store, clock = _make()
    clock.now = 1000.0
    assert _hit(store, "x") == Hit(count=1, reset_after=60.0)
    clock.now = 1059.0
    assert _hit(store, "x").count == 2


def test_window_length_comes_from_the_call() -> None:
    store, _ = _make()
    assert _hit(store, "x", window_seconds=10).reset_after == 10.0
    assert _hit(store, "y", window_seconds=3600).reset_after == 3600.0


# --- the window boundary ----------------------------------------------------------
#
# A window started at t with window_seconds=n ends at exactly t + n (cobalt's memory
# store: `resetTime <= now`; Redis: the key expires). The next hit starts a new window.

# (seconds after the first hit, expected hit for the second request)
BOUNDARY_CASES = [
    pytest.param(0.0, Hit(count=2, reset_after=60.0), id="same moment"),
    pytest.param(59.999, Hit(count=2, reset_after=60.0 - 59.999), id="just before"),
    pytest.param(60.0, Hit(count=1, reset_after=60.0), id="exactly at the end"),
    pytest.param(61.0, Hit(count=1, reset_after=60.0), id="after the end"),
    pytest.param(10_000.0, Hit(count=1, reset_after=60.0), id="long after"),
]


@pytest.mark.parametrize(("elapsed", "expected"), BOUNDARY_CASES)
def test_window_boundary(elapsed: float, expected: Hit) -> None:
    store, clock = _make()
    _hit(store, "x")
    clock.now = elapsed
    assert _hit(store, "x") == expected


def test_new_window_ends_one_window_after_its_own_first_hit() -> None:
    store, clock = _make()
    _hit(store, "x")
    clock.now = 75.0
    assert _hit(store, "x") == Hit(count=1, reset_after=60.0)  # ends at 135
    clock.now = 134.0
    assert _hit(store, "x") == Hit(count=2, reset_after=1.0)
    clock.now = 135.0
    assert _hit(store, "x").count == 1


def test_a_client_blocked_in_one_window_is_fresh_in_the_next() -> None:
    store, clock = _make()
    for _ in range(30):
        _hit(store, "x")
    clock.now = 60.0
    assert _hit(store, "x").count == 1


# --- keys are independent -----------------------------------------------------------


def test_keys_count_separately() -> None:
    store, _ = _make()
    _hit(store, "a")
    _hit(store, "a")
    assert _hit(store, "b").count == 1
    assert _hit(store, "a").count == 3


def test_each_key_has_its_own_window() -> None:
    store, clock = _make()
    _hit(store, "a")  # ends at 60
    clock.now = 30.0
    _hit(store, "b")  # ends at 90
    clock.now = 60.0
    assert _hit(store, "a").count == 1
    assert _hit(store, "b") == Hit(count=2, reset_after=30.0)


# --- the sweep: clients who never come back must not stay in memory -----------------


def test_hit_sweeps_expired_windows_of_other_keys() -> None:
    store, clock = _make()
    _hit(store, "a")
    _hit(store, "b")
    clock.now = 60.0
    _hit(store, "c")
    # "a" and "b" never came back, but the hit of "c" removed them.
    assert len(store) == 1


def test_sweep_keeps_windows_that_are_still_open() -> None:
    store, clock = _make()
    _hit(store, "a")  # ends at 60
    clock.now = 30.0
    _hit(store, "b")  # ends at 90
    clock.now = 61.0
    _hit(store, "c")
    assert len(store) == 2  # "b" and "c"
    assert _hit(store, "b").count == 2


def test_many_clients_are_reclaimed() -> None:
    store, clock = _make()
    for i in range(1000):
        _hit(store, f"client-{i}")
    assert len(store) == 1000
    clock.now = 60.0
    _hit(store, "late")
    assert len(store) == 1


def test_sweep_with_mixed_window_lengths() -> None:
    store, clock = _make()
    _hit(store, "long", window_seconds=3600)
    _hit(store, "short", window_seconds=10)
    clock.now = 10.0
    _hit(store, "other")
    assert len(store) == 2  # "long" and "other"
    assert _hit(store, "long").count == 2


def test_len_counts_expired_windows_until_a_hit() -> None:
    # Only hit sweeps, so len alone does not drop expired windows.
    store, clock = _make()
    _hit(store, "a")
    clock.now = 100.0
    assert len(store) == 1


# --- invalid window -----------------------------------------------------------------


@pytest.mark.parametrize(
    "window_seconds",
    [pytest.param(0, id="zero"), pytest.param(-1, id="negative")],
)
def test_window_below_one_raises_and_stores_nothing(window_seconds: int) -> None:
    store, _ = _make()
    with pytest.raises(ValueError, match="window_seconds"):
        _hit(store, "x", window_seconds=window_seconds)
    assert len(store) == 0


# --- concurrency ----------------------------------------------------------------------


def test_concurrent_hits_never_lose_a_count() -> None:
    # 50 hits on one key run "at the same time" in one event loop. hit has no await
    # between reading and writing the window, so no two hits can see the same count.
    store, _ = _make()

    async def run() -> list[Hit]:
        return await asyncio.gather(*(store.hit("x", 60) for _ in range(50)))

    hits = asyncio.run(run())
    assert sorted(h.count for h in hits) == list(range(1, 51))
