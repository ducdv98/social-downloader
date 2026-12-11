import base64
import hmac
import json
import re
from dataclasses import FrozenInstanceError

import pytest

import social_downloader.domain.session as session_module
from social_downloader.domain.session import (
    BEARER_SCHEME,
    JWT_LIFETIME_SECONDS,
    JWT_SECRET_MIN_LENGTH,
    MAX_AUTHORIZATION_LENGTH,
    SESSION_IPV6_PREFIX,
    SessionErrorCode,
    SessionToken,
    check_session,
    generate_token,
    ip_hash,
    new_jti,
    verify_token,
)

# --- Test helpers ---------------------------------------------------------------------
#
# These rebuild the token format with the standard library on their own, so the tests
# do not trust the module's private helpers (_b64url_encode, _sign, ...) to check
# themselves.

SECRET = b"0123456789abcdef-test-secret"
IP = "203.0.113.7"
JTI = "AbCd_-12"
NOW = 1765000000
LIFETIME = 120

# Computed with node from cobalt's security/jwt.js (generate, lines 21-40), with
# nanoid(8) replaced by JTI and the clock fixed at NOW:
#   createHmac("sha256", SECRET).update(IP).digest("base64url").slice(0, 8)
#   header.payload.signature as cobalt builds it
COBALT_IP_HASH = "OUB7FB75"
COBALT_TOKEN = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    ".eyJqdGkiOiJBYkNkXy0xMiIsInN1YiI6Ik9VQjdGQjc1IiwiZXhwIjoxNzY1MDAwMTIwfQ"
    ".257SR51WeeYRzBakm4x49t_yDjD7KKVDDclnMW4Oz8g"
)
COBALT_EXP = NOW + LIFETIME  # 1765000120, the exp claim inside COBALT_TOKEN

