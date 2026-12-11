from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any

from social_downloader.api.schemas import ErrorContext, ErrorInfo, ErrorResponse
from social_downloader.domain.apikey import AuthErrorCode
from social_downloader.domain.errors import ErrorCode
from social_downloader.domain.session import SessionErrorCode

_PREFIX = "error.api."


class ApiErrorCode(StrEnum):
    LINK_MISSING = "link.missing"
    INVALID_BODY = "invalid_body"
    GENERIC = "generic"
    CRITICAL_CORE = "fetch.critical.core"
    HEADER_ACCEPT = "header.accept"
    HEADER_CONTENT_TYPE = "header.content_type"
    TUNNEL_UNSUPPORTED = "service.tunnel_unsupported"
    RATE_EXCEEDED = "rate_exceeded"
    AUTH_NOT_CONFIGURED = "auth.not_configured"
    TURNSTILE_MISSING = "auth.turnstile.missing"
    TURNSTILE_INVALID = "auth.turnstile.invalid"


def error_response(
    code: ApiErrorCode | ErrorCode | AuthErrorCode | SessionErrorCode,
    context: Mapping[str, str] | None = None,
) -> tuple[int, ErrorResponse]:
    response_code = f"{_PREFIX}{code}"
    response_context: ErrorContext | None = None
    if context is not None and len(context) > 0:
        response_context = ErrorContext.model_validate(dict(context))
    return 400, ErrorResponse(
        status="error", error=ErrorInfo(code=response_code, context=response_context)
    )


def critical_response(
    code: ApiErrorCode = ApiErrorCode.CRITICAL_CORE,
) -> tuple[int, ErrorResponse]:
    return 500, ErrorResponse(
        status="error", error=ErrorInfo(code=f"{_PREFIX}{code}"), critical=True
    )


def from_validation_error(
    errors: Sequence[Mapping[str, Any]],
) -> tuple[int, ErrorResponse]:
    for error in errors:
        if error["loc"] == ("body", "url") and (
            error["type"] == "missing" or not error["input"]
        ):
            return error_response(ApiErrorCode.LINK_MISSING)
        if error["loc"] == ("body",) and error["type"] == "missing":
            return error_response(ApiErrorCode.LINK_MISSING)
    return error_response(ApiErrorCode.INVALID_BODY)


def rate_exceeded_response(window_seconds: int) -> tuple[int, ErrorResponse]:
    return (
        429,
        ErrorResponse(
            error=ErrorInfo(
                code=f"{_PREFIX}{ApiErrorCode.RATE_EXCEEDED}",
                context=ErrorContext(limit=window_seconds),
            )
        ),
    )
