import asyncio
import base64
from urllib.parse import parse_qsl, urlsplit

import pytest

from social_downloader.domain.action import AudioSettings, TunnelPlan
from social_downloader.domain.tunnel import TunnelRecord, TunnelRejected
from social_downloader.infra.crypto import encrypt, new_key, new_nonce, sign
from social_downloader.infra.memory_store import MemoryStore
from social_downloader.services.tunnel import (
    TUNNEL_ID_BYTES,
    TUNNEL_LIFESPAN_SECONDS,
    create_tunnel,
    has_valid_shape,
    verify_tunnel,
)

# --- helpers --------------------------------------------------------------------------
#
# Fixed values so failures are easy to read. The time is passed in as `now_ms`, so no
# test sleeps or depends on the real clock.

HMAC_KEY = b"k" * 32
OTHER_HMAC_KEY = b"o" * 32
NOW_MS = 1_700_000_000_000
BASE_URL = "https://dl.example"
COOKIE = "tt_chain_token=SECRET-COOKIE"

RECORD = TunnelRecord(
    plan=TunnelPlan(
        processing="merge",
        urls=("https://cdn.example/video.mp4", "https://cdn.example/audio.m4a"),
        filename="tiktok_123.mp4",
        audio=AudioSettings(format="mp3", bitrate="128", copy=False),
    ),
    service="tiktok",
    headers={"cookie": COOKIE},
)

PARAM_NAMES = ("id", "exp", "sig", "sec", "iv")


class SpyStore:
    """A dict-backed Store that records every call, to check what was stored and
    whether the store was read at all."""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}
        self.sets: list[tuple[str, bytes, int]] = []
        self.gets: list[str] = []

    async def get(self, key: str) -> bytes | None:
        self.gets.append(key)
        return self.data.get(key)

    async def set(self, key: str, value: bytes, ttl_seconds: int) -> None:
        self.sets.append((key, value, ttl_seconds))
        self.data[key] = value


def _create(
    store: MemoryStore | SpyStore,
    *,
    record: TunnelRecord = RECORD,
    base_url: str = BASE_URL,
    now_ms: int = NOW_MS,
    hmac_key: bytes = HMAC_KEY,
) -> str:
    return asyncio.run(
        create_tunnel(
            record, store=store, hmac_key=hmac_key, base_url=base_url, now_ms=now_ms
        )
    )


def _verify(
    store: MemoryStore | SpyStore,
    query: dict[str, str],
    *,
    now_ms: int = NOW_MS,
    hmac_key: bytes = HMAC_KEY,
) -> TunnelRecord | TunnelRejected:
    return asyncio.run(
        verify_tunnel(query, store=store, hmac_key=hmac_key, now_ms=now_ms)
    )


def _query(url: str) -> dict[str, str]:
    return dict(parse_qsl(urlsplit(url).query))


def _new_link(store: MemoryStore | SpyStore) -> dict[str, str]:
    return _query(_create(store))


def _b64(data: bytes) -> str:
    # Written here on purpose instead of importing the module's private helper, so
    # the tests check the link format from the spec, not the implementation.
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _hand_made_link(store: MemoryStore, plaintext: bytes) -> dict[str, str]:
    """Build a correctly signed link by hand and store `plaintext`, encrypted, under
    its id. This reaches the steps after the signature with any stored content."""
    tunnel_id = "A" * 22
    exp = str(NOW_MS + TUNNEL_LIFESPAN_SECONDS * 1000)
    key, nonce = new_key(), new_nonce()
    sec, iv = _b64(key), _b64(nonce)
    message = f"{tunnel_id},{exp},{iv},{sec}".encode()
    sig = _b64(sign(message, key=HMAC_KEY))
    ciphertext = encrypt(plaintext, key=key, nonce=nonce)
    asyncio.run(store.set(tunnel_id, ciphertext, TUNNEL_LIFESPAN_SECONDS))
    return {"id": tunnel_id, "exp": exp, "sig": sig, "sec": sec, "iv": iv}


