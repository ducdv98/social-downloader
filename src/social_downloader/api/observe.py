"""What the request path reports to the metrics (ADR 0043).

The counters live in `infra/metrics.py`. This module keeps every label value inside a
known set, so a bug or an attacker can't create a time series per URL.
"""

from typing import Final

from social_downloader.api.errors import ApiErrorCode
from social_downloader.domain.apikey import AuthErrorCode
from social_downloader.domain.errors import ErrorCode
from social_downloader.domain.session import SessionErrorCode
from social_downloader.domain.url import SERVICES
from social_downloader.infra import metrics

UNKNOWN: Final = "unknown"
OTHER: Final = "other"
ERROR_PREFIX: Final = "error.api."

_SERVICE_KEYS: Final = frozenset(SERVICES)
_ERROR_CODES: Final = frozenset(
    code.value
    for enum in (ErrorCode, ApiErrorCode, AuthErrorCode, SessionErrorCode)
    for code in enum
)
_PROCESSING: Final = frozenset({"proxy", "merge", "remux", "mute", "audio", "gif"})
_TUNNEL_STAGES: Final = frozenset({"probe", "rejected"})
_RULES: Final = frozenset({"api", "tunnel", "session"})
_OUTCOMES: Final = frozenset(
    {"redirect", "tunnel", "picker", "local-processing", "error"}
)


def _service(value: str | None) -> str:
    return value if value in _SERVICE_KEYS else UNKNOWN


def answer(service: str | None, status: str, error_code: str | None = None) -> None:
    """One answer of `POST /`; `error_code` is the full `error.api.` code."""
    label = _service(service)
    metrics.REQUESTS.labels(label, status if status in _OUTCOMES else OTHER).inc()
    if status == "error":
        code = (error_code or "").removeprefix(ERROR_PREFIX)
        metrics.ERRORS.labels(label, code if code in _ERROR_CODES else OTHER).inc()


def rate_limited(rule: str) -> None:
    metrics.RATE_LIMIT_HITS.labels(rule if rule in _RULES else OTHER).inc()


def tunnel_created(processing: str) -> None:
    metrics.TUNNELS_CREATED.labels(
        processing if processing in _PROCESSING else OTHER
    ).inc()


def tunnel_answered(processing: str, status: int) -> None:
    known = processing in _PROCESSING or processing in _TUNNEL_STAGES
    metrics.TUNNEL_ANSWERS.labels(processing if known else OTHER, str(status)).inc()
