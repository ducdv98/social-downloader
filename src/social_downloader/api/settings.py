import re
import sys
from dataclasses import dataclass, field
from os import environ
from pathlib import Path
from typing import Annotated, Final, Literal, Self
from urllib.request import getproxies

from pydantic import (
    AnyUrl,
    Field,
    HttpUrl,
    PositiveInt,
    RedisDsn,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from social_downloader.domain.duration import DEFAULT_DURATION_LIMIT_SECONDS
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

API_PORT: Final = 9000
API_LISTEN_ADDRESS: Final = "0.0.0.0"
API_INSTANCE_COUNT: Final = 1
_PLATFORM: Final = sys.platform


@dataclass(frozen=True)
class SessionSettings:
    turnstile_sitekey: str
    turnstile_secret: str = field(repr=False)
    jwt_secret: bytes = field(repr=False)
    jwt_expiry: int


class Settings(BaseSettings):
    model_config = SettingsConfigDict(frozen=True, hide_input_in_errors=True)

    api_port: Annotated[int, Field(ge=1, le=65535)] = API_PORT  # env: API_PORT
    api_instance_count: PositiveInt = API_INSTANCE_COUNT
    api_listen_address: Annotated[str, StringConstraints(min_length=1)] = (
        API_LISTEN_ADDRESS  # env: API_LISTEN_ADDRESS
    )

    api_url: HttpUrl | None = None
    cors_wildcard: bool = True  # env: CORS_WILDCARD
    cors_url: HttpUrl | None = None  # env: CORS_URL
    disabled_services: Annotated[frozenset[str], NoDecode] = frozenset()
    cookie_path: Path | None = None  # env: COOKIE_PATH
    duration_limit: int = DEFAULT_DURATION_LIMIT_SECONDS  # env: DURATION_LIMIT
    force_local_processing: Literal["never", "session", "always"] = "never"
    enable_deprecated_youtube_hls: Literal["never", "key", "always"] = "never"
    youtube_allow_better_audio: bool = True
    processing_priority: int | None = None
    freebind_cidr: str | None = None  # env: FREEBIND_CIDR
    tunnel_lifespan: PositiveInt = TUNNEL_LIFESPAN_SECONDS
    allow_loopback_media: bool = False  # env: ALLOW_LOOPBACK_MEDIA
    max_ffmpeg_processes: PositiveInt = MAX_FFMPEG_PROCESSES
    ffmpeg_binary: Annotated[str, StringConstraints(min_length=1)] = FFMPEG_BINARY
    rate_salt: SecretStr | None = None
    tunnel_hmac_key: SecretStr | None = None
    metrics_token: SecretStr | None = None  # env: METRICS_TOKEN
    api_redis_url: Annotated[RedisDsn | None, Field(repr=False)] = (
        None  # env: API_REDIS_URL
    )

    ratelimit_window: PositiveInt = RATELIMIT_WINDOW_SECONDS
    ratelimit_max: PositiveInt = RATELIMIT_MAX
    tunnel_ratelimit_window: PositiveInt = TUNNEL_RATELIMIT_WINDOW_SECONDS
    tunnel_ratelimit_max: PositiveInt = TUNNEL_RATELIMIT_MAX

    api_key_url: AnyUrl | None = None  # env: API_KEY_URL
    api_auth_required: bool = False  # env: API_AUTH_REQUIRED

    turnstile_sitekey: str | None = None  # env: TURNSTILE_SITEKEY
    turnstile_secret: SecretStr | None = None  # env: TURNSTILE_SECRET
    jwt_secret: SecretStr | None = None  # env: JWT_SECRET
    jwt_expiry: PositiveInt = JWT_LIFETIME_SECONDS  # env: JWT_EXPIRY
    session_ratelimit_window: PositiveInt = SESSION_RATELIMIT_WINDOW_SECONDS
    session_ratelimit_max: PositiveInt = SESSION_RATELIMIT_MAX

    @field_validator("force_local_processing", mode="before")
    @classmethod
    def _force_local_processing_mode(cls, value: object) -> object:
        if value == "":
            return "never"
        if value not in ("never", "session", "always"):
            raise ValueError("Invalid FORCE_LOCAL_PROCESSING")
        return value

    @field_validator("enable_deprecated_youtube_hls", mode="before")
    @classmethod
    def _youtube_hls_mode(cls, value: object) -> object:
        if value == "":
            return "never"
        if value not in ("never", "key", "always"):
            raise ValueError("Invalid ENABLE_DEPRECATED_YOUTUBE_HLS")
        return value

    @field_validator("youtube_allow_better_audio", mode="before")
    @classmethod
    def _youtube_better_audio_switch(cls, value: object) -> object:
        return value != "0" if isinstance(value, str) else value

    @field_validator("processing_priority", mode="before")
    @classmethod
    def _parse_processing_priority(cls, value: object) -> int | None:
        if _PLATFORM == "win32" or value is None:
            return None
        # cobalt uses parseInt(): accept the leading integer, including hex.
        raw = str(value).lstrip()
        sign = -1 if raw.startswith("-") else 1
        if raw.startswith(("+", "-")):
            raw = raw[1:]
        if raw.lower().startswith("0x"):
            digits = re.match(r"[0-9a-fA-F]+", raw[2:])
            base = 16
        else:
            digits = re.match(r"[0-9]+", raw)
            base = 10
        if digits is None:
            return None
        try:
            return sign * int(digits[0], base)
        except ValueError:
            return None  # Python limits the length of decimal integer strings.

    @model_validator(mode="after")
    def _reject_freebind(self) -> Self:
        if self.freebind_cidr is None:
            return self
        proxies = getproxies()  # HTTPX uses the same source for proxy addresses.
        if environ.get("API_EXTERNAL_PROXY") or any(
            proxies.get(scheme) for scheme in ("http", "https", "all")
        ):
            raise ValueError("FREEBIND_CIDR cannot be used with an outbound proxy")
        raise ValueError("FREEBIND_CIDR is unsupported. Unset it to start the API.")

    @field_validator("duration_limit", mode="before")
    @classmethod
    def _duration_or_default(cls, value: object) -> object:
        # cobalt: `parseInt(env.DURATION_LIMIT) || 10800`: anything that is not a
        # positive whole number (we also drop negatives) falls back to the default.
        try:
            seconds = int(str(value).strip())
        except ValueError:
            return DEFAULT_DURATION_LIMIT_SECONDS
        return seconds if seconds > 0 else DEFAULT_DURATION_LIMIT_SECONDS

    @field_validator("disabled_services", mode="before")
    @classmethod
    def _split_service(cls, value: object) -> object:
        if isinstance(value, str):
            return frozenset(s.strip() for s in value.split(",") if s.strip())
        return value

    @field_validator("disabled_services", mode="after")
    @classmethod
    def _known_services(cls, value: frozenset[str]) -> frozenset[str]:
        unknown = value - frozenset(SERVICES)
        if unknown:
            raise ValueError(f"unknown services: {sorted(unknown)}")
        return value

    @field_validator("tunnel_hmac_key", "rate_salt", "metrics_token", mode="after")
    @classmethod
    def _long_enough(cls, value: SecretStr | None) -> SecretStr | None:
        if (
            value is not None
            and len(value.get_secret_value().encode()) < HMAC_KEY_MIN_BYTES
        ):
            raise ValueError(f"must be at least {HMAC_KEY_MIN_BYTES} bytes")
        return value

    @property
    def enabled_services(self) -> frozenset[str]:
        return frozenset(SERVICES) - self.disabled_services

    @field_validator("api_key_url", mode="after")
    @classmethod
    def _file_or_http(cls, value: AnyUrl | None) -> AnyUrl | None:
        if value is not None and value.scheme not in ("file", "http", "https"):
            raise ValueError("must be a file://, http:// or https:// URL")
        return value

    @model_validator(mode="after")
    def _auth_need_keys(self) -> Self:
        if self.api_auth_required and self.api_key_url is None:
            raise ValueError("API_AUTH_REQUIRED needs API_KEY_URL")
        return self

    @field_validator("cors_url", mode="after")
    @classmethod
    def _origin_only(cls, value: HttpUrl | None) -> HttpUrl | None:
        if value is None:
            return None
        if (
            value.path != "/"
            or value.query is not None
            or value.fragment is not None
            or value.username is not None
            or value.password is not None
        ):
            raise ValueError("must be an origin: scheme, host and optional port")
        return value

    @model_validator(mode="after")
    def _cors_url_needs_wildcard_off(self) -> Self:
        if self.cors_wildcard and self.cors_url is not None:
            raise ValueError("CORS_URL needs CORS_WILDCARD=0")
        return self

    @property
    def cors_origin(self) -> str | None:
        if self.cors_url is None:
            return None
        return str(self.cors_url).removesuffix("/")

    @field_validator(
        "turnstile_sitekey",
        "turnstile_secret",
        "jwt_secret",
        "cors_url",
        "api_redis_url",
        "cookie_path",
        "freebind_cidr",
        mode="before",
    )
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        # cobalt treats "" as unset (JS falsy), e.g. `JWT_SECRET=` in a .env file.
        return None if value == "" else value

    @field_validator("jwt_secret", mode="after")
    @classmethod
    def _jwt_secret_long_enough(cls, value: SecretStr | None) -> SecretStr | None:
        # Characters, like cobalt's `env.jwtSecret.length < 16` (env.js:139).
        if value is not None and len(value.get_secret_value()) < JWT_SECRET_MIN_LENGTH:
            raise ValueError(f"must be at least {JWT_SECRET_MIN_LENGTH} characters")
        return value

    @model_validator(mode="after")
    def _session_all_or_nothing(self) -> Self:
        # cobalt silently stays off when only some are set; we stop (ADR 0021).
        present = [
            value is not None
            for value in (
                self.turnstile_sitekey,
                self.turnstile_secret,
                self.jwt_secret,
            )
        ]
        if any(present) and not all(present):
            raise ValueError(
                "TURNSTILE_SITEKEY, TURNSTILE_SECRET and JWT_SECRET"
                " must be set together"
            )
        return self

    @model_validator(mode="after")
    def _instances_share_state(self) -> Self:
        if self.api_instance_count == 1:
            return self
        missings = [
            key
            for key, value in (
                ("API_REDIS_URL", self.api_redis_url),
                ("TUNNEL_HMAC_KEY", self.tunnel_hmac_key),
                ("RATE_SALT", self.rate_salt),
            )
            if value is None
        ]

        if missings:
            raise ValueError(f"API_INSTANCE_COUNT above 1 needs {', '.join(missings)}")
        return self

    @property
    def session(self) -> SessionSettings | None:
        if (
            self.turnstile_sitekey is None
            or self.turnstile_secret is None
            or self.jwt_secret is None
        ):
            return None
        return SessionSettings(
            turnstile_sitekey=self.turnstile_sitekey,
            turnstile_secret=self.turnstile_secret.get_secret_value(),
            jwt_secret=self.jwt_secret.get_secret_value().encode(),
            jwt_expiry=self.jwt_expiry,
        )
