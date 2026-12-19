import asyncio
import contextlib
import hmac
import re
import secrets
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from functools import partial
from importlib import metadata
from typing import Annotated, Any, Final, assert_never

import httpx
import structlog
from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from social_downloader.api import observe
from social_downloader.api.cors import SettingsCorsMiddleware
from social_downloader.api.errors import (
    ApiErrorCode,
    critical_response,
    error_response,
    from_validation_error,
    rate_exceeded_response,
)
from social_downloader.api.ratelimit import (
    RATE_SALT_BYTES,
    client_group,
    rate_limit_headers,
    rate_subject,
    rule_for,
)
from social_downloader.api.schemas import (
    ApiRequest,
    AudioInfo,
    CobaltInfo,
    ErrorResponse,
    FileMetadata,
    GitInfo,
    HealthResponse,
    InstanceInfoResponse,
    LocalProcessingResponse,
    OutputInfo,
    PickerItem,
    PickerResponse,
    RedirectResponse,
    ResponseModel,
    SessionResponse,
    SuccessResponse,
    TunnelResponse,
)
from social_downloader.api.settings import Settings
from social_downloader.api.tunnel import convert_audio, convert_gif, proxy, remux
from social_downloader.domain.action import (
    DecideOptions,
    LocalPlan,
    PickerPlan,
    ProcessingType,
    RedirectPlan,
    TunnelPlan,
    decide,
)
from social_downloader.domain.apikey import (
    NO_KEY_ERRORS,
    ApiKey,
    AuthErrorCode,
    authorize,
    services_for_key,
)
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractOptions, Extractor, ExtractResult
from social_downloader.domain.filename import split_extension
from social_downloader.domain.language import convert_language_code
from social_downloader.domain.ratelimit import (
    RateLimitStore,
    rate_key,
)
from social_downloader.domain.ratelimit import (
    decide as decide_ratelimit,
)
from social_downloader.domain.session import (
    SESSION_IPV6_PREFIX,
    SessionErrorCode,
    check_session,
    generate_token,
    new_jti,
)
from social_downloader.domain.store import Store
from social_downloader.domain.tunnel import (
    TransplantRequest,
    TunnelRecord,
    TunnelRejected,
)
from social_downloader.domain.url import SERVICES, Extracted, extract, normalize_url
from social_downloader.extractors.registry import build_registry
from social_downloader.infra import metrics
from social_downloader.infra.cookies import CookieStore
from social_downloader.infra.crypto import HMAC_KEY_MIN_BYTES
from social_downloader.infra.ffmpeg import FfmpegSlots
from social_downloader.infra.http import create_http_client
from social_downloader.infra.internal_tunnel import InternalTunnel, serve_internal
from social_downloader.infra.key_source import (
    KEY_RELOAD_INTERVAL_SECONDS,
    load_keys,
    reload_keys_forever,
)
from social_downloader.infra.media_http import create_media_client
from social_downloader.infra.memory_ratelimit import MemoryRateLimitStore
from social_downloader.infra.memory_store import MemoryStore
from social_downloader.infra.redis_client import connect_redis
from social_downloader.infra.redis_ratelimit import RedisRateLimitStore
from social_downloader.infra.redis_store import RedisStore
from social_downloader.infra.turnstile import verify_turnstile
from social_downloader.services.resolve import refresh_tunnel_urls, resolve
from social_downloader.services.tunnel import (
    create_tunnel,
    has_valid_shape,
    verify_tunnel,
)

logger = structlog.stdlib.get_logger(__name__)

_JSON_MEDIA_TYPE = re.compile(r"application/json(; charset=utf-8)?")
_MAX_BODY_BYTES = 1024
_TUNNELED: Final[frozenset[ProcessingType]] = frozenset(
    {"proxy", "merge", "remux", "mute", "audio", "gif"}
)
# Output types from cobalt's mime 4.1.0 for the containers the port produces.
_LOCAL_MEDIA_TYPES: Final[Mapping[str, str]] = {
    "gif": "image/gif",
    "m4a": "audio/mp4",
    "mkv": "video/x-matroska",
    "mp3": "audio/mpeg",
    "mp4": "video/mp4",
    "ogg": "audio/ogg",
    "opus": "audio/ogg",
    "wav": "audio/wav",
    "webm": "video/webm",
}

