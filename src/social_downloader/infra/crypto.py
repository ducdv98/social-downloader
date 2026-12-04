import hmac
import secrets
from typing import Final

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_BYTES: Final[int] = 32
NONCE_BYTES: Final[int] = 12
HMAC_KEY_MIN_BYTES: Final[int] = 32


def new_key() -> bytes:
    return secrets.token_bytes(KEY_BYTES)


def new_nonce() -> bytes:
    return secrets.token_bytes(NONCE_BYTES)


def encrypt(plaintext: bytes, *, key: bytes, nonce: bytes) -> bytes:
    if len(key) != KEY_BYTES:
        raise ValueError(f"key must be {KEY_BYTES} bytes")
    if len(nonce) != NONCE_BYTES:
        raise ValueError(f"nonce must be {NONCE_BYTES} bytes")
    return AESGCM(key).encrypt(nonce, plaintext, associated_data=None)


def decrypt(ciphertext: bytes, *, key: bytes, nonce: bytes) -> bytes | None:
    if len(key) != KEY_BYTES or len(nonce) != NONCE_BYTES:
        return None
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, associated_data=None)
    except InvalidTag:
        return None


def sign(message: bytes, *, key: bytes) -> bytes:
    if len(key) < HMAC_KEY_MIN_BYTES:
        raise ValueError(f"hmac key must be at least {HMAC_KEY_MIN_BYTES} bytes")
    return hmac.digest(key, message, "sha256")


def verify(message: bytes, *, signature: bytes, key: bytes) -> bool:
    expected_signature = sign(message, key=key)
    return hmac.compare_digest(expected_signature, signature)
