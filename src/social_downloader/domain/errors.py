from dataclasses import dataclass, field
from enum import StrEnum


class ErrorCode(StrEnum):
    LINK_INVALID = "link.invalid"
    LINK_UNSUPPORTED = "link.unsupported"
    SERVICE_DISABLED = "service.disabled"
    FETCH_EMPTY = "fetch.empty"
    FETCH_FAIL = "fetch.fail"
    SERVICE_UNSUPPORTED = "service.unsupported"
    FETCH_SHORT_LINK = "fetch.short_link"
    CONTENT_POST_UNAVAILABLE = "content.post.unavailable"
    CONTENT_POST_AGE = "content.post.age"
    CONTENT_TOO_LONG = "content.too_long"
    CONTENT_VIDEO_LIVE = "content.video.live"
    CONTENT_VIDEO_REGION = "content.video.region"
    CONTENT_VIDEO_UNAVAILABLE = "content.video.unavailable"
    CONTENT_VIDEO_PRIVATE = "content.video.private"
    CONTENT_VIDEO_AGE = "content.video.age"
    CONTENT_REGION = "content.region"
    CONTENT_PAID = "content.paid"
    CONTENT_POST_PRIVATE = "content.post.private"
    FETCH_RATE = "fetch.rate"
    YOUTUBE_NO_MATCHING_FORMAT = "youtube.no_matching_format"
    YOUTUBE_LOGIN = "youtube.login"
    YOUTUBE_API_ERROR = "youtube.api_error"
    YOUTUBE_DRM = "youtube.drm"
    AUDIO_NOT_SUPPORTED = "service.audio_not_supported"


@dataclass(frozen=True)
class ExtractError:
    code: ErrorCode
    context: dict[str, str] = field(default_factory=dict)
