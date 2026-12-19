"""The OpenAPI document describes the JSON the API really sends (ADR 0033).

`_json` dumps with `exclude_none=True`, so a field whose default is `None` is
either a real value or missing, never `null`; every other field is always sent.
`wire_schema` makes the JSON Schema say exactly that.

The web client generates its types from a committed copy of the document,
`web/openapi.json`; the snapshot test fails when that copy is out of date.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from social_downloader.api.app import app
from social_downloader.api.schemas import (
    AudioInfo,
    CobaltInfo,
    ErrorContext,
    ErrorInfo,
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
    SessionResponse,
    TunnelResponse,
)
from social_downloader.openapi import main, render

JSON = "application/json"
SNAPSHOT = Path(__file__).parents[1] / "web" / "openapi.json"
EXPORT_COMMAND = "uv run python -m social_downloader.openapi web/openapi.json"


def _schema(model: type[BaseModel]) -> dict[str, Any]:
    return model.model_json_schema(mode="serialization")


def _components() -> dict[str, Any]:
    schemas: dict[str, Any] = app.openapi()["components"]["schemas"]
    return schemas


def _answers(path: str, method: str) -> dict[str, Any]:
    answers: dict[str, Any] = app.openapi()["paths"][path][method]["responses"]
    return answers


def _ref_name(answer: dict[str, Any]) -> str:
    ref: str = answer["content"][JSON]["schema"]["$ref"]
    return ref.rsplit("/", 1)[-1]


# --- the hook on single models ---------------------------------------------

# Every field that `_json` always sends: no default, or a default that is not None.
REQUIRED_CASES = [
    pytest.param(RedirectResponse, ["status", "url", "filename"], id="redirect"),
    pytest.param(TunnelResponse, ["status", "url", "filename"], id="tunnel"),
    pytest.param(PickerResponse, ["status", "picker"], id="picker"),
    pytest.param(
        LocalProcessingResponse,
        ["status", "type", "service", "tunnel", "output"],
        id="local-processing",
    ),
    pytest.param(ErrorResponse, ["status", "error"], id="error"),
    pytest.param(HealthResponse, ["status"], id="health"),
    pytest.param(PickerItem, ["type", "url"], id="picker-item"),
    pytest.param(AudioInfo, ["copy", "format", "bitrate"], id="audio-info"),
    pytest.param(OutputInfo, ["type", "filename"], id="output-info"),
    pytest.param(ErrorInfo, ["code"], id="error-info"),
    pytest.param(ErrorContext, [], id="error-context"),
    pytest.param(
        CobaltInfo, ["version", "url", "startTime", "services"], id="cobalt-info"
    ),
    pytest.param(GitInfo, [], id="git-info-all-optional"),
    pytest.param(SessionResponse, ["token", "exp"], id="session"),
]


@pytest.mark.parametrize(("model", "expected"), REQUIRED_CASES)
def test_fields_with_a_value_default_are_required(
    model: type[BaseModel], expected: list[str]
) -> None:
    assert sorted(_schema(model)["required"]) == sorted(expected)


# (model, wire key, JSON type): a None-default field becomes a plain, optional type.
OPTIONAL_CASES = [
    pytest.param(PickerItem, "thumb", "string", id="picker-item-thumb"),
    pytest.param(PickerResponse, "audio", "string", id="picker-audio"),
    pytest.param(PickerResponse, "audioFilename", "string", id="picker-audio-filename"),
    pytest.param(ErrorResponse, "critical", "boolean", id="error-critical"),
    pytest.param(ErrorContext, "service", "string", id="context-service"),
    pytest.param(AudioInfo, "cover", "boolean", id="audio-cover"),
    pytest.param(AudioInfo, "cropCover", "boolean", id="audio-crop-cover"),
    pytest.param(OutputInfo, "subtitles", "boolean", id="output-subtitles"),
    pytest.param(
        LocalProcessingResponse, "isHLS", "boolean", id="local-processing-is-hls"
    ),
    pytest.param(CobaltInfo, "turnstileSitekey", "string", id="turnstile-sitekey"),
    pytest.param(GitInfo, "commit", "string", id="git-commit"),
]


@pytest.mark.parametrize(("model", "key", "json_type"), OPTIONAL_CASES)
def test_none_default_fields_are_optional_and_not_nullable(
    model: type[BaseModel], key: str, json_type: str
) -> None:
    schema = _schema(model)
    prop = schema["properties"][key]

    assert key not in schema["required"]
    assert prop["type"] == json_type
    assert "anyOf" not in prop
    assert "default" not in prop


def test_context_limit_is_an_optional_int_or_float() -> None:
    # Minutes: 180 for the default limit, 1.5 when DURATION_LIMIT is 90 seconds.
    schema = _schema(ErrorContext)
    types = {variant["type"] for variant in schema["properties"]["limit"]["anyOf"]}

    assert "limit" not in schema["required"]
    assert types == {"integer", "number"}


REF_CASES = [
    pytest.param(OutputInfo, "metadata", "FileMetadata", id="output-metadata"),
    pytest.param(ErrorInfo, "context", "ErrorContext", id="error-context"),
    pytest.param(
        LocalProcessingResponse, "audio", "AudioInfo", id="local-processing-audio"
    ),
]


@pytest.mark.parametrize(("model", "key", "target"), REF_CASES)
def test_none_default_ref_field_becomes_a_plain_ref(
    model: type[BaseModel], key: str, target: str
) -> None:
    schema = _schema(model)
    prop = schema["properties"][key]

    assert key not in schema["required"]
    assert prop["$ref"].rsplit("/", 1)[-1] == target
    assert "anyOf" not in prop
    assert "default" not in prop


def test_file_metadata_keeps_snake_case_keys() -> None:
    schema = _schema(FileMetadata)

    assert set(schema["properties"]) == {
        "album",
        "composer",
        "genre",
        "copyright",
        "title",
        "artist",
        "album_artist",
        "track",
        "date",
        "sublanguage",
    }
    assert schema["required"] == []
    assert schema["properties"]["album_artist"]["type"] == "string"
    assert "anyOf" not in schema["properties"]["album_artist"]


# --- the routes in app.openapi() -------------------------------------------


def test_post_root_documents_its_answers() -> None:
    answers = _answers("/", "post")

    assert _ref_name(answers["200"]) == "SuccessResponse"
    assert _ref_name(answers["400"]) == "ErrorResponse"
    assert _ref_name(answers["429"]) == "ErrorResponse"
    assert "500" not in answers  # no route calls critical_response yet


def test_session_documents_its_answers() -> None:
    answers = _answers("/session", "post")

    assert _ref_name(answers["200"]) == "SessionResponse"
    assert _ref_name(answers["400"]) == "ErrorResponse"
    assert _ref_name(answers["429"]) == "ErrorResponse"


@pytest.mark.parametrize(
    ("path", "model_name"),
    [
        pytest.param("/", "InstanceInfoResponse", id="instance-info"),
        pytest.param("/health", "HealthResponse", id="health"),
    ],
)
def test_get_routes_document_their_answers(path: str, model_name: str) -> None:
    assert _ref_name(_answers(path, "get")["200"]) == model_name


def test_success_union_has_a_status_discriminator() -> None:
    union = _components()["SuccessResponse"]

    assert {ref["$ref"].rsplit("/", 1)[-1] for ref in union["oneOf"]} == {
        "RedirectResponse",
        "TunnelResponse",
        "PickerResponse",
        "LocalProcessingResponse",
    }
    assert union["discriminator"]["propertyName"] == "status"
    assert set(union["discriminator"]["mapping"]) == {
        "redirect",
        "tunnel",
        "picker",
        "local-processing",
    }


def test_openapi_components_use_the_wire_schema() -> None:
    # FastAPI builds its own schemas; the hook must run there too, not only in
    # model_json_schema().
    components = _components()

    assert "status" in components["RedirectResponse"]["required"]
    assert components["PickerItem"]["properties"]["thumb"]["type"] == "string"
    assert "thumb" not in components["PickerItem"]["required"]


# --- the contract: what _json really sends fits the schema -----------------


def _check_fits(value: Any, schema: dict[str, Any], defs: dict[str, Any]) -> None:
    if "$ref" in schema:
        schema = defs[schema["$ref"].rsplit("/", 1)[-1]]
    match schema.get("type"):
        case "object":
            properties: dict[str, Any] = schema["properties"]
            required = set(schema.get("required", []))
            assert required <= set(value), "a required key is missing"
            assert set(value) <= set(properties), "a key is not in the schema"
            for key, item in value.items():
                _check_fits(item, properties[key], defs)
        case "array":
            for item in value:
                _check_fits(item, schema["items"], defs)
        case _:
            assert value is not None, "null is sent, but the schema has no null"


WIRE_CASES = [
    pytest.param(
        RedirectResponse(url="https://cdn.example/v.mp4", filename="v.mp4"),
        id="redirect",
    ),
    pytest.param(
        TunnelResponse(url="https://api.example/tunnel?id=1", filename="v.mp4"),
        id="tunnel",
    ),
    pytest.param(
        PickerResponse(picker=[PickerItem(type="photo", url="https://cdn/p.jpg")]),
        id="picker-minimal",
    ),
    pytest.param(
        PickerResponse(
            picker=[
                PickerItem(type="video", url="https://cdn/v.mp4", thumb="https://t")
            ],
            audio="https://cdn/a.mp3",
            audio_filename="a.mp3",
        ),
        id="picker-full",
    ),
    pytest.param(
        LocalProcessingResponse(
            type="remux",
            service="twitter",
            tunnel=["https://api/t?id=1"],
            output=OutputInfo(type="video/mp4", filename="v.mp4"),
        ),
        id="local-processing-minimal",
    ),
    pytest.param(
        LocalProcessingResponse(
            type="merge",
            service="youtube",
            tunnel=["https://api/t?id=1", "https://api/t?id=2"],
            output=OutputInfo(
                type="video/mp4",
                filename="v.mp4",
                metadata=FileMetadata(title="t", album_artist="a"),
                subtitles=True,
            ),
            audio=AudioInfo(
                copy=True, format="m4a", bitrate="128", cover=True, crop_cover=True
            ),
            isHLS=True,
        ),
        id="local-processing-full",
    ),
    pytest.param(
        ErrorResponse(error=ErrorInfo(code="error.api.link.invalid")),
        id="error-minimal",
    ),
    pytest.param(
        ErrorResponse(
            error=ErrorInfo(
                code="error.api.rate_exceeded",
                context=ErrorContext(service="facebook", limit=60),
            ),
            critical=True,
        ),
        id="error-full",
    ),
    pytest.param(
        InstanceInfoResponse(
            cobalt=CobaltInfo(
                version="0.1.0", url="", start_time="1", services=["streamable"]
            ),
            git=GitInfo(),
        ),
        id="instance-info",
    ),
    pytest.param(SessionResponse(token="t", exp=58), id="session"),
    pytest.param(HealthResponse(), id="health"),
]


@pytest.mark.parametrize("answer", WIRE_CASES)
def test_dumped_answers_fit_their_schema(answer: BaseModel) -> None:
    # The same dump as api/app.py::_json.
    body = answer.model_dump(mode="json", exclude_none=True)
    schema = _schema(type(answer))

    _check_fits(body, schema, schema.get("$defs", {}))


# --- the export: social_downloader.openapi and the web/openapi.json snapshot --


def test_render_is_the_app_schema_as_json() -> None:
    text = render()

    assert json.loads(text) == app.openapi()
    assert text.endswith("}\n")  # one trailing newline keeps git diffs clean


def test_snapshot_is_current() -> None:
    assert SNAPSHOT.exists(), f"web/openapi.json is missing; run: {EXPORT_COMMAND}"
    assert SNAPSHOT.read_text(encoding="utf-8") == render(), (
        f"web/openapi.json is out of date; run: {EXPORT_COMMAND}, "
        "then `pnpm api:types` in web/"
    )


def test_main_writes_the_render(tmp_path: Path) -> None:
    output = tmp_path / "openapi.json"

    assert main([str(output)]) == 0
    assert output.read_text(encoding="utf-8") == render()


def test_main_overwrites_an_existing_file(tmp_path: Path) -> None:
    output = tmp_path / "openapi.json"
    output.write_text("old", encoding="utf-8")

    assert main([str(output)]) == 0
    assert output.read_text(encoding="utf-8") == render()


def test_main_without_a_path_is_a_usage_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A valid path in sys.argv proves that main() parses its own argv: if it
    # read sys.argv instead, it would write this file and return 0.
    from_sys_argv = tmp_path / "from_sys_argv.json"
    monkeypatch.setattr("sys.argv", ["openapi", str(from_sys_argv)])

    # argparse exits with code 2 when a required positional argument is missing.
    with pytest.raises(SystemExit) as raised:
        main([])

    assert raised.value.code == 2
    assert not from_sys_argv.exists()