def _change_first_char(value: str) -> str:
    # The first character, not the last: in a 43-character base64url value the last
    # character also carries 2 padding bits, so some changes to it decode to the
    # same bytes and would not be a real change.
    return ("B" if value[0] == "A" else "A") + value[1:]


# --- constants ------------------------------------------------------------------------


def test_constants() -> None:
    assert TUNNEL_LIFESPAN_SECONDS == 90
    assert TUNNEL_ID_BYTES == 16


# --- round trip -----------------------------------------------------------------------


def test_create_then_verify_returns_an_equal_record() -> None:
    store = MemoryStore()
    assert _verify(store, _new_link(store)) == RECORD


def test_round_trip_keeps_the_field_types() -> None:
    store = MemoryStore()
    result = _verify(store, _new_link(store))
    assert isinstance(result, TunnelRecord)
    # JSON has no tuples; the record must come back with a tuple, not a list.
    assert isinstance(result.plan.urls, tuple)
    assert isinstance(result.plan.audio, AudioSettings)
    assert dict(result.headers) == {"cookie": COOKIE}


def test_round_trip_with_default_fields() -> None:
    store = MemoryStore()
    record = TunnelRecord(
        plan=TunnelPlan(
            processing="proxy", urls=("https://cdn.example/a.mp4",), filename="a.mp4"
        ),
        service="streamable",
    )
    assert _verify(store, _query(_create(store, record=record))) == record


def test_verify_works_until_just_before_exp() -> None:
    store = MemoryStore()
    query = _new_link(store)
    assert _verify(store, query, now_ms=int(query["exp"]) - 1) == RECORD


# --- the link -------------------------------------------------------------------------


def test_link_points_to_tunnel_on_the_base_url() -> None:
    url = _create(MemoryStore())
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}" == BASE_URL
    assert parts.path == "/tunnel"


def test_trailing_slash_in_base_url_does_not_double_the_slash() -> None:
    url = _create(MemoryStore(), base_url=BASE_URL + "/")
    assert url.startswith(BASE_URL + "/tunnel?")


def test_link_has_exactly_the_five_params_in_order() -> None:
    url = _create(MemoryStore())
    names = [name for name, _ in parse_qsl(urlsplit(url).query)]
    assert names == list(PARAM_NAMES)


@pytest.mark.parametrize(
    ("name", "length"),
    [("id", 22), ("exp", 13), ("sig", 43), ("sec", 43), ("iv", 16)],
)
def test_param_lengths(name: str, length: int) -> None:
    assert len(_new_link(MemoryStore())[name]) == length


def test_exp_is_now_plus_the_lifespan_in_milliseconds() -> None:
    assert _new_link(MemoryStore())["exp"] == str(NOW_MS + 90_000)


def test_every_link_is_different() -> None:
    store = MemoryStore()
    first, second = _new_link(store), _new_link(store)
    for name in ("id", "sig", "sec", "iv"):
        assert first[name] != second[name], name


# --- what is stored -------------------------------------------------------------------


def test_record_is_stored_once_under_the_id_with_the_lifespan_ttl() -> None:
    store = SpyStore()
    query = _new_link(store)
    assert len(store.sets) == 1
    key, _, ttl_seconds = store.sets[0]
    assert key == query["id"]
    assert ttl_seconds == TUNNEL_LIFESPAN_SECONDS


def test_stored_bytes_are_encrypted() -> None:
    store = SpyStore()
    _new_link(store)
    _, value, _ = store.sets[0]
    assert COOKIE.encode() not in value
    assert b"tiktok" not in value
    assert b"cdn.example" not in value


def test_create_does_not_read_the_store() -> None:
    store = SpyStore()
    _new_link(store)
    assert store.gets == []


# --- 400: the shape of the link -------------------------------------------------------


def _with(query: dict[str, str], name: str, value: str) -> dict[str, str]:
    return {**query, name: value}


def _without(query: dict[str, str], name: str) -> dict[str, str]:
    return {key: value for key, value in query.items() if key != name}


@pytest.mark.parametrize("name", PARAM_NAMES)
def test_missing_param_gives_400(name: str) -> None:
    store = MemoryStore()
    query = _new_link(store)
    assert _verify(store, _without(query, name)) == TunnelRejected(400)


