import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from social_downloader.infra.crypto import (
    HMAC_KEY_MIN_BYTES,
    KEY_BYTES,
    NONCE_BYTES,
    decrypt,
    encrypt,
    new_key,
    new_nonce,
    sign,
    verify,
)

# Fixed values so failures are easy to read. Real code uses new_key() / new_nonce().
KEY = bytes(range(32))
NONCE = bytes(range(12))
HMAC_KEY = b"k" * 32


def _flip(data: bytes, index: int) -> bytes:
    """Return a copy of data with one bit changed at index."""
    changed = bytearray(data)
    changed[index] ^= 0x01
    return bytes(changed)


# --- constants and random values ------------------------------------------------------


def test_constants() -> None:
    assert KEY_BYTES == 32
    assert NONCE_BYTES == 12
    assert HMAC_KEY_MIN_BYTES == 32


def test_new_key_is_32_random_bytes() -> None:
    first, second = new_key(), new_key()
    assert len(first) == 32
    assert first != second


def test_new_nonce_is_12_random_bytes() -> None:
    first, second = new_nonce(), new_nonce()
    assert len(first) == 12
    assert first != second


# --- known answers --------------------------------------------------------------------
#
# Published test vectors prove we call real AES-256-GCM and HMAC-SHA256 correctly,
# not just that encrypt and decrypt agree with each other.
# AES-GCM: test cases 13 and 14 of McGrew & Viega, "The Galois/Counter Mode of
# Operation (GCM)". HMAC: RFC 4231, test case 6.


def test_aes_gcm_known_answer_empty_plaintext() -> None:
    # Empty plaintext: the output is only the 16-byte tag.
    result = encrypt(b"", key=bytes(32), nonce=bytes(12))
    assert result.hex() == "530f8afbc74536b9a963b4f1c4cb738b"


def test_aes_gcm_known_answer_one_block() -> None:
    result = encrypt(bytes(16), key=bytes(32), nonce=bytes(12))
    ciphertext, tag = result[:16], result[16:]
    assert ciphertext.hex() == "cea7403d4d606b6e074ec5d3baf39d18"
    assert tag.hex() == "d0d1c8a799996bf0265b98b5d48ab919"


def test_hmac_sha256_known_answer() -> None:
    key = b"\xaa" * 131
    message = b"Test Using Larger Than Block-Size Key - Hash Key First"
    expected = "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54"
    assert sign(message, key=key).hex() == expected


# --- encrypt / decrypt round trip -----------------------------------------------------

PLAINTEXTS = [
    pytest.param(b"", id="empty"),
    pytest.param(b"hello", id="short"),
    pytest.param(bytes(range(256)), id="every byte value"),
    pytest.param(b'{"urls": ["https://cdn.example/v"]}' * 50, id="long json"),
]


@pytest.mark.parametrize("plaintext", PLAINTEXTS)
def test_round_trip(plaintext: bytes) -> None:
    ciphertext = encrypt(plaintext, key=KEY, nonce=NONCE)
    assert decrypt(ciphertext, key=KEY, nonce=NONCE) == plaintext


@pytest.mark.parametrize("plaintext", PLAINTEXTS)
def test_ciphertext_is_plaintext_plus_16_byte_tag(plaintext: bytes) -> None:
    assert len(encrypt(plaintext, key=KEY, nonce=NONCE)) == len(plaintext) + 16


def test_ciphertext_hides_the_plaintext() -> None:
    plaintext = b"tt_chain_token=secret-cookie-value"
    assert plaintext not in encrypt(plaintext, key=KEY, nonce=NONCE)


def test_different_nonce_gives_different_ciphertext() -> None:
    first = encrypt(b"same plaintext", key=KEY, nonce=NONCE)
    second = encrypt(b"same plaintext", key=KEY, nonce=bytes(12))
    assert first != second


# --- tampering: decrypt refuses instead of returning garbage --------------------------

CIPHERTEXT = encrypt(b"the tunnel plan", key=KEY, nonce=NONCE)

