import re
import time
from collections.abc import Awaitable, Callable
from importlib import metadata
from typing import Annotated

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from social_downloader.api.errors import (
    ApiErrorCode,
    error_response,
    from_validation_error,
)
from social_downloader.api.schemas import (
    ApiRequest,
    CobaltInfo,
    GitInfo,
    InstanceInfoResponse,
    RedirectResponse,
    ResponseModel,
)
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.url import SERVICES, Extracted, extract, normalize_url

_JSON_MEDIA_TYPE = re.compile(r"application/json(; charset=utf-8)?")
_MAX_BODY_BYTES = 1024
type Resolver = Callable[[str, Extracted], tuple[int, ResponseModel]]


def _json(status: int, body: ResponseModel) -> JSONResponse:
    return JSONResponse(
        status_code=status, content=body.model_dump(mode="json", exclude_none=True)
    )


def stub_resolver(url: str, extracted: Extracted) -> tuple[int, ResponseModel]:
    return 200, RedirectResponse(url=url, filename=extracted.service)


def get_resolver() -> Resolver:
    return stub_resolver


_INSTANCE_INFO = InstanceInfoResponse(
    cobalt=CobaltInfo(
        version=metadata.version("social-downloader"),
        url="",
        start_time=str(time.time_ns() // 1_000_000),
        services=list(SERVICES),
    ),
    git=GitInfo(),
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
    content_length_header = request.headers.get("content-length", "")

    if not _JSON_MEDIA_TYPE.fullmatch(accept_header):
        return _json(*error_response(ApiErrorCode.HEADER_ACCEPT))

    if not _JSON_MEDIA_TYPE.fullmatch(content_type_header):
        return _json(*error_response(ApiErrorCode.HEADER_CONTENT_TYPE))

    if content_length_header and int(content_length_header) > _MAX_BODY_BYTES:
        return _json(*error_response(ApiErrorCode.INVALID_BODY))

    body = await request.body()
    if len(body) > _MAX_BODY_BYTES:
        return _json(*error_response(ApiErrorCode.INVALID_BODY))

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
async def process(
    request: ApiRequest, resolver: Annotated[Resolver, Depends(get_resolver)]
) -> JSONResponse:
    try:
        normalized_url = normalize_url(request.url)
        extracted_result = extract(normalized_url)

        if isinstance(extracted_result, ExtractError):
            return _json(
                *error_response(extracted_result.code, extracted_result.context)
            )
        else:
            return _json(
                *resolver(normalized_url, extracted_result),
            )
    except ValueError:
        return _json(*error_response(ErrorCode.LINK_INVALID))


@app.get("/")
async def instance_info() -> JSONResponse:
    return _json(200, _INSTANCE_INFO)