@pytest.mark.parametrize("name", PARAM_NAMES)
def test_empty_param_gives_400(name: str) -> None:
    store = MemoryStore()
    query = _new_link(store)
    assert _verify(store, _with(query, name, "")) == TunnelRejected(400)


@pytest.mark.parametrize("name", PARAM_NAMES)
def test_one_char_too_short_gives_400(name: str) -> None:
    store = MemoryStore()
    query = _new_link(store)
    assert _verify(store, _with(query, name, query[name][:-1])) == TunnelRejected(400)


@pytest.mark.parametrize("name", PARAM_NAMES)
def test_one_char_too_long_gives_400(name: str) -> None:
    store = MemoryStore()
    query = _new_link(store)
    # "0" fits every pattern's alphabet, so only the length is wrong.
    assert _verify(store, _with(query, name, query[name] + "0")) == TunnelRejected(400)


@pytest.mark.parametrize(
    ("name", "bad_char"),
    [
        pytest.param("sig", "+", id="sig-plus"),
        pytest.param("sig", "/", id="sig-slash"),
        pytest.param("sig", "=", id="sig-padding"),
        pytest.param("sec", "+", id="sec-plus"),
        pytest.param("iv", "=", id="iv-padding"),
        pytest.param("id", ".", id="id-dot"),
        pytest.param("exp", "a", id="exp-letter"),
        pytest.param("exp", "-", id="exp-minus"),
        pytest.param("exp", "١", id="exp-arabic-indic-digit"),
    ],
)
def test_char_outside_the_alphabet_gives_400(name: str, bad_char: str) -> None:
    store = MemoryStore()
    query = _new_link(store)
    # Same length, one character replaced, so only the alphabet is wrong.
    value = bad_char + query[name][1:]
    assert _verify(store, _with(query, name, value)) == TunnelRejected(400)


def test_400_does_not_read_the_store() -> None:
    store = SpyStore()
    query = _new_link(store)
    _verify(store, _without(query, "sig"))
    assert store.gets == []


# --- 401: the signature ---------------------------------------------------------------


@pytest.mark.parametrize("name", ["id", "sig", "sec", "iv"])
def test_changed_base64_param_gives_401(name: str) -> None:
    store = MemoryStore()
    query = _new_link(store)
    changed = _with(query, name, _change_first_char(query[name]))
    assert _verify(store, changed) == TunnelRejected(401)


def test_later_exp_gives_401() -> None:
    # The attack the signature exists for: a client extends its own link.
    store = MemoryStore()
    query = _new_link(store)
    later = str(int(query["exp"]) + 60_000)
    assert _verify(store, _with(query, "exp", later)) == TunnelRejected(401)


def test_different_hmac_key_gives_401() -> None:
    store = MemoryStore()
    query = _new_link(store)
    assert _verify(store, query, hmac_key=OTHER_HMAC_KEY) == TunnelRejected(401)


def test_signature_is_checked_before_expiry() -> None:
    store = MemoryStore()
    query = _new_link(store)
    forged = _with(query, "sig", _change_first_char(query["sig"]))
    expired_now = int(query["exp"]) + 1
    assert _verify(store, forged, now_ms=expired_now) == TunnelRejected(401)


def test_401_does_not_read_the_store() -> None:
    store = SpyStore()
    query = _new_link(store)
    _verify(store, _with(query, "sig", _change_first_char(query["sig"])))
    assert store.gets == []


# --- 404: expired or unknown ----------------------------------------------------------


def test_now_equal_to_exp_gives_404() -> None:
    store = MemoryStore()
    query = _new_link(store)
    assert _verify(store, query, now_ms=int(query["exp"])) == TunnelRejected(404)


def test_now_after_exp_gives_404() -> None:
    store = MemoryStore()
    query = _new_link(store)
    later = int(query["exp"]) + 1_000
    assert _verify(store, query, now_ms=later) == TunnelRejected(404)


def test_expired_link_does_not_read_the_store() -> None:
    store = SpyStore()
    query = _new_link(store)
    _verify(store, query, now_ms=int(query["exp"]))
    assert store.gets == []


