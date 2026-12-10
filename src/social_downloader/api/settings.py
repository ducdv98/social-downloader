from typing import Annotated, Self

from pydantic import (
    AnyUrl,
    HttpUrl,
    PositiveInt,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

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


class Settings(BaseSettings):
    model_config = SettingsConfigDict(frozen=True, hide_input_in_errors=True)

    api_url: HttpUrl | None = None
    disabled_services: Annotated[frozenset[str], NoDecode] = frozenset()
    tunnel_lifespan: PositiveInt = TUNNEL_LIFESPAN_SECONDS
    max_ffmpeg_processes: PositiveInt = MAX_FFMPEG_PROCESSES
    ffmpeg_binary: Annotated[str, StringConstraints(min_length=1)] = FFMPEG_BINARY
    tunnel_hmac_key: SecretStr | None = None

    ratelimit_window: PositiveInt = RATELIMIT_WINDOW_SECONDS
    ratelimit_max: PositiveInt = RATELIMIT_MAX
    tunnel_ratelimit_window: PositiveInt = TUNNEL_RATELIMIT_WINDOW_SECONDS
    tunnel_ratelimit_max: PositiveInt = TUNNEL_RATELIMIT_MAX

    api_key_url: AnyUrl | None = None  # env: API_KEY_URL
    api_auth_required: bool = False  # env: API_AUTH_REQUIRED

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

    @field_validator("tunnel_hmac_key", mode="after")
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
