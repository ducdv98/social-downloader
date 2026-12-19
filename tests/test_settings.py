"""Settings from environment variables (Phase 7, item 1).

cobalt reads its variables in api/src/core/env.js (`loadEnvs`, lines 41-137). Its
numbers use `(env.X && parseInt(env.X)) || default`, so "abc" and "0" both fall
back to the default without a word. We stop the server instead (fail fast): a
bad value raises pydantic's ValidationError when Settings() is built.

tests/conftest.py clears every settings variable before each test, and
monkeypatch.setenv puts one back for the length of a test.
"""

from dataclasses import FrozenInstanceError
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

import social_downloader.api.settings as settings_module
from social_downloader.api.app import app, get_settings, lifespan
from social_downloader.api.settings import (
    API_INSTANCE_COUNT,
    API_LISTEN_ADDRESS,
    API_PORT,
    SessionSettings,
    Settings,
)
from social_downloader.domain.ratelimit import (
    RATELIMIT_MAX,
    RATELIMIT_WINDOW_SECONDS,
    SESSION_RATELIMIT_MAX,
    SESSION_RATELIMIT_WINDOW_SECONDS,
    TUNNEL_RATELIMIT_MAX,
    TUNNEL_RATELIMIT_WINDOW_SECONDS,
)
from social_downloader.domain.session import JWT_LIFETIME_SECONDS, JWT_SECRET_MIN_LENGTH
from social_downloader.domain.url import SERVICES
from social_downloader.infra.crypto import HMAC_KEY_MIN_BYTES
from social_downloader.infra.ffmpeg import FFMPEG_BINARY, MAX_FFMPEG_PROCESSES
from social_downloader.services.tunnel import TUNNEL_LIFESPAN_SECONDS

# --- defaults ---------------------------------------------------------------------


def test_defaults_come_from_the_existing_constants() -> None:
    settings = Settings()
    assert settings.api_url is None
    assert settings.disabled_services == frozenset()
    assert settings.freebind_cidr is None
    assert settings.tunnel_lifespan == TUNNEL_LIFESPAN_SECONDS
    assert settings.max_ffmpeg_processes == MAX_FFMPEG_PROCESSES
    assert settings.ffmpeg_binary == FFMPEG_BINARY
    assert settings.tunnel_hmac_key is None
    assert settings.ratelimit_window == RATELIMIT_WINDOW_SECONDS
    assert settings.ratelimit_max == RATELIMIT_MAX
    assert settings.tunnel_ratelimit_window == TUNNEL_RATELIMIT_WINDOW_SECONDS
    assert settings.tunnel_ratelimit_max == TUNNEL_RATELIMIT_MAX


def test_default_values() -> None:
    # The numbers themselves, so changing a constant shows up here too.
    # cobalt: TUNNEL_LIFESPAN defaults to 90 (env.js line 90). The ffmpeg cap is
    # ours (ADR 0017).
    settings = Settings()
    assert settings.tunnel_lifespan == 90
    assert settings.max_ffmpeg_processes == 4
    assert settings.ffmpeg_binary == "ffmpeg"
    # cobalt: core/env.js lines 75-79 (RATELIMIT_* 60 / 20, TUNNEL_RATELIMIT_* 60 / 40).
    assert settings.ratelimit_window == 60
    assert settings.ratelimit_max == 20
    assert settings.tunnel_ratelimit_window == 60
    assert settings.tunnel_ratelimit_max == 40


def test_every_service_is_enabled_by_default() -> None:
    assert Settings().enabled_services == frozenset(SERVICES)


def test_env_gate_defaults() -> None:
    settings = Settings()
    assert settings.force_local_processing == "never"
    assert settings.enable_deprecated_youtube_hls == "never"
    assert settings.youtube_allow_better_audio is True
    assert settings.processing_priority is None


@pytest.mark.parametrize(
    ("name", "raw", "expected"),
    [
        ("FORCE_LOCAL_PROCESSING", "always", "always"),
        ("FORCE_LOCAL_PROCESSING", "session", "session"),
        ("FORCE_LOCAL_PROCESSING", "", "never"),
        ("ENABLE_DEPRECATED_YOUTUBE_HLS", "key", "key"),
        ("ENABLE_DEPRECATED_YOUTUBE_HLS", "always", "always"),
        ("ENABLE_DEPRECATED_YOUTUBE_HLS", "", "never"),
        ("YOUTUBE_ALLOW_BETTER_AUDIO", "0", False),
        ("YOUTUBE_ALLOW_BETTER_AUDIO", "false", True),
        ("YOUTUBE_ALLOW_BETTER_AUDIO", "", True),
        ("PROCESSING_PRIORITY", "-5", -5),
        ("PROCESSING_PRIORITY", "0", 0),
        ("PROCESSING_PRIORITY", "  +7.5", 7),
        ("PROCESSING_PRIORITY", "-0xA", -10),
        ("PROCESSING_PRIORITY", "0x", None),
        ("PROCESSING_PRIORITY", "", None),
        ("PROCESSING_PRIORITY", "invalid", None),
    ],
)
def test_env_gate_values(
    monkeypatch: pytest.MonkeyPatch, name: str, raw: str, expected: object
) -> None:
    monkeypatch.setattr(settings_module, "_PLATFORM", "linux")
    monkeypatch.setenv(name, raw)
    assert getattr(Settings(), name.lower()) == expected


@pytest.mark.parametrize(
    ("name", "raw"),
    [
        ("FORCE_LOCAL_PROCESSING", "key"),
        ("ENABLE_DEPRECATED_YOUTUBE_HLS", "session"),
    ],
)
def test_invalid_env_gate(monkeypatch: pytest.MonkeyPatch, name: str, raw: str) -> None:
    monkeypatch.setenv(name, raw)
    with pytest.raises(ValidationError, match=f"Invalid {name}"):
        Settings()


def test_processing_priority_is_ignored_on_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings_module, "_PLATFORM", "win32")
    monkeypatch.setenv("PROCESSING_PRIORITY", "5")
    assert Settings().processing_priority is None


# --- reading values ---------------------------------------------------------------

# (variable, raw value, Settings attribute, expected value)
READ_CASES = [
    pytest.param("TUNNEL_LIFESPAN", "300", "tunnel_lifespan", 300, id="lifespan"),
    pytest.param(
        "MAX_FFMPEG_PROCESSES", "16", "max_ffmpeg_processes", 16, id="ffmpeg cap"
    ),
    pytest.param(
        "FFMPEG_BINARY",
        "/usr/local/bin/ffmpeg",
        "ffmpeg_binary",
        "/usr/local/bin/ffmpeg",
        id="ffmpeg binary",
    ),
    # The rate-limit variables keep cobalt's names: RATELIMIT, not RATE_LIMIT.
    pytest.param("RATELIMIT_WINDOW", "30", "ratelimit_window", 30, id="api window"),
    pytest.param("RATELIMIT_MAX", "100", "ratelimit_max", 100, id="api max"),
    pytest.param(
        "TUNNEL_RATELIMIT_WINDOW",
        "120",
        "tunnel_ratelimit_window",
        120,
        id="tunnel window",
    ),
    pytest.param(
        "TUNNEL_RATELIMIT_MAX", "80", "tunnel_ratelimit_max", 80, id="tunnel max"
    ),
    pytest.param("RATELIMIT_MAX", "1", "ratelimit_max", 1, id="smallest max"),
    # pydantic-settings matches names case-insensitively by default.
    pytest.param("tunnel_lifespan", "120", "tunnel_lifespan", 120, id="lowercase name"),
]


