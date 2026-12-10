"""Settings from environment variables (Phase 7, item 1).

cobalt reads its variables in api/src/core/env.js (`loadEnvs`, lines 41-137). Its
numbers use `(env.X && parseInt(env.X)) || default`, so "abc" and "0" both fall
back to the default without a word. We stop the server instead (fail fast): a
bad value raises pydantic's ValidationError when Settings() is built.

tests/conftest.py clears every settings variable before each test, and
monkeypatch.setenv puts one back for the length of a test.
"""

from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from social_downloader.api.app import app, get_settings, lifespan
from social_downloader.api.settings import Settings
from social_downloader.domain.ratelimit import (
    RATELIMIT_MAX,
    RATELIMIT_WINDOW_SECONDS,
    TUNNEL_RATELIMIT_MAX,
    TUNNEL_RATELIMIT_WINDOW_SECONDS,
)
from social_downloader.domain.url import SERVICES
from social_downloader.infra.crypto import HMAC_KEY_MIN_BYTES
from social_downloader.infra.ffmpeg import FFMPEG_BINARY, MAX_FFMPEG_PROCESSES
from social_downloader.services.tunnel import TUNNEL_LIFESPAN_SECONDS

# --- defaults ---------------------------------------------------------------------


def test_defaults_come_from_the_existing_constants() -> None:
    settings = Settings()
    assert settings.api_url is None
    assert settings.disabled_services == frozenset()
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
    pytest.param("tiktok,instagram", "instagram", id="not ported yet"),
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
