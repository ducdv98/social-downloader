import base64
import hmac
import json
import secrets
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

JWT_LIFETIME_SECONDS: Final[int] = 120
_HEADER: Final[str] = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"

JWT_SECRET_MIN_LENGTH: Final[int] = 16
SESSION_IPV6_PREFIX: Final[int] = 32
MAX_AUTHORIZATION_LENGTH: Final[int] = 256  # cobalt: authorization.length >= 256
BEARER_SCHEME: Final[str] = "bearer"


class SessionErrorCode(StrEnum):
    MISSING = "auth.jwt.missing"
    INVALID = "auth.jwt.invalid"


@dataclass(frozen=True)
class SessionToken:
    token: str
    exp: int  # what the client is told: lifetime - 2


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(signing_input: str, *, secret: bytes) -> str:
    if not secret:
        raise ValueError("secret must not be empty")
    return _b64url_encode(hmac.digest(secret, signing_input.encode(), "sha256"))


def ip_hash(ip: str, *, secret: bytes) -> str:
    return _sign(ip, secret=secret)[:8]


def new_jti() -> str:
    return secrets.token_urlsafe(6)


def generate_token(
    ip: str, *, secret: bytes, now: int, lifetime: int, jti: str
) -> SessionToken:
    exp = now + lifetime
    payload = _b64url_encode(
        json.dumps(
            {"jti": jti, "sub": ip_hash(ip, secret=secret), "exp": exp},
            separators=(",", ":"),
        ).encode()
    )
    signature = _sign(f"{_HEADER}.{payload}", secret=secret)
    return SessionToken(token=f"{_HEADER}.{payload}.{signature}", exp=lifetime - 2)


def verify_token(token: str, ip: str, *, secret: bytes, now: int) -> bool:
    parts = token.split(".")
    if len(parts) != 3:
        return False
    header, payload, signature = parts
    expected = _sign(f"{header}.{payload}", secret=secret)
    if not hmac.compare_digest(signature.encode(), expected.encode()):
        return False
    try:
        data = json.loads(_b64url_decode(payload))
    except ValueError:
        return False

    if not isinstance(data, dict):
        return False
    sub = data.get("sub")
    exp = data.get("exp")
    if not isinstance(sub, str):
        return False
    if not isinstance(exp, int) or isinstance(exp, bool):
        return False

    return ip_hash(ip, secret=secret) == sub and now <= exp


def check_session(
    authorization: str | None, ip: str, *, secret: bytes, now: int
) -> str | SessionErrorCode:
    """Check `Authorization: Bearer <token>` (cobalt: core/api.js lines 168-185).

    `ip` is the client address already grouped by SESSION_IPV6_PREFIX. Returns the
    token when it is valid.
    """
    if not authorization:
        return SessionErrorCode.MISSING
    if len(authorization) >= MAX_AUTHORIZATION_LENGTH:
        return SessionErrorCode.INVALID

    # cobalt: const [type, token, ...rest] = authorization.split(" ");
    #         if (!token || type.toLowerCase() !== 'bearer' || rest.length) ...
    parts = authorization.split(" ")
    if len(parts) != 2:
        return SessionErrorCode.INVALID
    scheme, token = parts
    if not token or scheme.lower() != BEARER_SCHEME:
        return SessionErrorCode.INVALID

    if not verify_token(token, ip, secret=secret, now=now):
        return SessionErrorCode.INVALID
    return token