@pytest.mark.parametrize(("variable", "raw", "attribute", "expected"), READ_CASES)
def test_reads_a_variable(
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
    raw: str,
    attribute: str,
    expected: object,
) -> None:
    monkeypatch.setenv(variable, raw)
    assert getattr(Settings(), attribute) == expected


def test_the_spelling_with_an_underscore_is_ignored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Unknown variables are ignored (item 1), so RATE_LIMIT_MAX changes nothing.
    monkeypatch.setenv("RATE_LIMIT_MAX", "5")
    assert Settings().ratelimit_max == RATELIMIT_MAX


# (variable, raw value). Every row would quietly become the default in cobalt
# ("0", "abc" and "" are falsy after parseInt); here each one stops the server.
BAD_NUMBER_CASES = [
    pytest.param(variable, raw, id=f"{variable}={raw!r}")
    for variable in (
        "TUNNEL_LIFESPAN",
        "MAX_FFMPEG_PROCESSES",
        "RATELIMIT_WINDOW",
        "RATELIMIT_MAX",
        "TUNNEL_RATELIMIT_WINDOW",
        "TUNNEL_RATELIMIT_MAX",
    )
    for raw in ("0", "-1", "abc", "1.5", "")
]


@pytest.mark.parametrize(("variable", "raw"), BAD_NUMBER_CASES)
def test_rejects_a_number_that_is_not_a_positive_int(
    monkeypatch: pytest.MonkeyPatch, variable: str, raw: str
) -> None:
    monkeypatch.setenv(variable, raw)
    # The error names the field, so the operator knows which variable to fix.
    with pytest.raises(ValidationError, match=variable.lower()):
        Settings()


def test_rejects_an_empty_ffmpeg_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FFMPEG_BINARY", "")
    with pytest.raises(ValidationError, match="ffmpeg_binary"):
        Settings()


# --- API_URL ----------------------------------------------------------------------

# (raw value, str() of the parsed URL). cobalt uses API_URL as the base of every
# tunnel link (`new URL('/tunnel', env.apiURL)`, stream/manage.js line 59) and
# shows it in GET / (core/api.js line 55). HttpUrl adds the "/" after a bare host.
API_URL_CASES = [
    pytest.param("https://dl.example.com", "https://dl.example.com/", id="bare host"),
    pytest.param("https://dl.example.com/", "https://dl.example.com/", id="slash"),
    pytest.param("http://localhost:9000/", "http://localhost:9000/", id="port"),
    pytest.param(
        "https://example.com/media/", "https://example.com/media/", id="with a path"
    ),
]


@pytest.mark.parametrize(("raw", "expected"), API_URL_CASES)
def test_reads_api_url(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: str
) -> None:
    monkeypatch.setenv("API_URL", raw)
    assert str(Settings().api_url) == expected


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param("not a url", id="not a url"),
        pytest.param("ftp://dl.example.com", id="not http"),
        pytest.param("dl.example.com", id="no scheme"),
        pytest.param("", id="empty"),
    ],
)
def test_rejects_a_bad_api_url(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("API_URL", raw)
    with pytest.raises(ValidationError, match="api_url"):
        Settings()


# --- API_PORT and API_LISTEN_ADDRESS (item 5a) -------------------------------------
#
# cobalt: apiPort = env.API_PORT || 9000 and listenAddress = env.API_LISTEN_ADDRESS
# (core/env.js lines 64 and 67). Unset, Node listens on every interface; "0.0.0.0"
# is the closest uvicorn value. main() passes both to uvicorn.run.


def test_server_address_defaults() -> None:
    settings = Settings()
    assert settings.api_port == API_PORT == 9000
    assert settings.api_listen_address == API_LISTEN_ADDRESS == "0.0.0.0"


# (variable, raw value, Settings attribute, expected value)
SERVER_READ_CASES = [
    pytest.param("API_PORT", "8080", "api_port", 8080, id="port"),
    pytest.param("API_PORT", "1", "api_port", 1, id="lowest port"),
    pytest.param("API_PORT", "65535", "api_port", 65535, id="highest port"),
    pytest.param(
        "API_LISTEN_ADDRESS", "127.0.0.1", "api_listen_address", "127.0.0.1", id="ipv4"
    ),
    pytest.param("API_LISTEN_ADDRESS", "::", "api_listen_address", "::", id="ipv6"),
    pytest.param(
        "API_LISTEN_ADDRESS", "localhost", "api_listen_address", "localhost", id="name"
    ),
]


@pytest.mark.parametrize(
    ("variable", "raw", "attribute", "expected"), SERVER_READ_CASES
)
def test_reads_a_server_variable(
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
    raw: str,
    attribute: str,
    expected: object,
) -> None:
    monkeypatch.setenv(variable, raw)
    assert getattr(Settings(), attribute) == expected


# A TCP port is 1 to 65535. cobalt would pass "abc" or "0" on to Node's listen().
@pytest.mark.parametrize(
    "raw",
    [
        pytest.param("0", id="zero"),
        pytest.param("65536", id="too high"),
        pytest.param("-1", id="negative"),
        pytest.param("abc", id="not a number"),
        pytest.param("1.5", id="not an int"),
        pytest.param("", id="empty"),
    ],
)
def test_rejects_a_bad_port(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("API_PORT", raw)
    with pytest.raises(ValidationError, match="api_port"):
        Settings()


def test_rejects_an_empty_listen_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_LISTEN_ADDRESS", "")
    with pytest.raises(ValidationError, match="api_listen_address"):
        Settings()


# --- CORS_WILDCARD and CORS_URL ----------------------------------------------------
#
# cobalt: corsWildcard = env.CORS_WILDCARD !== '0' and corsURL = env.CORS_URL
# (core/env.js lines 70-71). Only the text "0" turns the wildcard off there; we
# read a bool, so "false", "no" and "off" do too, and nonsense stops the server.
# CORS_URL must be an origin, and only counts with the wildcard off (ADR 0024).


def test_cors_defaults() -> None:
    settings = Settings()
    assert settings.cors_wildcard is True
    assert settings.cors_url is None
    assert settings.cors_origin is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        pytest.param("0", False, id="0"),
        pytest.param("1", True, id="1"),
        pytest.param("false", False, id="false"),
        pytest.param("true", True, id="true"),
        pytest.param("no", False, id="no"),
        pytest.param("off", False, id="off"),
    ],
)
def test_reads_cors_wildcard(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: bool
) -> None:
    monkeypatch.setenv("CORS_WILDCARD", raw)
    assert Settings().cors_wildcard is expected


