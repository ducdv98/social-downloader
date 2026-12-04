import asyncio

import pytest

from social_downloader.domain.store import Store
from social_downloader.infra.memory_store import MemoryStore

# --- helpers --------------------------------------------------------------------------
#
# The store reads the time through the clock it is given, so a test can move time
# forward by changing `clock.now` instead of sleeping.


class FakeClock:
    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _make() -> tuple[MemoryStore, FakeClock]:
    clock = FakeClock()
    return MemoryStore(clock=clock), clock


def _get(store: MemoryStore, key: str) -> bytes | None:
    return asyncio.run(store.get(key))


def _set(store: MemoryStore, key: str, value: bytes, ttl_seconds: int) -> None:
    asyncio.run(store.set(key, value, ttl_seconds))


# --- the Protocol ---------------------------------------------------------------------


def test_memory_store_fits_the_store_protocol() -> None:
    # mypy checks this line: MemoryStore must have Store's get and set shapes.
    store: Store = MemoryStore()
    assert store is not None


# --- basic get and set ----------------------------------------------------------------


def test_get_on_an_empty_store_returns_none() -> None:
    store, _ = _make()
    assert _get(store, "x") is None


def test_set_then_get_returns_the_same_bytes() -> None:
    store, _ = _make()
    _set(store, "x", b"\x00ciphertext\xff", 90)
    assert _get(store, "x") == b"\x00ciphertext\xff"


def test_second_set_on_the_same_key_wins() -> None:
    store, _ = _make()
    _set(store, "x", b"first", 90)
    _set(store, "x", b"second", 90)
    assert _get(store, "x") == b"second"
    assert len(store) == 1


def test_keys_are_independent() -> None:
    store, _ = _make()
    _set(store, "a", b"A", 90)
    assert _get(store, "b") is None
    assert _get(store, "a") == b"A"


def test_default_clock_works() -> None:
    # No fake clock: time.monotonic is used. 90 seconds can't pass during the test.
    store = MemoryStore()
    _set(store, "x", b"v", 90)
    assert _get(store, "x") == b"v"


# --- expiry ---------------------------------------------------------------------------
#
# An entry set at time t with ttl_seconds=n is present before t + n and gone at
# exactly t + n (the `<=` in the sweep, same as cobalt's verifyStream `exp <= now`).


# (seconds after the set, expected value)
BOUNDARY_CASES = [
    pytest.param(0.0, b"v", id="right after the set"),
    pytest.param(89.999, b"v", id="just before the ttl"),
    pytest.param(90.0, None, id="exactly at the ttl -> gone"),
    pytest.param(1000.0, None, id="long after the ttl"),
]


@pytest.mark.parametrize(("elapsed", "expected"), BOUNDARY_CASES)
def test_expiry_boundary(elapsed: float, expected: bytes | None) -> None:
    store, clock = _make()
    _set(store, "x", b"v", 90)
    clock.now = elapsed
    assert _get(store, "x") == expected


def test_expired_entry_is_removed_on_get() -> None:
    store, clock = _make()
    _set(store, "x", b"v", 90)
    clock.now = 90.0
    assert _get(store, "x") is None
    assert len(store) == 0


def test_overwrite_extends_the_expiry() -> None:
    # The first set leaves the pair (10.0, "x") in the heap. At 12 the sweep pops it,
    # but the entry now expires at 15, so the stale pair must not delete it.
    store, clock = _make()
    _set(store, "x", b"old", 10)
    clock.now = 5.0
    _set(store, "x", b"new", 10)

    clock.now = 12.0
    assert _get(store, "x") == b"new"

    clock.now = 15.0
    assert _get(store, "x") is None


def test_overwrite_shortens_the_expiry() -> None:
    store, clock = _make()
    _set(store, "x", b"old", 90)
    _set(store, "x", b"new", 10)

    clock.now = 10.0
    assert _get(store, "x") is None

    # The stale (90.0, "x") pair is popped later and must not break anything.
    clock.now = 90.0
    assert _get(store, "x") is None
    assert len(store) == 0


def test_expiry_of_one_key_leaves_others_alone() -> None:
    store, clock = _make()
    _set(store, "short", b"s", 10)
    _set(store, "long", b"l", 90)

    clock.now = 10.0
    assert _get(store, "short") is None
    assert _get(store, "long") == b"l"


def test_a_key_set_again_after_expiry_is_fresh() -> None:
    store, clock = _make()
    _set(store, "x", b"old", 10)
    clock.now = 20.0
    _set(store, "x", b"new", 10)

    clock.now = 29.0
    assert _get(store, "x") == b"new"


# --- the sweep: entries nobody reads must not stay in memory forever ---------------


def test_set_sweeps_unread_expired_entries() -> None:
    store, clock = _make()
    _set(store, "a", b"A", 1)
    clock.now = 2.0
    _set(store, "b", b"B", 90)
    # "a" was never read, but the set of "b" swept it.
    assert len(store) == 1
    assert _get(store, "b") == b"B"


def test_get_sweeps_unread_expired_entries() -> None:
    store, clock = _make()
    _set(store, "a", b"A", 1)
    _set(store, "b", b"B", 1)
    clock.now = 2.0
    assert _get(store, "other") is None
    assert len(store) == 0


def test_len_counts_expired_entries_until_a_sweep() -> None:
    # Only get and set sweep, so len alone does not drop expired entries.
    store, clock = _make()
    _set(store, "a", b"A", 1)
    clock.now = 2.0
    assert len(store) == 1


# --- invalid ttl -------------------------------------------------------------------


@pytest.mark.parametrize(
    "ttl_seconds",
    [
        pytest.param(0, id="zero"),
        pytest.param(-1, id="cobalt's 'never expires' value"),
    ],
)
def test_ttl_below_one_raises_and_stores_nothing(ttl_seconds: int) -> None:
    store, _ = _make()
    with pytest.raises(ValueError, match="ttl_seconds must be at least 1"):
        _set(store, "x", b"v", ttl_seconds)
    assert len(store) == 0
    assert _get(store, "x") is None
