from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from social_downloader.api.errors import (
    ApiErrorCode,
    error_response,
    from_validation_error,
)
from social_downloader.api.schemas import ApiRequest, ErrorResponse, RedirectResponse


def _json(status: int, body: ErrorResponse) -> JSONResponse:
    return JSONResponse(
        status_code=status, content=body.model_dump(mode="json", exclude_none=True)
    )


app = FastAPI()


@app.exception_handler(RequestValidationError)
async def _exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    return _json(*from_validation_error(exc.errors()))


@app.exception_handler(Exception)
async def _generic_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    return _json(*error_response(ApiErrorCode.GENERIC))


@app.post("/")
async def process(request: ApiRequest) -> RedirectResponse:
    return RedirectResponse(url=request.url, filename="stub")
