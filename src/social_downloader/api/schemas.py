from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictBool,
    StringConstraints,
)
from pydantic.alias_generators import to_camel
from pydantic.config import JsonDict

from social_downloader.domain.options import (
    AudioBitrate,
    AudioFormat,
    DownloadMode,
    FilenameStyle,
    LocalProcessing,
    VideoQuality,
    YoutubeVideoCodec,
    YoutubeVideoContainer,
)

type LangCode = Annotated[
    str, StringConstraints(min_length=2, max_length=8, pattern=r"^[0-9a-zA-Z\-]+$")
]

_NULL_SCHEMA: JsonDict = {"type": "null"}


def wire_schema(schema: JsonDict, model: type[Any]) -> None:
    """Make a response model's JSON Schema match what `_json` sends (ADR 0033).

    `_json` dumps with `exclude_none=True`: a field whose default is None is a
    value or missing, never null; every other field is always sent.
    """
    properties = schema["properties"]
    if not isinstance(properties, dict) or not issubclass(model, BaseModel):
        return
    required: list[JsonValue] = []
    for name, field in model.model_fields.items():
        key = field.alias or name
        if field.is_required() or field.default is not None:
            required.append(key)
            continue
        # The default is None: on the wire this field is a value or missing.
        props = properties[key]
        if not isinstance(props, dict):
            continue
        props.pop("default", None)
        variants = props.pop("anyOf")
        if not isinstance(variants, list):
            continue
        kept = [variant for variant in variants if variant != _NULL_SCHEMA]
        if len(kept) == 1 and isinstance(kept[0], dict):
            props.update(kept[0])
        else:
            props["anyOf"] = kept
    schema["required"] = required


class ApiRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, extra="forbid")

    url: Annotated[str, StringConstraints(min_length=1)]
    audio_bitrate: AudioBitrate = "128"
    audio_format: AudioFormat = "mp3"
    download_mode: DownloadMode = "auto"
    filename_style: FilenameStyle = "basic"
    youtube_video_codec: YoutubeVideoCodec = "h264"
    youtube_video_container: YoutubeVideoContainer = "auto"
    video_quality: VideoQuality = "1080"
    local_processing: LocalProcessing = "disabled"
    youtube_dub_lang: LangCode | None = None
    subtitle_lang: LangCode | None = None
    disable_metadata: StrictBool = False
    allow_h265: StrictBool = False
    convert_gif: StrictBool = True
    tiktok_full_audio: StrictBool = False
    always_proxy: StrictBool = False
    youtube_hls: StrictBool = Field(default=False, alias="youtubeHLS")
    youtube_better_audio: StrictBool = False


class ResponseModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        serialize_by_alias=True,
        json_schema_extra=wire_schema,
    )


class RedirectResponse(ResponseModel):
    status: Literal["redirect"] = "redirect"
    url: str
    filename: str


class TunnelResponse(ResponseModel):
    status: Literal["tunnel"] = "tunnel"
    url: str
    filename: str


class PickerItem(ResponseModel):
    type: Literal["photo", "video", "gif"]
    url: str
    thumb: str | None = None


class PickerResponse(ResponseModel):
    status: Literal["picker"] = "picker"
    picker: list[PickerItem]
    audio: str | None = None
    audio_filename: str | None = None


class FileMetadata(BaseModel):
    model_config = ConfigDict(json_schema_extra=wire_schema)
    album: str | None = None
    composer: str | None = None
    genre: str | None = None
    copyright: str | None = None
    title: str | None = None
    artist: str | None = None
    album_artist: str | None = None
    track: str | None = None
    date: str | None = None
    sublanguage: str | None = None


class OutputInfo(ResponseModel):
    type: str
    filename: str
    metadata: FileMetadata | None = None
    subtitles: bool | None = None


class AudioInfo(ResponseModel):
    copy_: bool = Field(alias="copy")
    format: str
    bitrate: str
    cover: bool | None = None
    crop_cover: bool | None = None


class LocalProcessingResponse(ResponseModel):
    status: Literal["local-processing"] = "local-processing"
    type: Literal["merge", "mute", "audio", "gif", "remux"]
    service: str
    tunnel: list[str]
    output: OutputInfo
    audio: AudioInfo | None = None
    is_hls: bool | None = Field(default=None, alias="isHLS")


class ErrorContext(ResponseModel):
    service: str | None = None
    # A whole number stays an int ("limit": 180), 1.5 minutes is a float, like cobalt.
    limit: int | float | None = None


class ErrorInfo(ResponseModel):
    code: str
    context: ErrorContext | None = None


class ErrorResponse(ResponseModel):
    status: Literal["error"] = "error"
    error: ErrorInfo
    critical: bool | None = None


type ApiResponse = Annotated[
    RedirectResponse
    | TunnelResponse
    | PickerResponse
    | LocalProcessingResponse
    | ErrorResponse,
    Field(discriminator="status"),
]

type SuccessResponse = Annotated[
    RedirectResponse | TunnelResponse | PickerResponse | LocalProcessingResponse,
    Field(discriminator="status"),
]


# GET / (instance info). Not part of ApiResponse, which is only for POST /.
# cobalt reference: api/src/core/api.js lines 50-66, docs/api.md "GET /".


class GitInfo(ResponseModel):
    # cobalt reads these from .git; without it they are undefined and dropped.
    commit: str | None = None
    branch: str | None = None
    remote: str | None = None


class CobaltInfo(ResponseModel):
    version: str
    url: str
    start_time: str  # unix milliseconds as a string, like cobalt
    turnstile_sitekey: str | None = None
    services: list[str]


class InstanceInfoResponse(ResponseModel):
    cobalt: CobaltInfo
    git: GitInfo


# POST /session. cobalt answers res.json(jwt.generate(...)): exactly {token, exp},
# with no "status" field. Not part of ApiResponse, which is only for POST /.
class SessionResponse(ResponseModel):
    token: str
    exp: int  # seconds the client may use the token: the lifetime minus 2


class HealthResponse(ResponseModel):
    status: Literal["ok"] = "ok"
