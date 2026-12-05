import base64
import re
import secrets
from collections.abc import Mapping
from typing import Final
from urllib.parse import urlencode

from pydantic import TypeAdapter, ValidationError

from social_downloader.domain.store import Store
from social_downloader.domain.tunnel import TunnelRecord, TunnelRejected
from social_downloader.infra.crypto import (
    decrypt,
    encrypt,
    new_key,
    new_nonce,
    sign,
    verify,
)

TUNNEL_LIFESPAN_SECONDS: Final[int] = 90
TUNNEL_ID_BYTES: Final[int] = 16

_RECORD_ADAPTER: Final = TypeAdapter(TunnelRecord)

_TUNNEL_ID_RE: Final = re.compile(r"^[A-Za-z0-9_-]{22}$")
_EXP_RE: Final = re.compile(r"^[0-9]{13}$")
_SIG_RE: Final = re.compile(r"^[A-Za-z0-9_-]{43}$")
_SEC_RE: Final = re.compile(r"^[A-Za-z0-9_-]{43}$")
_IV_RE: Final = re.compile(r"^[A-Za-z0-9_-]{16}$")


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _signed_message(tunnel_id: str, exp: str, iv: str, sec: str) -> bytes:
    return f"{tunnel_id},{exp},{iv},{sec}".encode()


def has_valid_shape(query: Mapping[str, str]) -> bool:
    tunnel_id = query.get("id", "")
    exp = query.get("exp", "")
    iv = query.get("iv", "")
    sec = query.get("sec", "")
    sig = query.get("sig", "")

    if not _TUNNEL_ID_RE.fullmatch(tunnel_id):
        return False
    if not _EXP_RE.fullmatch(exp):
        return False
    if not _SIG_RE.fullmatch(sig):
        return False
    if not _SEC_RE.fullmatch(sec):
        return False
    if not _IV_RE.fullmatch(iv):
        return False
    return True


async def create_tunnel(
    record: TunnelRecord,
    *,
    store: Store,
    hmac_key: bytes,
    base_url: str,
    now_ms: int,
    lifespan_seconds: int = TUNNEL_LIFESPAN_SECONDS,
) -> str:
    tunnel_id = secrets.token_urlsafe(TUNNEL_ID_BYTES)
    key = new_key()
    nonce = new_nonce()
    exp = str(now_ms + lifespan_seconds * 1000)
    sec = _b64encode(key)
    iv = _b64encode(nonce)
    sig = _b64encode(sign(_signed_message(tunnel_id, exp, iv, sec), key=hmac_key))
    ciphertext = encrypt(_RECORD_ADAPTER.dump_json(record), key=key, nonce=nonce)
    await store.set(tunnel_id, ciphertext, lifespan_seconds)
    params: dict[str, str] = {
        "id": tunnel_id,
        "exp": exp,
        "sig": sig,
        "sec": sec,
        "iv": iv,
    }
    return f"{base_url.rstrip('/')}/tunnel?{urlencode(query=params)}"


async def verify_tunnel(
    query: Mapping[str, str],
    *,
    store: Store,
    hmac_key: bytes,
    now_ms: int,
) -> TunnelRecord | TunnelRejected:
    if not has_valid_shape(query):
        return TunnelRejected(status=400)

    tunnel_id = query.get("id", "")
    exp = query.get("exp", "")
    iv = query.get("iv", "")
    sec = query.get("sec", "")
    sig = query.get("sig", "")

    if (
        verify(
            _signed_message(tunnel_id, exp, iv, sec),
            signature=_b64decode(sig),
            key=hmac_key,
        )
        is False
    ):
        return TunnelRejected(status=401)

    if int(exp) <= now_ms:
        return TunnelRejected(status=404)

    data = await store.get(tunnel_id)
    if data is None:
        return TunnelRejected(status=404)

    decrypted = decrypt(data, key=_b64decode(sec), nonce=_b64decode(iv))
    if decrypted is None:
        return TunnelRejected(status=500)

    try:
        parsed = _RECORD_ADAPTER.validate_json(decrypted)
    except ValidationError:
        return TunnelRejected(status=500)
    return parsed