@pytest.mark.parametrize("raw", ["maybe", "2", ""])
def test_rejects_a_bad_cors_wildcard(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("CORS_WILDCARD", raw)
    with pytest.raises(ValidationError, match="cors_wildcard"):
        Settings()


# (raw CORS_URL, expected cors_origin). A browser's Origin header is lower case,
# has no path and no default port, and uses the xn-- form of a non-ASCII host.
CORS_URL_CASES = [
    pytest.param("https://web.example", "https://web.example", id="bare"),
    pytest.param("https://web.example/", "https://web.example", id="trailing slash"),
    pytest.param("https://Web.Example", "https://web.example", id="upper case"),
    pytest.param("https://web.example:443", "https://web.example", id="default port"),
    pytest.param("http://localhost:5173", "http://localhost:5173", id="other port"),
    pytest.param("https://bücher.example", "https://xn--bcher-kva.example", id="idn"),
]


@pytest.mark.parametrize(("raw", "expected"), CORS_URL_CASES)
def test_reads_cors_url_as_an_origin(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: str
) -> None:
    monkeypatch.setenv("CORS_WILDCARD", "0")
    monkeypatch.setenv("CORS_URL", raw)
    assert Settings().cors_origin == expected


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param("https://web.example/app", id="path"),
        pytest.param("https://web.example/?x=1", id="query"),
        pytest.param("https://web.example/#top", id="fragment"),
        # pydantic keeps an empty "?" or "#" as "" (not None), and str() keeps it too,
        # so the origin would become "https://web.example/?" and never match.
        pytest.param("https://web.example/?", id="empty query"),
        pytest.param("https://web.example/#", id="empty fragment"),
        pytest.param("https://user:pass@web.example", id="user and password"),
        pytest.param("https://user@web.example", id="user only"),
        pytest.param("ftp://web.example", id="not http"),
        pytest.param("web.example", id="no scheme"),
    ],
)
def test_rejects_a_cors_url_that_is_not_an_origin(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv("CORS_WILDCARD", "0")
    monkeypatch.setenv("CORS_URL", raw)
    with pytest.raises(ValidationError, match="cors_url"):
        Settings()


def test_an_empty_cors_url_is_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    # cobalt: "" is falsy, so `CORS_URL=` in a .env file means no URL.
    monkeypatch.setenv("CORS_WILDCARD", "0")
    monkeypatch.setenv("CORS_URL", "")
    settings = Settings()
    assert settings.cors_url is None
    assert settings.cors_origin is None


def test_an_empty_cors_url_with_the_wildcard_on_is_fine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CORS_URL", "")
    assert Settings().cors_wildcard is True


def test_cors_url_with_the_wildcard_on_stops_the_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # cobalt ignores CORS_URL here, and the instance stays open to every origin
    # while its operator believes it is restricted to one.
    monkeypatch.setenv("CORS_URL", "https://web.example")
    with pytest.raises(ValidationError, match="CORS_URL needs CORS_WILDCARD=0"):
        Settings()


def test_the_wildcard_off_without_a_url_is_fine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CORS_WILDCARD", "0")
    settings = Settings()
    assert settings.cors_wildcard is False
    assert settings.cors_origin is None


# --- DISABLED_SERVICES ------------------------------------------------------------

# (raw value, expected disabled_services). cobalt: `env.DISABLED_SERVICES?.split(',')`
# (env.js line 43), with no trimming, so " twitter" would never match a service.
# We strip each item and drop empty ones. The comma rows also prove that NoDecode
# is in place: without it pydantic-settings runs json.loads on the value first,
# and "tiktok,twitter" is not JSON.
DISABLED_CASES = [
    pytest.param("tiktok", frozenset({"tiktok"}), id="one"),
    pytest.param("tiktok,twitter", frozenset({"tiktok", "twitter"}), id="two"),
    pytest.param(" tiktok , twitter ", frozenset({"tiktok", "twitter"}), id="spaces"),
    pytest.param("tiktok,,twitter,", frozenset({"tiktok", "twitter"}), id="empties"),
    pytest.param("tiktok,tiktok", frozenset({"tiktok"}), id="repeated"),
    pytest.param("", frozenset(), id="empty string disables nothing"),
    pytest.param(" , ", frozenset(), id="only separators"),
]


@pytest.mark.parametrize(("raw", "expected"), DISABLED_CASES)
def test_reads_disabled_services(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: frozenset[str]
) -> None:
    monkeypatch.setenv("DISABLED_SERVICES", raw)
    assert Settings().disabled_services == expected


def test_disabled_services_is_a_frozenset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISABLED_SERVICES", "tiktok")
    assert isinstance(Settings().disabled_services, frozenset)


def test_enabled_services_leaves_out_the_disabled_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DISABLED_SERVICES", "tiktok,twitter")
    assert Settings().enabled_services == frozenset(SERVICES) - {"tiktok", "twitter"}


def test_every_service_can_be_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISABLED_SERVICES", ",".join(SERVICES))
    assert Settings().enabled_services == frozenset()


# (raw value, a name the error must mention). cobalt ignores unknown names, so a
# typo leaves the service on without a word.
UNKNOWN_SERVICE_CASES = [
    pytest.param("tiktk", "tiktk", id="typo"),
    pytest.param("tiktok,myspace", "myspace", id="never ported"),
    # Service keys are lowercase and matched exactly, like cobalt's.
    pytest.param("TikTok", "TikTok", id="wrong case"),
    # NoDecode: JSON is not a second accepted format, only the comma list is.
    pytest.param('["tiktok"]', "tiktok", id="json list"),
]


@pytest.mark.parametrize(("raw", "named"), UNKNOWN_SERVICE_CASES)
def test_rejects_an_unknown_service(
    monkeypatch: pytest.MonkeyPatch, raw: str, named: str
) -> None:
    monkeypatch.setenv("DISABLED_SERVICES", raw)
    with pytest.raises(ValidationError, match="unknown services") as caught:
        Settings()
    assert named in str(caught.value)


def test_enabled_services_cannot_be_set_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # It is a property computed from disabled_services, not a field, so there is
    # no ENABLED_SERVICES variable.
    monkeypatch.setenv("ENABLED_SERVICES", "tiktok")
    assert "enabled_services" not in Settings.model_fields
    assert Settings().enabled_services == frozenset(SERVICES)


# --- TUNNEL_HMAC_KEY --------------------------------------------------------------

# cobalt has no variable: the primary process makes randomBytes(64) and sends it
# to its workers (security/secrets.js lines 4-20). uvicorn workers can't share a
# value that way, so ADR 0011 reads it from the environment.
LONG_KEY = "long-enough-secret-value-0123456789"  # 35 bytes
SHORT_KEY = "short-secret-value"  # 18 bytes


def test_reads_the_hmac_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TUNNEL_HMAC_KEY", LONG_KEY)
    key = Settings().tunnel_hmac_key
    assert isinstance(key, SecretStr)
    assert key.get_secret_value() == LONG_KEY


def test_hmac_key_of_exactly_the_minimum_length(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TUNNEL_HMAC_KEY", "k" * HMAC_KEY_MIN_BYTES)
    assert Settings().tunnel_hmac_key is not None


def test_rejects_a_key_one_byte_too_short(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TUNNEL_HMAC_KEY", "k" * (HMAC_KEY_MIN_BYTES - 1))
    with pytest.raises(ValidationError, match="tunnel_hmac_key"):
        Settings()


def test_key_length_counts_bytes_not_characters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # "é" is 2 bytes in UTF-8: 16 characters are 32 bytes, which is enough.
    monkeypatch.setenv("TUNNEL_HMAC_KEY", "é" * (HMAC_KEY_MIN_BYTES // 2))
    assert Settings().tunnel_hmac_key is not None


def test_the_error_does_not_show_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    # Startup errors end up in logs; a secret must never be printed there.
    # By default pydantic prints the raw input (`input_value='short-secret-value'`)
    # even for a SecretStr field, so this needs `hide_input_in_errors=True`.
    monkeypatch.setenv("TUNNEL_HMAC_KEY", SHORT_KEY)
    with pytest.raises(ValidationError) as caught:
        Settings()
    assert SHORT_KEY not in str(caught.value)
    assert SHORT_KEY not in repr(caught.value)


def test_repr_and_str_hide_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TUNNEL_HMAC_KEY", LONG_KEY)
    settings = Settings()
    assert LONG_KEY not in repr(settings)
    assert LONG_KEY not in str(settings)


# --- API_REDIS_URL (Phase 8, item 2a) ---------------------------------------------
#
# cobalt: redisURL: env.API_REDIS_URL (core/env.js line 112), a plain string that
# createClient() parses later. RedisDsn checks it at startup instead: only redis://
# and rediss:// (Redis over TLS), and it fills in the default host, port and
# database number ("/0"). Unset (or empty), the tunnel store stays in memory.
REDIS_PASSWORD = "s3cret-redis-pass"


def test_redis_is_off_by_default() -> None:
    assert Settings().api_redis_url is None


# (raw value, str() of the parsed URL)
REDIS_URL_CASES = [
    pytest.param(
        "redis://redis:6379/0", "redis://redis:6379/0", id="compose service name"
    ),
    pytest.param("redis://redis", "redis://redis:6379/0", id="port and db filled in"),
    pytest.param("redis://localhost/3", "redis://localhost:6379/3", id="db number 3"),
    pytest.param(
        "redis://cache.example:6380/1",
        "redis://cache.example:6380/1",
        id="other port",
    ),
    pytest.param(
        "rediss://:pw@cache.example:6380/2",
        "rediss://:pw@cache.example:6380/2",
        id="tls with a password",
    ),
    pytest.param(
        "redis://default:pw@redis:6379/0",
        "redis://default:pw@redis:6379/0",
        id="user and password (Redis 6 ACL)",
    ),
    pytest.param("redis://", "redis://localhost:6379/0", id="bare scheme: localhost"),
]


@pytest.mark.parametrize(("raw", "expected"), REDIS_URL_CASES)
def test_reads_the_redis_url(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: str
) -> None:
    monkeypatch.setenv("API_REDIS_URL", raw)
    assert str(Settings().api_redis_url) == expected


# (raw value). Each one stops the startup; cobalt would only fail at the first
# request that touches the store.
BAD_REDIS_URL_CASES = [
    pytest.param("http://redis:6379/0", id="http scheme"),
    pytest.param("unix:///run/redis.sock", id="unix socket scheme"),
    pytest.param("redis:6379", id="no //"),
    pytest.param("redis-host:6379", id="no scheme"),
    pytest.param("redis://redis:99999/0", id="port out of range"),
    pytest.param("redis://:pw@", id="password but no host"),
]


@pytest.mark.parametrize("raw", BAD_REDIS_URL_CASES)
def test_rejects_a_bad_redis_url(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("API_REDIS_URL", raw)
    with pytest.raises(ValidationError, match="api_redis_url"):
        Settings()


def test_an_empty_redis_url_is_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    # `API_REDIS_URL=` in a .env file or a compose file means "off", as in cobalt.
    monkeypatch.setenv("API_REDIS_URL", "")
    assert Settings().api_redis_url is None


def test_repr_and_str_hide_the_redis_url(monkeypatch: pytest.MonkeyPatch) -> None:
    # The URL can carry a password, so Field(repr=False) leaves the whole field out.
    monkeypatch.setenv("API_REDIS_URL", f"redis://:{REDIS_PASSWORD}@redis:6379/0")
    settings = Settings()
    assert REDIS_PASSWORD not in repr(settings)
    assert REDIS_PASSWORD not in str(settings)
    assert "api_redis_url" not in repr(settings)


def test_the_redis_url_error_does_not_show_the_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # hide_input_in_errors=True (already on the model) keeps the raw value out.
    monkeypatch.setenv("API_REDIS_URL", f"http://:{REDIS_PASSWORD}@redis:6379/0")
    with pytest.raises(ValidationError) as caught:
        Settings()
    assert REDIS_PASSWORD not in str(caught.value)
    assert REDIS_PASSWORD not in repr(caught.value)


# --- RATE_SALT (Phase 8, item 3b) ------------------------------------------------
#
# cobalt: the primary process makes rateSalt = randomBytes(64) and sends it to every
# worker (security/secrets.js lines 4-20), so it is new on every start. uvicorn
# workers can't send each other values, so the salt comes from the environment,
# like TUNNEL_HMAC_KEY (ADR 0027). It is the key of the HMAC in rate_key, so it
# needs the same minimum length: HMAC_KEY_MIN_BYTES (32 bytes).
RATE_SALT = "rate-salt-long-enough-0123456789abcd"  # 36 bytes
SHORT_RATE_SALT = "short-salt"  # 10 bytes


def test_rate_salt_is_off_by_default() -> None:
    assert Settings().rate_salt is None


def test_reads_the_rate_salt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RATE_SALT", RATE_SALT)
    salt = Settings().rate_salt
    assert isinstance(salt, SecretStr)
    assert salt.get_secret_value() == RATE_SALT


def test_rate_salt_of_exactly_the_minimum_length(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RATE_SALT", "s" * HMAC_KEY_MIN_BYTES)
    assert Settings().rate_salt is not None


def test_rejects_a_rate_salt_one_byte_too_short(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RATE_SALT", "s" * (HMAC_KEY_MIN_BYTES - 1))
    with pytest.raises(ValidationError, match="rate_salt"):
        Settings()


def test_rejects_an_empty_rate_salt(monkeypatch: pytest.MonkeyPatch) -> None:
    # Not "unset": RATE_SALT= in a .env file is a mistake, the same as
    # TUNNEL_HMAC_KEY=. compose's ${RATE_SALT:?...} refuses it too.
    monkeypatch.setenv("RATE_SALT", "")
    with pytest.raises(ValidationError, match="rate_salt"):
        Settings()


def test_rate_salt_length_counts_bytes_not_characters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # "é" is 2 bytes in UTF-8: 16 characters are 32 bytes, which is enough.
    monkeypatch.setenv("RATE_SALT", "é" * (HMAC_KEY_MIN_BYTES // 2))
    assert Settings().rate_salt is not None


def test_the_error_does_not_show_the_rate_salt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RATE_SALT", SHORT_RATE_SALT)
    with pytest.raises(ValidationError) as caught:
        Settings()
    assert SHORT_RATE_SALT not in str(caught.value)
    assert SHORT_RATE_SALT not in repr(caught.value)


def test_repr_and_str_hide_the_rate_salt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RATE_SALT", RATE_SALT)
    settings = Settings()
    assert RATE_SALT not in repr(settings)
    assert RATE_SALT not in str(settings)


def test_rate_salt_and_hmac_key_are_separate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Option B of ADR 0027 (derive the salt from TUNNEL_HMAC_KEY) was not taken:
    # setting one of them never sets the other.
    monkeypatch.setenv("RATE_SALT", RATE_SALT)
    assert Settings().tunnel_hmac_key is None
    monkeypatch.delenv("RATE_SALT")
    monkeypatch.setenv("TUNNEL_HMAC_KEY", LONG_KEY)
    assert Settings().rate_salt is None


# --- API_INSTANCE_COUNT (Phase 8, item 3c) ----------------------------------------
#
# cobalt: instanceCount: (env.API_INSTANCE_COUNT && parseInt(env.API_INSTANCE_COUNT))
# || 1 (core/env.js line 113), so "0" and "abc" silently become 1. Above 1 it needs
# Redis (env.js lines 146-147: "API_REDIS_URL is required when API_INSTANCE_COUNT
# is >= 2"). cobalt's primary process sends both salts to its workers; ours can't,
# so we also need TUNNEL_HMAC_KEY and RATE_SALT, or each worker would make its own
# random key and salt (ADR 0028).
SHARED_STATE = {
    "API_REDIS_URL": "redis://redis:6379/0",
    "TUNNEL_HMAC_KEY": LONG_KEY,
    "RATE_SALT": RATE_SALT,
}


def _share_state(
    monkeypatch: pytest.MonkeyPatch, *, leave_out: tuple[str, ...] = ()
) -> None:
    for name, value in SHARED_STATE.items():
        if name not in leave_out:
            monkeypatch.setenv(name, value)


def _needs_message(error: ValidationError) -> str:
    # A model validator's ValueError becomes one error with pydantic's prefix.
    [detail] = error.errors()
    return str(detail["msg"]).removeprefix("Value error, ")


def test_one_instance_by_default() -> None:
    assert Settings().api_instance_count == API_INSTANCE_COUNT == 1


def test_one_instance_needs_nothing_shared() -> None:
    # Today's single process: no Redis, no key, no salt is still fine.
    settings = Settings()
    assert settings.api_redis_url is None
    assert settings.api_instance_count == 1


def test_an_explicit_one_needs_nothing_shared(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_INSTANCE_COUNT", "1")
    assert Settings().api_instance_count == 1


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        pytest.param("2", 2, id="two"),
        pytest.param("8", 8, id="eight"),
        pytest.param(" 3 ", 3, id="spaces around"),
    ],
)
def test_reads_the_instance_count(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: int
) -> None:
    _share_state(monkeypatch)
    monkeypatch.setenv("API_INSTANCE_COUNT", raw)
    assert Settings().api_instance_count == expected


def test_the_instance_count_is_an_int_not_a_string(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # uvicorn.run(workers=...) compares it with 1; "2" > 1 is a TypeError.
    _share_state(monkeypatch)
    monkeypatch.setenv("API_INSTANCE_COUNT", "2")
    assert type(Settings().api_instance_count) is int


# Each one stops the startup; cobalt would quietly run one instance.
@pytest.mark.parametrize(
    "raw",
    [
        pytest.param("0", id="zero"),
        pytest.param("-1", id="negative"),
        pytest.param("abc", id="not a number"),
        pytest.param("1.5", id="not an int"),
        pytest.param("", id="empty"),
    ],
)
def test_rejects_a_bad_instance_count(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    _share_state(monkeypatch)
    monkeypatch.setenv("API_INSTANCE_COUNT", raw)
    with pytest.raises(ValidationError, match="api_instance_count"):
        Settings()


# (variables left out, the names the message lists, in this order)
MISSING_SHARED_CASES = [
    pytest.param(
        ("API_REDIS_URL", "TUNNEL_HMAC_KEY", "RATE_SALT"),
        "API_REDIS_URL, TUNNEL_HMAC_KEY, RATE_SALT",
        id="nothing shared",
    ),
    pytest.param(("API_REDIS_URL",), "API_REDIS_URL", id="no redis (cobalt's rule)"),
    pytest.param(("TUNNEL_HMAC_KEY",), "TUNNEL_HMAC_KEY", id="no hmac key"),
    pytest.param(("RATE_SALT",), "RATE_SALT", id="no rate salt"),
    pytest.param(
        ("TUNNEL_HMAC_KEY", "RATE_SALT"),
        "TUNNEL_HMAC_KEY, RATE_SALT",
        id="redis only",
    ),
    pytest.param(
        ("API_REDIS_URL", "RATE_SALT"),
        "API_REDIS_URL, RATE_SALT",
        id="hmac key only",
    ),
]


@pytest.mark.parametrize(("leave_out", "names"), MISSING_SHARED_CASES)
def test_several_instances_need_shared_state(
    monkeypatch: pytest.MonkeyPatch, leave_out: tuple[str, ...], names: str
) -> None:
    _share_state(monkeypatch, leave_out=leave_out)
    monkeypatch.setenv("API_INSTANCE_COUNT", "2")
    with pytest.raises(ValidationError) as caught:
        Settings()
    assert _needs_message(caught.value) == f"API_INSTANCE_COUNT above 1 needs {names}"


def test_several_instances_with_everything_shared(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _share_state(monkeypatch)
    monkeypatch.setenv("API_INSTANCE_COUNT", "4")
    settings = Settings()
    assert settings.api_instance_count == 4
    assert settings.api_redis_url is not None
    assert settings.tunnel_hmac_key is not None
    assert settings.rate_salt is not None


def test_an_empty_redis_url_counts_as_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    # `API_REDIS_URL=` is "off" (_empty_is_unset), so it can't share anything.
    _share_state(monkeypatch)
    monkeypatch.setenv("API_REDIS_URL", "")
    monkeypatch.setenv("API_INSTANCE_COUNT", "2")
    with pytest.raises(ValidationError) as caught:
        Settings()
    assert (
        _needs_message(caught.value) == "API_INSTANCE_COUNT above 1 needs API_REDIS_URL"
    )


def test_sessions_are_not_required_for_several_instances(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # JWT_SECRET is already required whenever sessions are on
    # (_session_all_or_nothing), so this validator doesn't ask for it.
    _share_state(monkeypatch)
    monkeypatch.setenv("API_INSTANCE_COUNT", "2")
    assert Settings().session is None


def test_the_shared_state_error_does_not_show_the_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The two values that are set must not reach the startup log.
    monkeypatch.setenv("API_REDIS_URL", f"redis://:{REDIS_PASSWORD}@redis:6379/0")
    monkeypatch.setenv("TUNNEL_HMAC_KEY", LONG_KEY)
    monkeypatch.setenv("API_INSTANCE_COUNT", "2")
    with pytest.raises(ValidationError) as caught:
        Settings()
    for secret in (REDIS_PASSWORD, LONG_KEY):
        assert secret not in str(caught.value)
        assert secret not in repr(caught.value)


# --- API_KEY_URL and API_AUTH_REQUIRED (Phase 7, item 3c-1) ---------------------
#
# cobalt: core/env.js lines 110-111.
#   apiKeyURL: env.API_KEY_URL && new URL(env.API_KEY_URL),
#   authRequired: env.API_AUTH_REQUIRED === '1',


def test_api_keys_are_off_by_default() -> None:
    settings = Settings()
    assert settings.api_key_url is None
    assert settings.api_auth_required is False


# (raw value). The key file can live on disk (file://) or on a web server.
API_KEY_URL_CASES = [
    pytest.param("file:///etc/cobalt/keys.json", id="file"),
    pytest.param("file:///srv/my%20keys.json", id="file with an escaped space"),
    pytest.param("https://keys.example.com/keys.json", id="https"),
    pytest.param("http://keys.internal:8080/keys.json", id="http with a port"),
]


@pytest.mark.parametrize("raw", API_KEY_URL_CASES)
def test_reads_the_key_url(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("API_KEY_URL", raw)
    assert str(Settings().api_key_url) == raw


@pytest.mark.parametrize(
    "raw",
    [
        # AnyUrl alone accepts any scheme; the field validator narrows it.
        pytest.param("ftp://keys.example.com/keys.json", id="ftp"),
        pytest.param("redis://localhost:6379/0", id="redis"),
        # new URL() in cobalt throws on these too.
        pytest.param("/etc/cobalt/keys.json", id="a bare path"),
        pytest.param("keys.json", id="a bare file name"),
        pytest.param("", id="empty"),
    ],
)
def test_rejects_a_bad_key_url(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("API_KEY_URL", raw)
    with pytest.raises(ValidationError, match="api_key_url"):
        Settings()


def test_a_bad_scheme_names_the_allowed_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_KEY_URL", "ftp://keys.example.com/keys.json")
    with pytest.raises(ValidationError, match=r"file://, http:// or https://"):
        Settings()


# (raw value, parsed value). cobalt only accepts "1"; pydantic's bool also reads
# the usual spellings (a small deviation, see the 3c spec).
AUTH_REQUIRED_CASES = [
    pytest.param("1", True, id="1"),
    pytest.param("true", True, id="true"),
    pytest.param("0", False, id="0"),
    pytest.param("false", False, id="false"),
]


@pytest.mark.parametrize(("raw", "expected"), AUTH_REQUIRED_CASES)
def test_reads_auth_required(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: bool
) -> None:
    monkeypatch.setenv("API_KEY_URL", "file:///etc/cobalt/keys.json")
    monkeypatch.setenv("API_AUTH_REQUIRED", raw)
    assert Settings().api_auth_required is expected


@pytest.mark.parametrize("raw", ["maybe", "2", ""])
def test_rejects_a_bad_auth_required(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    # cobalt reads every one of these as "not required" without a word.
    monkeypatch.setenv("API_KEY_URL", "file:///etc/cobalt/keys.json")
    monkeypatch.setenv("API_AUTH_REQUIRED", raw)
    with pytest.raises(ValidationError, match="api_auth_required"):
        Settings()


def test_auth_required_without_a_key_url_stops_the_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # cobalt ignores API_AUTH_REQUIRED when API_KEY_URL is missing
    # (core/api.js:136, `if (!env.apiKeyURL) return next()`), so the operator
    # believes the API is locked while it is open. The model validator refuses.
    monkeypatch.setenv("API_AUTH_REQUIRED", "1")
    with pytest.raises(ValidationError, match="API_AUTH_REQUIRED needs API_KEY_URL"):
        Settings()


def test_auth_not_required_without_a_key_url_is_fine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("API_AUTH_REQUIRED", "0")
    assert Settings().api_auth_required is False


def test_a_key_url_without_auth_required_is_fine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Keys are optional: a request without a key still gets the normal limits (3d).
    monkeypatch.setenv("API_KEY_URL", "https://keys.example.com/keys.json")
    settings = Settings()
    assert settings.api_key_url is not None
    assert settings.api_auth_required is False


# --- the model is frozen ----------------------------------------------------------


def test_settings_cannot_be_changed_after_startup() -> None:
    settings = Settings()
    with pytest.raises(ValidationError):
        settings.tunnel_lifespan = 5


# --- lifespan and get_settings ----------------------------------------------------


def test_lifespan_stores_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TUNNEL_LIFESPAN", "300")
    with TestClient(app):
        assert isinstance(app.state.settings, Settings)
        assert app.state.settings.tunnel_lifespan == 300


def test_each_startup_reads_the_environment_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TUNNEL_LIFESPAN", "300")
    with TestClient(app):
        first = app.state.settings
    monkeypatch.setenv("TUNNEL_LIFESPAN", "600")
    with TestClient(app):
        second = app.state.settings
    assert (first.tunnel_lifespan, second.tunnel_lifespan) == (300, 600)


def test_a_bad_variable_stops_the_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    # Fail fast: the server never starts, so no request can see a bad value.
    monkeypatch.setenv("MAX_FFMPEG_PROCESSES", "abc")
    with pytest.raises(ValidationError, match="max_ffmpeg_processes"):
        with TestClient(app):
            pass


@pytest.mark.parametrize(
    ("proxy_variable", "message"),
    [
        ("HTTP_PROXY", "FREEBIND_CIDR.*outbound proxy"),
        ("https_proxy", "FREEBIND_CIDR.*outbound proxy"),
        ("ALL_PROXY", "FREEBIND_CIDR.*outbound proxy"),
        ("API_EXTERNAL_PROXY", "FREEBIND_CIDR.*outbound proxy"),
        (None, "FREEBIND_CIDR is unsupported"),
    ],
)
def test_configured_freebind_stops_startup(
    monkeypatch: pytest.MonkeyPatch, proxy_variable: str | None, message: str
) -> None:
    monkeypatch.delenv("REQUEST_METHOD", raising=False)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "API_EXTERNAL_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    monkeypatch.setenv("NO_PROXY", "localhost")
    if proxy_variable is not None:
        monkeypatch.setenv(proxy_variable, "http://proxy.example.com:8080")
    monkeypatch.setenv("FREEBIND_CIDR", "2001:db8:abcd::/64")
    with pytest.raises(ValidationError, match=message):
        with TestClient(app):
            pass


def test_empty_freebind_setting_allows_startup_with_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FREEBIND_CIDR", "")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example.com:8080")
    with TestClient(app):
        assert app.state.settings.freebind_cidr is None


# A separate app with the same lifespan, so test routes stay out of the real app.
probe_app = FastAPI(lifespan=lifespan)


@probe_app.get("/probe")
def _probe(settings: Annotated[Settings, Depends(get_settings)]) -> dict[str, int]:
    return {"id": id(settings)}


def test_dependency_returns_the_lifespan_settings() -> None:
    with TestClient(probe_app) as c:
        assert c.get("/probe").json()["id"] == id(probe_app.state.settings)


def test_dependency_returns_the_same_settings_every_time() -> None:
    # Built once in the lifespan, not once per request.
    with TestClient(probe_app) as c:
        assert c.get("/probe").json() == c.get("/probe").json()


@pytest.mark.parametrize(
    "state_value",
    [
        pytest.param(None, id="lifespan never ran"),
        pytest.param({"tunnel_lifespan": 90}, id="a dict, not Settings"),
    ],
)
def test_dependency_without_lifespan_fails_loudly(state_value: object | None) -> None:
    bare = FastAPI()  # no lifespan
    if state_value is not None:
        bare.state.settings = state_value
    bare.get("/probe")(_probe)
    with pytest.raises(RuntimeError, match="lifespan"):
        TestClient(bare).get("/probe")


# --- sessions: TURNSTILE_*, JWT_*, SESSION_RATELIMIT_* (Phase 7, item 4b) -----------
#
# cobalt: core/env.js lines 81-87 and 101-107, and validateEnvs line 139.
#   sessionRateLimitWindow: ... || 60,  sessionRateLimit: ... || 10,
#   turnstileSitekey: env.TURNSTILE_SITEKEY, turnstileSecret: env.TURNSTILE_SECRET,
#   jwtSecret: env.JWT_SECRET, jwtLifetime: env.JWT_EXPIRY || 120,
#   sessionEnabled: env.TURNSTILE_SITEKEY && env.TURNSTILE_SECRET && env.JWT_SECRET,
#
# Our deviations (ADR 0021, 4b): one or two of the three set stops the startup
# (cobalt silently stays off); JWT_EXPIRY is a number (cobalt's string makes
# `now + "120"` a string, so its tokens never expire); SESSION_RATELIMIT, cobalt's
# old name, is not read.

# Cloudflare's documented test keys: this sitekey and secret always pass.
SITEKEY = "1x00000000000000000000AA"
TURNSTILE_SECRET = "1x0000000000000000000000000000000AA"
JWT_SECRET = "0123456789abcdef-test-secret"  # 28 characters

SESSION_VARIABLES = {
    "TURNSTILE_SITEKEY": SITEKEY,
    "TURNSTILE_SECRET": TURNSTILE_SECRET,
    "JWT_SECRET": JWT_SECRET,
}


def _set_all(monkeypatch: pytest.MonkeyPatch, **overrides: str) -> None:
    for name, value in {**SESSION_VARIABLES, **overrides}.items():
        monkeypatch.setenv(name, value)


def test_sessions_are_off_by_default() -> None:
    settings = Settings()
    assert settings.turnstile_sitekey is None
    assert settings.turnstile_secret is None
    assert settings.jwt_secret is None
    assert settings.session is None


def test_session_defaults_come_from_the_constants() -> None:
    settings = Settings()
    assert settings.jwt_expiry == JWT_LIFETIME_SECONDS
    assert settings.session_ratelimit_window == SESSION_RATELIMIT_WINDOW_SECONDS
    assert settings.session_ratelimit_max == SESSION_RATELIMIT_MAX


def test_session_default_values() -> None:
    settings = Settings()
    assert (settings.jwt_expiry, settings.session_ratelimit_window) == (120, 60)
    assert settings.session_ratelimit_max == 10


# (variable, raw value, Settings attribute, expected value)
SESSION_READ_CASES = [
    pytest.param("JWT_EXPIRY", "300", "jwt_expiry", 300, id="jwt expiry"),
    pytest.param("JWT_EXPIRY", "1", "jwt_expiry", 1, id="smallest jwt expiry"),
    pytest.param(
        "SESSION_RATELIMIT_WINDOW",
        "30",
        "session_ratelimit_window",
        30,
        id="session window",
    ),
    pytest.param(
        "SESSION_RATELIMIT_MAX", "5", "session_ratelimit_max", 5, id="session max"
    ),
    # Each of the three is readable on its own as long as the others are set too,
    # so these rows set all three (see _set_all) and check one.
    pytest.param(
        "TURNSTILE_SITEKEY", SITEKEY, "turnstile_sitekey", SITEKEY, id="sitekey"
    ),
]


@pytest.mark.parametrize(
    ("variable", "raw", "attribute", "expected"), SESSION_READ_CASES
)
def test_reads_a_session_variable(
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
    raw: str,
    attribute: str,
    expected: object,
) -> None:
    _set_all(monkeypatch)
    monkeypatch.setenv(variable, raw)
    assert getattr(Settings(), attribute) == expected


def test_jwt_expiry_is_an_int_not_a_string(monkeypatch: pytest.MonkeyPatch) -> None:
    # cobalt's `env.JWT_EXPIRY || 120` keeps the string "300", and
    # `Math.floor(...) + "300"` joins the two as text.
    monkeypatch.setenv("JWT_EXPIRY", "300")
    assert type(Settings().jwt_expiry) is int


SESSION_BAD_NUMBER_CASES = [
    pytest.param(variable, raw, id=f"{variable}={raw!r}")
    for variable in ("JWT_EXPIRY", "SESSION_RATELIMIT_WINDOW", "SESSION_RATELIMIT_MAX")
    for raw in ("0", "-1", "abc", "1.5", "")
]


@pytest.mark.parametrize(("variable", "raw"), SESSION_BAD_NUMBER_CASES)
def test_rejects_a_session_number_that_is_not_a_positive_int(
    monkeypatch: pytest.MonkeyPatch, variable: str, raw: str
) -> None:
    monkeypatch.setenv(variable, raw)
    with pytest.raises(ValidationError, match=variable.lower()):
        Settings()


def test_the_old_session_ratelimit_name_is_ignored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # cobalt still reads SESSION_RATELIMIT "till next major due to an error in docs".
    monkeypatch.setenv("SESSION_RATELIMIT", "3")
    assert Settings().session_ratelimit_max == SESSION_RATELIMIT_MAX


# --- the three session variables together ---------------------------------------


def test_all_three_turn_sessions_on(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_all(monkeypatch, JWT_EXPIRY="300")
    assert Settings().session == SessionSettings(
        turnstile_sitekey=SITEKEY,
        turnstile_secret=TURNSTILE_SECRET,
        jwt_secret=JWT_SECRET.encode(),
        jwt_expiry=300,
    )


def test_session_unwraps_the_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    # The fields stay SecretStr; only SessionSettings holds the plain values,
    # as the types generate_token and verify_turnstile take.
    _set_all(monkeypatch)
    settings = Settings()
    assert isinstance(settings.turnstile_secret, SecretStr)
    assert isinstance(settings.jwt_secret, SecretStr)
    session = settings.session
    assert session is not None
    assert type(session.turnstile_secret) is str
    assert type(session.jwt_secret) is bytes


def test_jwt_secret_is_utf8_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    # Node's createHmac with a string secret uses UTF-8.
    _set_all(monkeypatch, JWT_SECRET="é" * JWT_SECRET_MIN_LENGTH)
    session = Settings().session
    assert session is not None
    assert session.jwt_secret == ("é" * JWT_SECRET_MIN_LENGTH).encode("utf-8")


def test_session_reads_the_current_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_all(monkeypatch)
    session = Settings().session
    assert session is not None
    assert session.jwt_expiry == JWT_LIFETIME_SECONDS


# Every way to set one or two of the three variables.
PARTIAL_CASES = [
    pytest.param(names, id=" + ".join(names))
    for names in (
        ("TURNSTILE_SITEKEY",),
        ("TURNSTILE_SECRET",),
        ("JWT_SECRET",),
        ("TURNSTILE_SITEKEY", "TURNSTILE_SECRET"),
        ("TURNSTILE_SITEKEY", "JWT_SECRET"),
        ("TURNSTILE_SECRET", "JWT_SECRET"),
    )
]


@pytest.mark.parametrize("names", PARTIAL_CASES)
def test_one_or_two_of_the_three_stop_the_startup(
    monkeypatch: pytest.MonkeyPatch, names: tuple[str, ...]
) -> None:
    for name in names:
        monkeypatch.setenv(name, SESSION_VARIABLES[name])
    with pytest.raises(ValidationError, match="must be set together"):
        Settings()


@pytest.mark.parametrize("name", list(SESSION_VARIABLES))
def test_an_empty_value_counts_as_unset(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    # `JWT_SECRET=` in a .env file: cobalt treats "" as false. Here it is None, so
    # with only this variable written the whole set is simply off.
    monkeypatch.setenv(name, "")
    settings = Settings()
    assert getattr(settings, name.lower()) is None
    assert settings.session is None


def test_all_three_empty_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in SESSION_VARIABLES:
        monkeypatch.setenv(name, "")
    assert Settings().session is None


@pytest.mark.parametrize("name", list(SESSION_VARIABLES))
def test_two_set_and_one_empty_stop_the_startup(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    _set_all(monkeypatch, **{name: ""})
    with pytest.raises(ValidationError, match="must be set together"):
        Settings()


def test_a_blank_value_is_not_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    # Only "" counts as unset; " " is a value (and a strange sitekey, but ours to
    # pass on, not to judge).
    _set_all(monkeypatch, TURNSTILE_SITEKEY=" ")
    assert Settings().turnstile_sitekey == " "


# --- JWT_SECRET length ----------------------------------------------------------


def test_jwt_secret_of_exactly_the_minimum_length(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_all(monkeypatch, JWT_SECRET="s" * JWT_SECRET_MIN_LENGTH)
    assert Settings().session is not None


def test_rejects_a_jwt_secret_one_character_too_short(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_all(monkeypatch, JWT_SECRET="s" * (JWT_SECRET_MIN_LENGTH - 1))
    with pytest.raises(ValidationError, match="16 characters"):
        Settings()


def test_jwt_secret_length_counts_characters_not_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 15 "é" are 30 bytes, but cobalt's .length counts 15: too short. This is the
    # opposite of TUNNEL_HMAC_KEY, which counts bytes.
    _set_all(monkeypatch, JWT_SECRET="é" * (JWT_SECRET_MIN_LENGTH - 1))
    with pytest.raises(ValidationError, match="jwt_secret"):
        Settings()


def test_a_short_jwt_secret_alone_is_still_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # cobalt checks the length only when sessions are on. Here a short secret is
    # a mistake on its own; its error is reported before the "set together" one.
    monkeypatch.setenv("JWT_SECRET", "short")
    with pytest.raises(ValidationError, match="jwt_secret"):
        Settings()


def test_the_error_does_not_show_the_jwt_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "fifteen-chars!!"  # one character too short
    _set_all(monkeypatch, JWT_SECRET=secret)
    with pytest.raises(ValidationError) as caught:
        Settings()
    assert secret not in str(caught.value)
    assert secret not in repr(caught.value)


def test_the_together_error_does_not_show_the_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TURNSTILE_SECRET", TURNSTILE_SECRET)
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    with pytest.raises(ValidationError) as caught:
        Settings()
    for secret in (TURNSTILE_SECRET, JWT_SECRET):
        assert secret not in str(caught.value)
        assert secret not in repr(caught.value)


# --- secrets stay out of repr ---------------------------------------------------


def test_settings_repr_hides_the_session_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_all(monkeypatch)
    settings = Settings()
    for secret in (TURNSTILE_SECRET, JWT_SECRET):
        assert secret not in repr(settings)
        assert secret not in str(settings)


def test_session_settings_repr_hides_the_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # field(repr=False): the dataclass repr leaves the two fields out. The sitekey
    # is public (GET / will show it), so it may appear.
    _set_all(monkeypatch)
    session = Settings().session
    assert session is not None
    text = repr(session)
    assert TURNSTILE_SECRET not in text
    assert JWT_SECRET not in text
    assert repr(JWT_SECRET.encode()) not in text
    assert SITEKEY in text


def test_session_settings_is_frozen() -> None:
    session = SessionSettings(
        turnstile_sitekey=SITEKEY,
        turnstile_secret=TURNSTILE_SECRET,
        jwt_secret=JWT_SECRET.encode(),
        jwt_expiry=120,
    )
    with pytest.raises(FrozenInstanceError):
        session.jwt_expiry = 5  # type: ignore[misc]


def test_a_partial_session_stops_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    with pytest.raises(ValidationError, match="must be set together"):
        with TestClient(app):
            pass


# --- COOKIE_PATH (Phase 11, item 3) ---


def test_cookie_path_is_off_by_default_and_empty_means_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert Settings().cookie_path is None
    monkeypatch.setenv("COOKIE_PATH", "")
    assert Settings().cookie_path is None


def test_cookie_path_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COOKIE_PATH", "/data/cookies.json")
    assert str(Settings().cookie_path) == "/data/cookies.json"