TRUSTED_PROXIES: Final[tuple[str, ...]] = (
    "127.0.0.0/8",
    "::1/128",  # loopback
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "fc00::/7",  # unique local
)

TUNNEL_STORE_PREFIX: Final = "streams"
RATE_LIMIT_STORE_PREFIX: Final = "ratelimit"

_ERROR_ANSWER: dict[str, Any] = {"model": ErrorResponse}

type Resolver = Callable[[ApiRequest, Extracted], Awaitable[tuple[int, ResponseModel]]]


def _json(status: int, body: ResponseModel) -> JSONResponse:
    return JSONResponse(
        status_code=status, content=body.model_dump(mode="json", exclude_none=True)
    )


def _answered(service: str | None, answer: tuple[int, ResponseModel]) -> JSONResponse:
    """The JSON answer of POST /, counted for the metrics (ADR 0043)."""
    status, body = answer
    if isinstance(body, ErrorResponse):
        observe.answer(service, "error", body.error.code)
    else:
        observe.answer(service, str(getattr(body, "status", "unknown")))
    return _json(status, body)


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def get_http_client(request: Request) -> httpx.AsyncClient:
    client = getattr(request.app.state, "http_client", None)
    if not isinstance(client, httpx.AsyncClient):
        raise RuntimeError("No HTTP client in app.state: did the lifespan run?")
    return client


def get_extractors(request: Request) -> Mapping[str, Extractor]:
    extractors = getattr(request.app.state, "extractors", None)
    if not isinstance(extractors, Mapping):
        raise RuntimeError("No extractors in app.state: did the lifespan run?")
    return extractors


def get_tunnel_store(request: Request) -> Store:
    store = getattr(request.app.state, "tunnel_store", None)
    if not isinstance(store, Store):
        raise RuntimeError("No tunnel store in app.state: did the lifespan run?")
    return store


def get_hmac_key(request: Request) -> bytes:
    hmac_key = getattr(request.app.state, "hmac_key", None)
    if not isinstance(hmac_key, bytes):
        raise RuntimeError("No HMAC key in app.state: did the lifespan run?")
    return hmac_key


def get_internal_tunnel(request: Request) -> InternalTunnel:
    internal = getattr(request.app.state, "internal_tunnel", None)
    if not isinstance(internal, InternalTunnel):
        raise RuntimeError("No internal tunnel in app.state: did the lifespan run?")
    return internal


def get_ffmpeg_slots(request: Request) -> FfmpegSlots:
    slots = getattr(request.app.state, "ffmpeg_slots", None)
    if not isinstance(slots, FfmpegSlots):
        raise RuntimeError("No ffmpeg slots in app.state: did the lifespan run?")
    return slots


def get_rate_limit_store(request: Request) -> RateLimitStore:
    store = getattr(request.app.state, "rate_limit_store", None)
    if not isinstance(store, RateLimitStore):
        raise RuntimeError("No rate limit store in app.state: did the lifespan run?")
    return store


def get_rate_salt(request: Request) -> bytes:
    salt = getattr(request.app.state, "rate_salt", None)
    if not isinstance(salt, bytes):
        raise RuntimeError("No rate salt in app.state: did the lifespan run?")
    return salt


def get_settings(request: Request) -> Settings:
    settings = getattr(request.app.state, "settings", None)
    if not isinstance(settings, Settings):
        raise RuntimeError("No settings in app.state: did the lifespan run?")
    return settings


def get_api_keys(request: Request) -> Mapping[str, ApiKey]:
    api_keys = getattr(request.app.state, "api_keys", None)
    if not isinstance(api_keys, Mapping):
        raise RuntimeError("No API keys in app.state: did the lifespan run?")
    return api_keys


def request_api_key(request: Request) -> ApiKey | None:
    api_key = getattr(request.state, "api_key", None)
    return api_key if isinstance(api_key, ApiKey) else None


def request_session_token(request: Request) -> str | None:
    token = getattr(request.state, "session_token", None)
    return token if isinstance(token, str) else None