# (ciphertext, key, nonce) given to decrypt
TAMPER_CASES = [
    pytest.param(CIPHERTEXT, new_key(), NONCE, id="wrong key"),
    pytest.param(CIPHERTEXT, KEY, bytes(12), id="wrong nonce"),
    pytest.param(_flip(CIPHERTEXT, 0), KEY, NONCE, id="flipped ciphertext byte"),
    pytest.param(_flip(CIPHERTEXT, -1), KEY, NONCE, id="flipped tag byte"),
    pytest.param(CIPHERTEXT[:-1], KEY, NONCE, id="last byte cut off"),
    pytest.param(CIPHERTEXT[:10], KEY, NONCE, id="shorter than the tag"),
    pytest.param(b"", KEY, NONCE, id="empty ciphertext"),
    pytest.param(CIPHERTEXT + b"\x00", KEY, NONCE, id="extra byte appended"),
]


@pytest.mark.parametrize(("ciphertext", "key", "nonce"), TAMPER_CASES)
def test_tampered_input_decrypts_to_none(
    ciphertext: bytes, key: bytes, nonce: bytes
) -> None:
    assert decrypt(ciphertext, key=key, nonce=nonce) is None


# --- bad lengths in decrypt: they come from the URL, so None, never an exception ------
#
# A 7-byte nonce makes the library raise ValueError (not InvalidTag), and a 16-byte
# key is valid AES-128 to the library. The length check must catch both first.

# (key, nonce)
DECRYPT_BAD_LENGTH_CASES = [
    pytest.param(KEY[:16], NONCE, id="16-byte key (AES-128)"),
    pytest.param(KEY[:31], NONCE, id="31-byte key"),
    pytest.param(KEY + b"\x00", NONCE, id="33-byte key"),
    pytest.param(b"", NONCE, id="empty key"),
    pytest.param(KEY, NONCE[:7], id="7-byte nonce (library raises ValueError)"),
    pytest.param(KEY, NONCE[:11], id="11-byte nonce"),
    pytest.param(KEY, NONCE + b"\x00", id="13-byte nonce"),
    pytest.param(KEY, b"", id="empty nonce"),
]


@pytest.mark.parametrize(("key", "nonce"), DECRYPT_BAD_LENGTH_CASES)
def test_decrypt_with_bad_lengths_returns_none(key: bytes, nonce: bytes) -> None:
    assert decrypt(CIPHERTEXT, key=key, nonce=nonce) is None


def test_decrypt_with_a_16_byte_key_is_none_even_for_aes_128_ciphertext() -> None:
    # Real AES-128-GCM output for this key must still be refused: we only do AES-256.
    short_key = KEY[:16]
    aes_128_ciphertext = AESGCM(short_key).encrypt(NONCE, b"plan", None)
    assert decrypt(aes_128_ciphertext, key=short_key, nonce=NONCE) is None


# --- bad lengths in encrypt: our own values, so a wrong length is a bug --------------

# (key, nonce, expected message)
ENCRYPT_BAD_LENGTH_CASES = [
    pytest.param(KEY[:16], NONCE, "key must be 32 bytes", id="16-byte key"),
    pytest.param(KEY[:31], NONCE, "key must be 32 bytes", id="31-byte key"),
    pytest.param(KEY, NONCE[:11], "nonce must be 12 bytes", id="11-byte nonce"),
    pytest.param(KEY, NONCE + b"\x00", "nonce must be 12 bytes", id="13-byte nonce"),
]


