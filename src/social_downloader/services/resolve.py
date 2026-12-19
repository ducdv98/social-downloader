from collections.abc import Mapping

from social_downloader.domain.action import LocalPlan, TunnelPlan, decide
from social_downloader.domain.duration import limit_in_minutes
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractOptions, Extractor, ExtractResult
from social_downloader.domain.tunnel import TransplantRequest
from social_downloader.domain.url import Extracted

_SERVICE_CONTEXT_CODES = frozenset(
    {ErrorCode.FETCH_FAIL, ErrorCode.CONTENT_VIDEO_UNAVAILABLE, ErrorCode.FETCH_RATE}
)


async def resolve(
    extracted: Extracted, options: ExtractOptions, extractors: Mapping[str, Extractor]
) -> ExtractResult | ExtractError:
    extractor = extractors.get(extracted.service)
    if extractor is None:
        return ExtractError(code=ErrorCode.SERVICE_UNSUPPORTED)

    extracted_result = await extractor.extract(extracted.params, options)
    if (
        isinstance(extracted_result, ExtractError)
        and extracted_result.code in _SERVICE_CONTEXT_CODES
    ):
        return ExtractError(
            code=extracted_result.code,
            context={"service": extracted.service, **extracted_result.context},
        )

    if (
        isinstance(extracted_result, ExtractError)
        and extracted_result.code == ErrorCode.CONTENT_TOO_LONG
    ):
        return ExtractError(
            code=extracted_result.code,
            context={"limit": limit_in_minutes(options.duration_limit)},
        )

    return extracted_result


async def refresh_tunnel_urls(
    request: TransplantRequest, *, extractors: Mapping[str, Extractor]
) -> tuple[str, ...] | None:
    result = await resolve(request.extracted, request.options, extractors)
    if isinstance(result, ExtractError):
        return None
    plan = decide(result, request.decision)
    if (
        isinstance(plan, TunnelPlan)
        and not plan.is_hls
        and request.source_index is None
    ):
        return plan.urls
    if (
        isinstance(plan, LocalPlan)
        and request.source_index is not None
        and len(plan.urls) == request.source_count
    ):
        return (plan.urls[request.source_index],)
    return None
