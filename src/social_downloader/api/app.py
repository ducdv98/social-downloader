import re
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from social_downloader.api.errors import (
    ApiErrorCode,
    error_response,
    from_validation_error,
)
from social_downloader.api.schemas import (
    ApiRequest,
    RedirectResponse,
    ResponseModel,
)
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.url import extract, normalize_url

_JSON_MEDIA_TYPE = re.compile(r"application/json(; charset=utf-8)?")


def _json(status: int, body: ResponseModel) -> JSONResponse:
    return JSONResponse(
        status_code=status, content=body.model_dump(mode="json", exclude_none=True)
    )


app = FastAPI()


@app.middleware("http")
async def _check_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    if not (request.method == "POST" and request.url.path == "/"):
        return await call_next(request)

    accept_header = request.headers.get("accept", "")
    content_type_header = request.headers.get("content-type", "")

    if not _JSON_MEDIA_TYPE.fullmatch(accept_header):
        return _json(*error_response(ApiErrorCode.HEADER_ACCEPT))

    if not _JSON_MEDIA_TYPE.fullmatch(content_type_header):
        return _json(*error_response(ApiErrorCode.HEADER_CONTENT_TYPE))

    return await call_next(request)


@app.exception_handler(RequestValidationError)
async def _exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    return _json(*from_validation_error(exc.errors()))


@app.exception_handler(Exception)
async def _generic_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    return _json(*error_response(ApiErrorCode.GENERIC))


@app.post("/")
async def process(request: ApiRequest) -> JSONResponse:
    try:
        normalized_url = normalize_url(request.url)
        extracted_result = extract(normalized_url)

        if isinstance(extracted_result, ExtractError):
            return _json(
                *error_response(extracted_result.code, extracted_result.context)
            )
        else:
            return _json(
                200,
                RedirectResponse(url=normalized_url, filename=extracted_result.service),
            )
    except ValueError:
        return _json(*error_response(ErrorCode.LINK_INVALID))