@pytest.mark.parametrize(("key", "nonce", "message"), ENCRYPT_BAD_LENGTH_CASES)
def test_encrypt_with_bad_lengths_raises(
    key: bytes, nonce: bytes, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        encrypt(b"plan", key=key, nonce=nonce)


# --- sign -----------------------------------------------------------------------------


def test_sign_returns_32_bytes() -> None:
    assert len(sign(b"id,exp,iv,sec", key=HMAC_KEY)) == 32


def test_sign_is_deterministic() -> None:
    assert sign(b"id,exp,iv,sec", key=HMAC_KEY) == sign(b"id,exp,iv,sec", key=HMAC_KEY)


def test_sign_depends_on_the_message() -> None:
    assert sign(b"id,exp,iv,sec", key=HMAC_KEY) != sign(b"id,exp,iv,seC", key=HMAC_KEY)


def test_sign_depends_on_the_key() -> None:
    other_key = b"K" * 32
    assert sign(b"id,exp,iv,sec", key=HMAC_KEY) != sign(b"id,exp,iv,sec", key=other_key)


def test_sign_accepts_a_key_longer_than_the_minimum() -> None:
    # cobalt's key is 64 bytes.
    assert len(sign(b"m", key=b"k" * 64)) == 32


@pytest.mark.parametrize(
    "key",
    [
        pytest.param(b"k" * 31, id="31 bytes"),
        pytest.param(b"", id="empty"),
    ],
)
def test_sign_with_a_short_key_raises(key: bytes) -> None:
    with pytest.raises(ValueError, match="hmac key must be at least 32 bytes"):
        sign(b"m", key=key)


# --- verify ---------------------------------------------------------------------------

MESSAGE = b"V1StGXR8_Z5jdHi6B-myT,1733330490000,iv,sec"
SIGNATURE = sign(MESSAGE, key=HMAC_KEY)


def test_verify_accepts_the_right_signature() -> None:
    assert verify(MESSAGE, signature=SIGNATURE, key=HMAC_KEY) is True


# (message, signature, key)
VERIFY_REJECT_CASES = [
    pytest.param(
        MESSAGE.replace(b"1733330490000", b"9999999999999"),
        SIGNATURE,
        HMAC_KEY,
        id="exp changed in the message",
    ),
    pytest.param(MESSAGE, _flip(SIGNATURE, 0), HMAC_KEY, id="first signature byte"),
    pytest.param(MESSAGE, _flip(SIGNATURE, -1), HMAC_KEY, id="last signature byte"),
    pytest.param(MESSAGE, SIGNATURE[:-1], HMAC_KEY, id="truncated signature"),
    pytest.param(MESSAGE, SIGNATURE + b"\x00", HMAC_KEY, id="signature too long"),
    pytest.param(MESSAGE, b"", HMAC_KEY, id="empty signature"),
    pytest.param(MESSAGE, SIGNATURE, b"K" * 32, id="different key"),
]


@pytest.mark.parametrize(("message", "signature", "key"), VERIFY_REJECT_CASES)
def test_verify_rejects(message: bytes, signature: bytes, key: bytes) -> None:
    assert verify(message, signature=signature, key=key) is False


def test_verify_with_a_short_key_raises() -> None:
    # The key is our own setup, so a short one is a bug, not a failed check.
    with pytest.raises(ValueError, match="hmac key must be at least 32 bytes"):
        verify(MESSAGE, signature=SIGNATURE, key=b"k" * 31)


# --- keyword-only keys ----------------------------------------------------------------
#
# Every key and nonce is bytes, so a swapped positional call would type-check and
# silently do the wrong thing. Each call below must fail at runtime (TypeError) AND be
# rejected by mypy: if mypy stopped rejecting it, strict mode would report the
# "type: ignore" comment as unused.


def test_encrypt_keys_are_keyword_only() -> None:
    with pytest.raises(TypeError):
        encrypt(b"x", KEY, NONCE)  # type: ignore[call-arg]


def test_decrypt_keys_are_keyword_only() -> None:
    with pytest.raises(TypeError):
        decrypt(CIPHERTEXT, KEY, NONCE)  # type: ignore[call-arg]


def test_sign_key_is_keyword_only() -> None:
    with pytest.raises(TypeError):
        sign(b"m", HMAC_KEY)  # type: ignore[call-arg]


def test_verify_signature_and_key_are_keyword_only() -> None:
    with pytest.raises(TypeError):
        verify(MESSAGE, SIGNATURE, HMAC_KEY)  # type: ignore[call-arg]