HEADER_PART = COBALT_TOKEN.split(".")[0]
BASE64URL = re.compile(r"[A-Za-z0-9_-]+")


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64url(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def _signed(payload_part: str, *, secret: bytes = SECRET) -> str:
    """A token with the real header, any payload part, and a valid signature."""
    signing_input = f"{HEADER_PART}.{payload_part}"
    signature = _b64url(hmac.digest(secret, signing_input.encode(), "sha256"))
    return f"{signing_input}.{signature}"


def _signed_claims(claims: object) -> str:
    """A validly signed token whose payload is any JSON value."""
    return _signed(_b64url(json.dumps(claims, separators=(",", ":")).encode()))


def _token(**overrides: object) -> SessionToken:
    """generate_token with the test defaults; keyword arguments replace them."""
    kwargs: dict[str, object] = {
        "secret": SECRET,
        "now": NOW,
        "lifetime": LIFETIME,
        "jti": JTI,
    }
    kwargs.update(overrides)
    ip = kwargs.pop("ip", IP)
    return generate_token(ip, **kwargs)  # type: ignore[arg-type]


# --- Constants -----------------------------------------------------------------------


def test_default_lifetime_matches_cobalt() -> None:
    # core/env.js line 103: jwtLifetime: env.JWT_EXPIRY || 120. 4b's Settings read it.
    assert JWT_LIFETIME_SECONDS == 120


def test_secret_min_length_matches_cobalt() -> None:
    # core/env.js line 139: validateEnvs throws when env.jwtSecret.length < 16.
    assert JWT_SECRET_MIN_LENGTH == 16


def test_session_ipv6_prefix_matches_cobalt() -> None:
    # core/api.js lines 181 and 228: getIP(req, 32), not the rate limit's /56.
    assert SESSION_IPV6_PREFIX == 32


# --- ip_hash: the "sub" claim --------------------------------------------------------
#
# cobalt's getIPHash (jwt.js:18-19) is makeHmac(ip).slice(0, 8): the first 8 base64url
# characters of HMAC-SHA256(JWT_SECRET, ip). The payload is readable by anyone, so it
# carries this hash, never the address.


def test_ip_hash_matches_cobalt() -> None:
    assert ip_hash(IP, secret=SECRET) == COBALT_IP_HASH


@pytest.mark.parametrize(
    "ip",
    [
        pytest.param("1.2.3.4", id="ipv4"),
        pytest.param("2001:db8::", id="ipv6 grouped by /32"),
        pytest.param("", id="empty string is still hashed"),
    ],
)
def test_ip_hash_is_8_base64url_characters(ip: str) -> None:
    digest = ip_hash(ip, secret=SECRET)
    assert len(digest) == 8
    assert BASE64URL.fullmatch(digest)


def test_ip_hash_depends_on_the_ip() -> None:
    assert ip_hash("1.2.3.4", secret=SECRET) != ip_hash("1.2.3.5", secret=SECRET)


def test_ip_hash_depends_on_the_secret() -> None:
    assert ip_hash(IP, secret=SECRET) != ip_hash(IP, secret=b"another-secret-16b")


def test_ip_hash_rejects_an_empty_secret() -> None:
    with pytest.raises(ValueError):
        ip_hash(IP, secret=b"")


def test_ip_hash_secret_is_keyword_only() -> None:
    with pytest.raises(TypeError):
        ip_hash(IP, SECRET)  # type: ignore[call-arg]


# --- new_jti: the random token id ----------------------------------------------------
#
# cobalt uses nanoid(8): 8 URL-safe characters. secrets.token_urlsafe(6) gives exactly
# 8, because 6 bytes are 48 bits and each base64url character holds 6 bits.


def test_new_jti_is_8_base64url_characters() -> None:
    jti = new_jti()
    assert len(jti) == 8
    assert BASE64URL.fullmatch(jti)


def test_new_jti_is_random() -> None:
    # 48 random bits: a repeat in 100 draws would be a broken generator, not bad luck.
    assert len({new_jti() for _ in range(100)}) == 100


# --- generate_token ------------------------------------------------------------------


def test_generate_token_matches_cobalt_byte_for_byte() -> None:
    assert _token() == SessionToken(token=COBALT_TOKEN, exp=LIFETIME - 2)


def test_header_is_cobalts_fixed_header() -> None:
    header = _token().token.split(".")[0]
    assert _unb64url(header) == b'{"alg":"HS256","typ":"JWT"}'


def test_payload_is_compact_json_in_cobalts_key_order() -> None:
    # JSON.stringify writes no spaces; json.dumps does unless separators=(",", ":").
    payload = _token().token.split(".")[1]
    assert _unb64url(payload) == b'{"jti":"AbCd_-12","sub":"OUB7FB75","exp":1765000120}'


def test_signature_is_hmac_of_header_dot_payload() -> None:
    token = _token().token
    header, payload, signature = token.split(".")
    expected = _b64url(hmac.digest(SECRET, f"{header}.{payload}".encode(), "sha256"))
    assert signature == expected


def test_token_has_three_parts_and_no_padding() -> None:
    token = _token().token
    parts = token.split(".")
    assert len(parts) == 3
    assert all(BASE64URL.fullmatch(part) for part in parts)
    assert "=" not in token


# (lifetime, expected exp claim, expected exp told to the client)
LIFETIME_CASES = [
    pytest.param(120, NOW + 120, 118, id="cobalt default"),
    pytest.param(3600, NOW + 3600, 3598, id="one hour"),
    pytest.param(2, NOW + 2, 0, id="two seconds"),
]


@pytest.mark.parametrize(("lifetime", "claim_exp", "client_exp"), LIFETIME_CASES)
def test_exp_claim_and_client_exp(
    lifetime: int, claim_exp: int, client_exp: int
) -> None:
    # The claim is an absolute time; the client gets a duration 2 seconds shorter
    # (jwt.js:39), so it asks for a new token before the server rejects the old one.
    result = _token(lifetime=lifetime)
    claims = json.loads(_unb64url(result.token.split(".")[1]))
    assert claims["exp"] == claim_exp
    assert result.exp == client_exp


def test_generate_token_is_deterministic() -> None:
    assert _token() == _token()


@pytest.mark.parametrize(
    "override",
    [
        pytest.param({"jti": "zzzzzzzz"}, id="jti"),
        pytest.param({"ip": "1.2.3.4"}, id="ip"),
        pytest.param({"now": NOW + 1}, id="now"),
        pytest.param({"lifetime": LIFETIME + 1}, id="lifetime"),
        pytest.param({"secret": b"another-secret-16b"}, id="secret"),
    ],
)
def test_every_input_changes_the_token(override: dict[str, object]) -> None:
    assert _token(**override).token != COBALT_TOKEN


def test_generate_token_rejects_an_empty_secret() -> None:
    with pytest.raises(ValueError):
        _token(secret=b"")


def test_generate_token_options_are_keyword_only() -> None:
    with pytest.raises(TypeError):
        generate_token(IP, SECRET, NOW, LIFETIME, JTI)  # type: ignore[call-arg]


def test_session_token_is_frozen() -> None:
    result = _token()
    with pytest.raises(FrozenInstanceError):
        result.exp = 0  # type: ignore[misc]


# --- verify_token: accepted ----------------------------------------------------------


def test_verify_accepts_cobalts_token() -> None:
    assert verify_token(COBALT_TOKEN, IP, secret=SECRET, now=NOW) is True


def test_verify_accepts_a_fresh_token() -> None:
    token = generate_token(
        "2001:db8::", secret=SECRET, now=NOW, lifetime=LIFETIME, jti=new_jti()
    ).token
    assert verify_token(token, "2001:db8::", secret=SECRET, now=NOW) is True


# (now, expected) for COBALT_TOKEN, whose exp claim is COBALT_EXP
EXPIRY_CASES = [
    pytest.param(NOW - 60, True, id="before issue (clock skew) is fine"),
    pytest.param(NOW, True, id="at issue"),
    pytest.param(COBALT_EXP - 1, True, id="one second before exp"),
    pytest.param(COBALT_EXP, True, id="at exp (cobalt's <=)"),
    pytest.param(COBALT_EXP + 1, False, id="one second after exp"),
    pytest.param(COBALT_EXP + 86_400, False, id="a day later"),
]


@pytest.mark.parametrize(("now", "expected"), EXPIRY_CASES)
def test_verify_checks_expiry(now: int, expected: bool) -> None:
    assert verify_token(COBALT_TOKEN, IP, secret=SECRET, now=now) is expected


@pytest.mark.parametrize(
    "claims",
    [
        pytest.param(
            {"jti": JTI, "sub": COBALT_IP_HASH, "exp": COBALT_EXP, "extra": 1},
            id="extra claim",
        ),
        pytest.param({"sub": COBALT_IP_HASH, "exp": COBALT_EXP}, id="no jti"),
        pytest.param(
            {"exp": COBALT_EXP, "sub": COBALT_IP_HASH, "jti": JTI}, id="other key order"
        ),
    ],
)
def test_verify_reads_only_sub_and_exp(claims: dict[str, object]) -> None:
    # cobalt's verify (jwt.js:59-60) reads data.sub and data.exp, nothing else.
    assert verify_token(_signed_claims(claims), IP, secret=SECRET, now=NOW) is True


# --- verify_token: wrong client, wrong secret, tampering -----------------------------


def test_verify_rejects_another_ip() -> None:
    assert verify_token(COBALT_TOKEN, "203.0.113.8", secret=SECRET, now=NOW) is False


def test_verify_rejects_another_secret() -> None:
    other = b"another-secret-16b"
    assert verify_token(COBALT_TOKEN, IP, secret=other, now=NOW) is False


def test_verify_rejects_a_token_signed_with_another_secret() -> None:
    claims = {"jti": JTI, "sub": COBALT_IP_HASH, "exp": COBALT_EXP}
    payload = _b64url(json.dumps(claims, separators=(",", ":")).encode())
    forged = _signed(payload, secret=b"attacker-secret!")
    assert verify_token(forged, IP, secret=SECRET, now=NOW) is False


def test_verify_rejects_a_longer_lifetime_written_by_the_client() -> None:
    # The payload is readable and writable by anyone; only the signature stops this.
    header, _, signature = COBALT_TOKEN.split(".")
    claims = {"jti": JTI, "sub": COBALT_IP_HASH, "exp": COBALT_EXP + 86_400}
    payload = _b64url(json.dumps(claims, separators=(",", ":")).encode())
    tampered = f"{header}.{payload}.{signature}"
    assert verify_token(tampered, IP, secret=SECRET, now=NOW) is False


def test_verify_rejects_another_header() -> None:
    # An "alg: none" header: the signature covers the header, so changing it fails.
    _, payload, signature = COBALT_TOKEN.split(".")
    header = _b64url(b'{"alg":"none","typ":"JWT"}')
    tampered = f"{header}.{payload}.{signature}"
    assert verify_token(tampered, IP, secret=SECRET, now=NOW) is False


def _flip_last(text: str) -> str:
    return text[:-1] + ("A" if text[-1] != "A" else "B")


TAMPER_CASES = [
    pytest.param(_flip_last(COBALT_TOKEN), id="last signature character changed"),
    pytest.param(COBALT_TOKEN[:-1], id="signature one character short"),
    pytest.param(COBALT_TOKEN + "A", id="signature one character long"),
    pytest.param(COBALT_TOKEN + "=", id="signature with padding"),
    pytest.param(COBALT_TOKEN.rsplit(".", 1)[0] + ".", id="empty signature"),
    pytest.param(
        COBALT_TOKEN.replace(".eyJqdGki", ".eyJqdGkI", 1),
        id="payload character changed",
    ),
    pytest.param(COBALT_TOKEN.swapcase(), id="swapped letter case"),
]


@pytest.mark.parametrize("token", TAMPER_CASES)
def test_verify_rejects_tampered_tokens(token: str) -> None:
    assert verify_token(token, IP, secret=SECRET, now=NOW) is False


# --- verify_token: not three parts ---------------------------------------------------
#
# cobalt splits with a limit of 3 and compares the parts joined again with the token
# (jwt.js:44-49): that accepts exactly three parts. split(".") with len == 3 is the
# same rule.

SHAPE_CASES = [
    pytest.param("", id="empty"),
    pytest.param("abc", id="one part"),
    pytest.param("abc.def", id="two parts"),
    pytest.param(COBALT_TOKEN + ".x", id="four parts"),
    pytest.param(COBALT_TOKEN + ".", id="trailing dot"),
    pytest.param("." + COBALT_TOKEN, id="leading dot"),
    pytest.param("..", id="three empty parts"),
    pytest.param(" " + COBALT_TOKEN, id="leading space"),
    pytest.param(COBALT_TOKEN + " ", id="trailing space"),
    pytest.param(COBALT_TOKEN.replace(".", "..", 1), id="double dot"),
]


@pytest.mark.parametrize("token", SHAPE_CASES)
def test_verify_rejects_malformed_tokens(token: str) -> None:
    assert verify_token(token, IP, secret=SECRET, now=NOW) is False


# --- verify_token: non-ASCII input ---------------------------------------------------
#
# A client can send any Latin-1 character in a header. hmac.compare_digest raises
# TypeError for non-ASCII str arguments, so the comparison must run on bytes.

NON_ASCII_CASES = [
    pytest.param(COBALT_TOKEN[:-1] + "é", id="in the signature"),
    pytest.param(f"{HEADER_PART}.é.{COBALT_TOKEN.split('.')[2]}", id="in the payload"),
    pytest.param("ÿ.ÿ.ÿ", id="every part"),
]


@pytest.mark.parametrize("token", NON_ASCII_CASES)
def test_verify_returns_false_for_non_ascii_instead_of_raising(token: str) -> None:
    assert verify_token(token, IP, secret=SECRET, now=NOW) is False


# --- verify_token: validly signed, broken payload ------------------------------------
#
# Only a holder of the secret can sign these, so they test the defensive steps 5 to 7.
# cobalt crashes here (JSON.parse throws, caught as error.api.generic); we return False.

BROKEN_PAYLOAD_CASES = [
    pytest.param(_signed("a"), id="not base64 (1 character)"),
    pytest.param(_signed(""), id="empty payload"),
    pytest.param(_signed(_b64url(b"not json")), id="not json"),
    pytest.param(_signed(_b64url(b"\x80abc")), id="not utf-8"),
    pytest.param(_signed(_b64url(b'{"sub":')), id="truncated json"),
]


@pytest.mark.parametrize("token", BROKEN_PAYLOAD_CASES)
def test_verify_rejects_undecodable_payloads(token: str) -> None:
    assert verify_token(token, IP, secret=SECRET, now=NOW) is False


# (claims) that decode fine but are not a valid session
BAD_CLAIMS_CASES = [
    pytest.param([COBALT_IP_HASH, COBALT_EXP], id="list"),
    pytest.param("text", id="string"),
    pytest.param(1, id="number"),
    pytest.param(None, id="null"),
    pytest.param({}, id="empty object"),
    pytest.param({"exp": COBALT_EXP}, id="no sub"),
    pytest.param({"sub": COBALT_IP_HASH}, id="no exp"),
    pytest.param({"sub": None, "exp": COBALT_EXP}, id="sub null"),
    pytest.param({"sub": 12345678, "exp": COBALT_EXP}, id="sub number"),
    pytest.param({"sub": [COBALT_IP_HASH], "exp": COBALT_EXP}, id="sub list"),
    pytest.param({"sub": COBALT_IP_HASH, "exp": None}, id="exp null"),
    pytest.param({"sub": COBALT_IP_HASH, "exp": str(COBALT_EXP)}, id="exp string"),
    pytest.param({"sub": COBALT_IP_HASH, "exp": float(COBALT_EXP)}, id="exp float"),
]


@pytest.mark.parametrize("claims", BAD_CLAIMS_CASES)
def test_verify_rejects_bad_claims(claims: object) -> None:
    assert verify_token(_signed_claims(claims), IP, secret=SECRET, now=NOW) is False


def test_verify_rejects_exp_true() -> None:
    # bool is a subclass of int, and True == 1, so "now <= exp" would pass at now=1
    # if the type check used isinstance(exp, int) alone.
    token = _signed_claims({"sub": COBALT_IP_HASH, "exp": True})
    assert verify_token(token, IP, secret=SECRET, now=1) is False


def test_verify_rejects_exp_false() -> None:
    token = _signed_claims({"sub": COBALT_IP_HASH, "exp": False})
    assert verify_token(token, IP, secret=SECRET, now=0) is False


# --- verify_token: arguments ---------------------------------------------------------


def test_verify_rejects_an_empty_secret() -> None:
    with pytest.raises(ValueError):
        verify_token(COBALT_TOKEN, IP, secret=b"", now=NOW)


def test_verify_options_are_keyword_only() -> None:
    with pytest.raises(TypeError):
        verify_token(COBALT_TOKEN, IP, SECRET, NOW)  # type: ignore[call-arg]


# --- check_session: the Authorization header on POST / (Phase 7, item 4c) ------------
#
# cobalt: core/api.js lines 168-185.
#
#   const authorization = req.header("Authorization");
#   if (!authorization) return fail(res, "error.api.auth.jwt.missing");
#   if (authorization.length >= 256) return fail(res, "error.api.auth.jwt.invalid");
#   const [ type, token, ...rest ] = authorization.split(" ");
#   if (!token || type.toLowerCase() !== 'bearer' || rest.length) {
#       return fail(res, "error.api.auth.jwt.invalid");
#   }
#   if (!jwt.verify(token, getIP(req, 32))) return fail(...invalid);

BEARER = f"Bearer {COBALT_TOKEN}"


def _check(authorization: str | None, *, ip: str = IP, now: int = NOW) -> object:
    return check_session(authorization, ip, secret=SECRET, now=now)


def test_session_constants_match_cobalt() -> None:
    assert MAX_AUTHORIZATION_LENGTH == 256
    assert BEARER_SCHEME == "bearer"


def test_session_error_codes() -> None:
    assert SessionErrorCode.MISSING.value == "auth.jwt.missing"
    assert SessionErrorCode.INVALID.value == "auth.jwt.invalid"


def test_a_valid_header_returns_the_token() -> None:
    assert _check(BEARER) == COBALT_TOKEN


@pytest.mark.parametrize(
    "scheme",
    [
        pytest.param("Bearer", id="Bearer"),
        pytest.param("bearer", id="lower case"),
        pytest.param("BEARER", id="upper case"),
        pytest.param("bEaReR", id="mixed case"),
    ],
)
def test_scheme_is_case_insensitive(scheme: str) -> None:
    assert _check(f"{scheme} {COBALT_TOKEN}") == COBALT_TOKEN


@pytest.mark.parametrize(
    "authorization",
    [
        pytest.param(None, id="no header"),
        pytest.param("", id="empty header"),
    ],
)
def test_no_header_is_missing(authorization: str | None) -> None:
    assert _check(authorization) is SessionErrorCode.MISSING


# (header) that must give INVALID
INVALID_HEADER_CASES = [
    pytest.param("Bearer", id="scheme only"),
    pytest.param("Bearer ", id="empty token"),
    pytest.param(f"Bearer  {COBALT_TOKEN}", id="two spaces"),
    pytest.param(f" Bearer {COBALT_TOKEN}", id="leading space"),
    pytest.param(f"{BEARER} ", id="trailing space"),
    pytest.param(f"{BEARER} extra", id="a third part"),
    pytest.param(f"Bearer\t{COBALT_TOKEN}", id="tab instead of a space"),
    pytest.param(f"Basic {COBALT_TOKEN}", id="another scheme"),
    pytest.param(f"Api-Key {COBALT_TOKEN}", id="the api key scheme"),
    pytest.param(f"Bearers {COBALT_TOKEN}", id="scheme with an extra letter"),
    pytest.param(COBALT_TOKEN, id="token without a scheme"),
    pytest.param("Bearer not-a-token", id="not a token"),
    pytest.param(f"Bearer {COBALT_TOKEN}x", id="tampered token"),
]


@pytest.mark.parametrize("authorization", INVALID_HEADER_CASES)
def test_bad_headers_are_invalid(authorization: str) -> None:
    assert _check(authorization) is SessionErrorCode.INVALID


def test_an_expired_token_is_invalid() -> None:
    assert _check(BEARER, now=COBALT_EXP + 1) is SessionErrorCode.INVALID


def test_a_token_from_another_ip_is_invalid() -> None:
    assert _check(BEARER, ip="198.51.100.9") is SessionErrorCode.INVALID


def test_a_token_signed_with_another_secret_is_invalid() -> None:
    result = check_session(BEARER, IP, secret=b"another-secret-16b", now=NOW)
    assert result is SessionErrorCode.INVALID


def test_the_length_check_comes_before_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A valid token can't be padded to 256 characters, so a spy stands in for
    # verify_token: at 256 characters it must not be called at all.
    calls: list[str] = []

    def spy(token: str, ip: str, *, secret: bytes, now: int) -> bool:
        calls.append(token)
        return True

    monkeypatch.setattr(session_module, "verify_token", spy)
    token = "t" * (MAX_AUTHORIZATION_LENGTH - len("Bearer "))
    assert _check(f"Bearer {token}") is SessionErrorCode.INVALID  # 256 characters
    assert calls == []
    shorter = token[:-1]
    assert _check(f"Bearer {shorter}") == shorter  # 255 characters
    assert calls == [shorter]


def test_check_session_options_are_keyword_only() -> None:
    with pytest.raises(TypeError):
        check_session(BEARER, IP, SECRET, NOW)  # type: ignore[call-arg]