def test_valid_link_with_an_empty_store_gives_404() -> None:
    # A real link whose entry is gone: the store's TTL ran out, or another instance
    # created it and the store isn't shared.
    query = _new_link(MemoryStore())
    assert _verify(MemoryStore(), query) == TunnelRejected(404)


def test_store_is_read_with_the_id() -> None:
    store = SpyStore()
    query = _new_link(store)
    _verify(store, query)
    assert store.gets == [query["id"]]


# --- 500: the stored entry is broken --------------------------------------------------


def test_garbage_in_the_store_gives_500() -> None:
    store = MemoryStore()
    query = _new_link(store)
    asyncio.run(store.set(query["id"], b"garbage", TUNNEL_LIFESPAN_SECONDS))
    assert _verify(store, query) == TunnelRejected(500)


def test_entry_from_another_tunnel_gives_500() -> None:
    # Two real tunnels; the first id now holds the second tunnel's ciphertext, which
    # was encrypted with a different key.
    store = SpyStore()
    first, _ = _new_link(store), _new_link(store)
    store.data[first["id"]] = store.sets[1][1]
    assert _verify(store, first) == TunnelRejected(500)


@pytest.mark.parametrize(
    "plaintext",
    [
        pytest.param(b"not json", id="not-json"),
        pytest.param(b"[]", id="json-list"),
        pytest.param(b'{"service": "tiktok"}', id="missing-plan"),
        pytest.param(
            b'{"plan": {"processing": "upload", "urls": [], "filename": "a"},'
            b' "service": "tiktok"}',
            id="unknown-processing",
        ),
    ],
)
def test_decrypted_bytes_that_are_not_a_record_give_500(plaintext: bytes) -> None:
    store = MemoryStore()
    query = _hand_made_link(store, plaintext)
    assert _verify(store, query) == TunnelRejected(500)


def test_hand_made_link_reaches_the_record() -> None:
    # Proves `_hand_made_link` builds the link exactly like the spec, so the 500 rows
    # above fail for their content and not for a wrong signature.
    store = MemoryStore()
    plaintext = (
        b'{"plan": {"processing": "proxy", "urls": ["https://cdn.example/a.mp4"],'
        b' "filename": "a.mp4"}, "service": "streamable"}'
    )
    query = _hand_made_link(store, plaintext)
    assert _verify(store, query) == TunnelRecord(
        plan=TunnelPlan(
            processing="proxy", urls=("https://cdn.example/a.mp4",), filename="a.mp4"
        ),
        service="streamable",
    )


# --- has_valid_shape --------------------------------------------------------------
#
# Step 2 of verify_tunnel, on its own: GET /tunnel needs it for the probe (?p=),
# which cobalt answers after the shape check and before the signature.


def test_a_fresh_link_has_a_valid_shape() -> None:
    assert has_valid_shape(_new_link(MemoryStore())) is True


def test_extra_params_do_not_matter() -> None:
    query = {**_new_link(MemoryStore()), "p": "1", "other": "x"}
    assert has_valid_shape(query) is True


def test_shape_ignores_the_signature() -> None:
    query = _new_link(MemoryStore())
    forged = _with(query, "sig", _change_first_char(query["sig"]))
    assert has_valid_shape(forged) is True


@pytest.mark.parametrize("name", PARAM_NAMES)
def test_missing_param_is_a_bad_shape(name: str) -> None:
    assert has_valid_shape(_without(_new_link(MemoryStore()), name)) is False


@pytest.mark.parametrize("name", PARAM_NAMES)
def test_trailing_newline_is_a_bad_shape(name: str) -> None:
    # `$` in a regex also matches just before a final "\n"; fullmatch doesn't.
    # This is bug 6 from the first review, which no test covered then.
    query = _new_link(MemoryStore())
    assert has_valid_shape(_with(query, name, query[name] + "\n")) is False


@pytest.mark.parametrize("name", PARAM_NAMES)
def test_trailing_newline_gives_400(name: str) -> None:
    store = MemoryStore()
    query = _new_link(store)
    assert _verify(store, _with(query, name, query[name] + "\n")) == TunnelRejected(400)