def get_resolver(
    extractors: Annotated[Mapping[str, Extractor], Depends(get_extractors)],
    http_request: Request,
    store: Annotated[Store, Depends(get_tunnel_store)],
    hmac_key: Annotated[bytes, Depends(get_hmac_key)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Resolver:
    async def make_tunnel(
        plan: TunnelPlan,
        *,
        service: str,
        headers: Mapping[str, str],
        transplant: TransplantRequest | None = None,
    ) -> str:
        record = TunnelRecord(
            service=service, plan=plan, headers=headers, transplant=transplant
        )
        url = await create_tunnel(
            record,
            store=store,
            hmac_key=hmac_key,
            base_url=str(settings.api_url)
            if settings.api_url is not None
            else str(http_request.base_url),
            now_ms=_now_ms(),
            lifespan_seconds=settings.tunnel_lifespan,
        )
        observe.tunnel_created(plan.processing)
        return url

    async def picker_response(
        plan: PickerPlan, *, service: str, headers: Mapping[str, str]
    ) -> PickerResponse:
        items: list[PickerItem] = []
        for entry in plan.entries:
            url = entry.url
            if entry.processing is not None:
                url = await make_tunnel(
                    TunnelPlan(
                        processing=entry.processing,
                        urls=(entry.url,),
                        filename=entry.filename or "",
                    ),
                    service=service,
                    headers=headers,
                )
            thumb = None
            if entry.thumb is not None:
                # Thumbnails are always proxied: some CDNs send
                # Cross-Origin-Resource-Policy: same-origin (cobalt, instagram.js).
                stem = split_extension(entry.filename or "")[0]
                thumb = await make_tunnel(
                    TunnelPlan(
                        processing="proxy",
                        urls=(entry.thumb,),
                        filename=f"{stem}_thumb.jpg",
                    ),
                    service=service,
                    headers=headers,
                )
            items.append(PickerItem(type=entry.type, url=url, thumb=thumb))
        if plan.audio is None:
            return PickerResponse(picker=items)
        audio = await make_tunnel(plan.audio, service=service, headers=headers)
        return PickerResponse(
            picker=items, audio=audio, audio_filename=plan.audio.filename
        )

    async def resolver(
        request: ApiRequest, extracted: Extracted
    ) -> tuple[int, ResponseModel]:
        extract_options = ExtractOptions(
            quality=request.video_quality,
            is_audio_only=request.download_mode == "audio",
            full_audio=request.tiktok_full_audio,
            allow_h265=request.allow_h265,
            subtitle_lang=None
            if request.subtitle_lang == "none"
            else request.subtitle_lang,
            duration_limit=settings.duration_limit,
            audio_format=request.audio_format,
            youtube_codec=request.youtube_video_codec,
            youtube_container=request.youtube_video_container,
            youtube_dub_lang=request.youtube_dub_lang,
        )

        result = await resolve(extracted, extract_options, extractors)
        if isinstance(result, ExtractError):
            return error_response(result.code, result.context)

        local_processing = request.local_processing
        if local_processing == "disabled" and (
            settings.force_local_processing == "always"
            or (
                settings.force_local_processing == "session"
                and request_session_token(http_request) is not None
            )
        ):
            local_processing = "preferred"

        decision = DecideOptions(
            convert_gif=request.convert_gif,
            download_mode=request.download_mode,
            audio_format=request.audio_format,
            audio_bitrate=request.audio_bitrate,
            always_proxy=request.always_proxy,
            local_processing=local_processing,
            filename_style=request.filename_style,
        )
        plan = decide(result, decision)
        transplant = None
        if extracted.service == "youtube":
            transplant = TransplantRequest(
                extracted=extracted,
                options=replace(
                    extract_options, youtube_format_ids=result.youtube_format_ids
                ),
                decision=decision,
            )

        if isinstance(plan, RedirectPlan):
            return 200, RedirectResponse(url=plan.url, filename=plan.filename)

        if isinstance(plan, PickerPlan):
            return 200, await picker_response(
                plan, service=extracted.service, headers=result.headers
            )

        if isinstance(plan, LocalPlan) and plan.processing != "proxy":
            stem, extension = split_extension(plan.filename)
            media_type = _LOCAL_MEDIA_TYPES.get(extension.lower())
            if media_type is None:
                return critical_response()

            urls = [
                await make_tunnel(
                    TunnelPlan(
                        processing="proxy", urls=(source,), filename=plan.filename
                    ),
                    service=extracted.service,
                    headers=result.headers,
                    transplant=replace(
                        transplant, source_index=index, source_count=len(plan.urls)
                    )
                    if transplant is not None
                    else None,
                )
                for index, source in enumerate(plan.urls)
            ]
            if plan.subtitles_url is not None:
                urls.append(
                    await make_tunnel(
                        TunnelPlan(
                            processing="proxy",
                            urls=(plan.subtitles_url,),
                            filename=f"{stem}.vtt",
                        ),
                        service=f"{extracted.service}-subtitles",
                        headers=result.headers,
                    )
                )
            return 200, LocalProcessingResponse(
                type=plan.processing,
                service=extracted.service,
                tunnel=urls,
                output=OutputInfo(
                    type=media_type,
                    filename=plan.filename,
                    metadata=None
                    if request.disable_metadata
                    else _local_metadata(result),
                    subtitles=True if plan.subtitles_url is not None else None,
                ),
                audio=AudioInfo(
                    copy=plan.audio.copy,
                    format=plan.audio.format,
                    bitrate=plan.audio.bitrate,
                )
                if plan.audio is not None
                else None,
            )

        if isinstance(plan, TunnelPlan) and plan.processing in _TUNNELED:
            url = await make_tunnel(
                plan,
                service=extracted.service,
                headers=result.headers,
                transplant=transplant if not plan.is_hls else None,
            )
            return 200, TunnelResponse(url=url, filename=plan.filename)
        return error_response(ApiErrorCode.TUNNEL_UNSUPPORTED)

    return resolver


def _local_metadata(result: ExtractResult) -> FileMetadata | None:
    title = result.metadata.title
    language = result.metadata.sublanguage
    if language is not None and len(language) != 3:
        language = convert_language_code(language)
    if title is None and language is None:
        return None
    return FileMetadata(title=title, sublanguage=language)


_VERSION = metadata.version("social-downloader")
_START_TIME = str(time.time_ns() // 1_000_000)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    settings = Settings()
    async with create_http_client() as client, contextlib.AsyncExitStack() as stack:
        app.state.settings = settings
        app.state.http_client = client
        cookies = CookieStore.load(settings.cookie_path)
        app.state.cookies = cookies
        extractors = build_registry(client, cookies)
        app.state.extractors = extractors
        if settings.api_redis_url is not None:
            redis = await stack.enter_async_context(
                connect_redis(str(settings.api_redis_url))
            )
            app.state.tunnel_store = RedisStore(redis, prefix=TUNNEL_STORE_PREFIX)
            app.state.rate_limit_store = RedisRateLimitStore(
                redis, prefix=RATE_LIMIT_STORE_PREFIX
            )
        else:
            app.state.tunnel_store = MemoryStore()
            app.state.rate_limit_store = MemoryRateLimitStore()
        app.state.hmac_key = (
            settings.tunnel_hmac_key.get_secret_value().encode()
            if settings.tunnel_hmac_key is not None
            else secrets.token_bytes(HMAC_KEY_MIN_BYTES)
        )
        app.state.ffmpeg_slots = FfmpegSlots(settings.max_ffmpeg_processes)
        media_client = await stack.enter_async_context(
            create_media_client(allow_loopback=settings.allow_loopback_media)
        )
        app.state.internal_tunnel = await stack.enter_async_context(
            serve_internal(
                media_client,
                refresh_urls=partial(refresh_tunnel_urls, extractors=extractors),
            )
        )
        app.state.rate_salt = (
            settings.rate_salt.get_secret_value().encode()
            if settings.rate_salt is not None
            else secrets.token_bytes(RATE_SALT_BYTES)
        )

        reload_task: asyncio.Task[None] | None = None
        if settings.api_key_url is not None:
            url = str(settings.api_key_url)

            async def load() -> Mapping[str, ApiKey]:
                return await load_keys(url, client, all_services=frozenset(SERVICES))

            def store(key: Mapping[str, ApiKey]) -> None:
                app.state.api_keys = key

            keys = await load()
            store(keys)
            logger.info("api_keys.loaded", count=len(keys))

            reload_task = asyncio.create_task(
                reload_keys_forever(
                    load,
                    store,
                    interval=KEY_RELOAD_INTERVAL_SECONDS,
                )
            )
        cookie_task = (
            asyncio.create_task(cookies.flush_forever())
            if settings.cookie_path is not None
            else None
        )
        try:
            yield
        finally:
            if cookie_task is not None:
                cookie_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await cookie_task
                await asyncio.to_thread(cookies.flush)
            if reload_task is not None:
                reload_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await reload_task


app = FastAPI(lifespan=lifespan)


@app.middleware("http")
async def _rate_limit(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    settings = get_settings(request)
    api_key = request_api_key(request)
    rule = rule_for(request.method, request.url.path, settings, api_key=api_key)
    if rule is None:
        return await call_next(request)

    host = request.client.host if request.client else None
    subject = rate_subject(
        rule, host, api_key, session_token=request_session_token(request)
    )
    key = f"{rule.name}:{rate_key(subject, salt=get_rate_salt(request))}"
    hit = await get_rate_limit_store(request).hit(key, rule.window_seconds)
    decision = decide_ratelimit(hit, limit=rule.limit)
    headers = rate_limit_headers(decision, rule.window_seconds)

    if not decision.allowed:
        observe.rate_limited(rule.name)
        response: Response
        match rule.name:
            case "api" | "session":
                response = _json(*rate_exceeded_response(rule.window_seconds))
            case "tunnel":
                response = Response(status_code=429)
            case _:
                assert_never(rule.name)
        response.headers.update(headers)
        response.headers["retry-after"] = str(decision.reset_seconds)
        return response

    response = await call_next(request)
    response.headers.update(headers)
    return response


@app.middleware("http")
async def _check_session(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    # cobalt: core/api.js lines 163-190. Runs after the key check and before the
    # rate limit; an accepted API key skips it (cobalt: `|| req.rateLimitKey`).
    if request.method != "POST" or request.url.path != "/":
        return await call_next(request)

    session = get_settings(request).session
    if session is None or request_api_key(request) is not None:
        return await call_next(request)

    host = request.client.host if request.client else None
    result = check_session(
        request.headers.get("authorization"),
        client_group(host, ipv6_prefix=SESSION_IPV6_PREFIX),
        secret=session.jwt_secret,
        now=int(time.time()),
    )
    if isinstance(result, SessionErrorCode):
        return _json(*error_response(result))

    request.state.session_token = result
    return await call_next(request)


@app.middleware("http")
async def _check_api_key(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    if request.method != "POST" or request.url.path != "/":
        return await call_next(request)

    settings = get_settings(request)
    if settings.api_key_url is None:
        return await call_next(request)

    result = authorize(
        request.headers.get("authorization"),
        client_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        keys=get_api_keys(request),
    )

    if isinstance(result, AuthErrorCode):
        # A missing or non-key Authorization is let through when sessions are on
        # (the session check then needs a Bearer token) or when auth is optional.
        # cobalt: (env.sessionEnabled || !env.authRequired) && [...].includes(error)
        no_key_allowed = settings.session is not None or not settings.api_auth_required
        if no_key_allowed and result in NO_KEY_ERRORS:
            return await call_next(request)
        return _json(*error_response(result))

    request.state.api_key = result
    return await call_next(request)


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


app.add_middleware(SettingsCorsMiddleware)
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=list(TRUSTED_PROXIES))


@app.exception_handler(RequestValidationError)
async def _exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    return _json(*from_validation_error(exc.errors()))


@app.exception_handler(Exception)
async def _generic_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    return _json(*error_response(ApiErrorCode.GENERIC))


@app.post(
    "/",
    responses={200: {"model": SuccessResponse}, 400: _ERROR_ANSWER, 429: _ERROR_ANSWER},
)
async def process(
    request: ApiRequest,
    resolver: Annotated[Resolver, Depends(get_resolver)],
    settings: Annotated[Settings, Depends(get_settings)],
    api_key: Annotated[ApiKey | None, Depends(request_api_key)],
) -> JSONResponse:
    try:
        normalized_url = normalize_url(request.url)
        extracted_result = extract(
            normalized_url,
            enabled_services=services_for_key(
                api_key, default=settings.enabled_services
            ),
        )

    except ValueError:
        return _answered(None, error_response(ErrorCode.LINK_INVALID))

    if isinstance(extracted_result, ExtractError):
        return _answered(
            extracted_result.context.get("service"),
            error_response(extracted_result.code, extracted_result.context),
        )

    return _answered(
        extracted_result.service, await resolver(request, extracted_result)
    )


@app.post(
    "/session",
    responses={200: {"model": SessionResponse}, 400: _ERROR_ANSWER, 429: _ERROR_ANSWER},
)
async def create_session(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    client: Annotated[httpx.AsyncClient, Depends(get_http_client)],
) -> JSONResponse:
    # cobalt: core/api.js lines 207-232. The session rate limit has already run.
    session = settings.session
    if session is None:
        return _json(*error_response(ApiErrorCode.AUTH_NOT_CONFIGURED))

    answer = request.headers.get("cf-turnstile-response")
    if not answer:
        return _json(*error_response(ApiErrorCode.TURNSTILE_MISSING))

    # Cloudflare gets the raw address (cobalt's req.ip); the token binds to its /32.
    host = request.client.host if request.client else None
    if not await verify_turnstile(
        client, secret=session.turnstile_secret, response=answer, remote_ip=host
    ):
        return _json(*error_response(ApiErrorCode.TURNSTILE_INVALID))

    token = generate_token(
        client_group(host, ipv6_prefix=SESSION_IPV6_PREFIX),
        secret=session.jwt_secret,
        now=int(time.time()),
        lifetime=session.jwt_expiry,
        jti=new_jti(),
    )
    return _json(200, SessionResponse(token=token.token, exp=token.exp))


async def _serve_tunnel(
    request: Request,
    store: Store,
    hmac_key: bytes,
    slots: FfmpegSlots,
    internal: InternalTunnel,
    settings: Settings,
) -> tuple[Response, str]:
    """The answer of GET /tunnel and the stage it came from (a metrics label)."""
    query = dict(request.query_params)
    if has_valid_shape(query) and query.get("p"):
        return Response(status_code=200), "probe"

    result = await verify_tunnel(
        query, store=store, hmac_key=hmac_key, now_ms=_now_ms()
    )
    if isinstance(result, TunnelRejected):
        return Response(status_code=result.status), "rejected"
    client = internal.client
    processing = result.plan.processing
    match processing:
        case "proxy":
            response = await proxy(
                client,
                result,
                request.headers.get("range"),
                internal=internal,
            )
        case "merge" | "remux" | "mute":
            response = await remux(
                client,
                result,
                slots=slots,
                internal=internal,
                binary=settings.ffmpeg_binary,
                priority=settings.processing_priority,
            )
        case "audio":
            response = await convert_audio(
                client,
                result,
                slots=slots,
                internal=internal,
                binary=settings.ffmpeg_binary,
                priority=settings.processing_priority,
            )
        case "gif":
            response = await convert_gif(
                client,
                result,
                slots=slots,
                internal=internal,
                binary=settings.ffmpeg_binary,
                priority=settings.processing_priority,
            )
        case _:
            assert_never(processing)
    return response, processing


@app.get("/tunnel")
async def tunnel(
    request: Request,
    store: Annotated[Store, Depends(get_tunnel_store)],
    hmac_key: Annotated[bytes, Depends(get_hmac_key)],
    slots: Annotated[FfmpegSlots, Depends(get_ffmpeg_slots)],
    internal: Annotated[InternalTunnel, Depends(get_internal_tunnel)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Response:
    response, stage = await _serve_tunnel(
        request, store, hmac_key, slots, internal, settings
    )
    observe.tunnel_answered(stage, response.status_code)
    return response


@app.get("/metrics", include_in_schema=False)
def prometheus_metrics(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> Response:
    """Prometheus text, for a scraper that sends `Authorization: Bearer <token>`.

    Off (404) when `METRICS_TOKEN` is not set, so a default install exposes nothing.
    """
    if settings.metrics_token is None:
        return Response(status_code=404)
    expected = settings.metrics_token.get_secret_value().encode()
    scheme, _, supplied = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(
        supplied.strip().encode(), expected
    ):
        return Response(status_code=401, headers={"www-authenticate": "Bearer"})
    body, content_type = metrics.render()
    return Response(content=body, media_type=content_type)


@app.get("/", responses={200: {"model": InstanceInfoResponse}})
async def instance_info(
    settings: Annotated[Settings, Depends(get_settings)],
) -> JSONResponse:
    return _json(
        200,
        InstanceInfoResponse(
            cobalt=CobaltInfo(
                version=_VERSION,
                start_time=_START_TIME,
                url=str(settings.api_url) if settings.api_url is not None else "",
                turnstile_sitekey=settings.session.turnstile_sitekey
                if settings.session is not None
                else None,
                services=[key for key in SERVICES if key in settings.enabled_services],
            ),
            git=GitInfo(),
        ),
    )


@app.get("/health", responses={200: {"model": HealthResponse}})
async def health() -> JSONResponse:
    return _json(200, HealthResponse())
