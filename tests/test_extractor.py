import ast
import asyncio
import dataclasses
from pathlib import Path

import pytest

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import (
    ExtractOptions,
    Extractor,
    ExtractResult,
    FileMetadata,
)

DOMAIN_DIR = Path(__file__).parent.parent / "src" / "social_downloader" / "domain"

# --- Error codes ---------------------------------------------------------------

# The value is what goes on the wire as "error.api.<value>", so it must match
# cobalt exactly. Looking a member up by value keeps this test independent of
# the member's Python name.
FETCH_CODES = [
    pytest.param("fetch.empty", id="fetch.empty"),
    pytest.param("fetch.fail", id="fetch.fail"),
    pytest.param("fetch.short_link", id="fetch.short_link"),
    # content.* codes come from tiktok.js; other services reuse them later
    pytest.param("content.post.unavailable", id="content.post.unavailable"),
    pytest.param("content.post.age", id="content.post.age"),
]


@pytest.mark.parametrize("value", FETCH_CODES)
def test_fetch_error_codes_match_cobalt(value: str) -> None:
    assert ErrorCode(value).value == value


# --- Models --------------------------------------------------------------------


def test_extract_result_metadata_defaults_to_empty() -> None:
    result = ExtractResult(url="u", filename="f.mp4", audio_filename="f_audio")
    assert result.metadata == FileMetadata()
    assert result.metadata.title is None
    assert result.metadata.sublanguage is None


def test_extract_result_metadata_is_not_shared() -> None:
    a = ExtractResult(url="u", filename="f.mp4", audio_filename="f_audio")
    b = ExtractResult(url="u", filename="f.mp4", audio_filename="f_audio")
    assert a.metadata is not b.metadata


def test_extract_result_headers_default_to_empty() -> None:
    # Most services need no extra headers to download the media.
    result = ExtractResult(url="u", filename="f.mp4", audio_filename="f_audio")
    assert result.headers == {}


def test_extract_result_headers_are_not_shared() -> None:
    # default_factory=dict: each result gets its own empty dict.
    a = ExtractResult(url="u", filename="f.mp4", audio_filename="f_audio")
    b = ExtractResult(url="u", filename="f.mp4", audio_filename="f_audio")
    assert a.headers is not b.headers


# (instance, field to overwrite). Every domain model must be immutable.
FROZEN_CASES = [
    pytest.param(
        ExtractOptions(
            quality="720",
            is_audio_only=False,
            full_audio=False,
            allow_h265=False,
            subtitle_lang=None,
        ),
        "quality",
        id="options",
    ),
    pytest.param(FileMetadata(title="t"), "title", id="metadata"),
    pytest.param(
        ExtractResult(url="u", filename="f.mp4", audio_filename="f_audio"),
        "url",
        id="result",
    ),
]


@pytest.mark.parametrize(("instance", "attr"), FROZEN_CASES)
def test_models_are_frozen(instance: object, attr: str) -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(instance, attr, "changed")


# --- Protocol --------------------------------------------------------------------


class FakeExtractor:
    """Matches the Extractor shape without inheriting from it."""

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        video_id = params.get("id", "")
        if not video_id:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        suffix = "audio" if options.is_audio_only else options.quality
        return ExtractResult(
            url=f"https://cdn.example/{video_id}.mp4",
            filename=f"fake_{video_id}_{suffix}.mp4",
            audio_filename=f"fake_{video_id}_audio",
        )


class SyncExtractor:
    """Wrong shape: `extract` is not async."""

    def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        return ExtractError(ErrorCode.FETCH_EMPTY)


def run(
    extractor: Extractor, params: dict[str, str], options: ExtractOptions
) -> object:
    # Typed as `Extractor`, so mypy checks that each argument matches the Protocol.
    return asyncio.run(extractor.extract(params, options))


# (params, options, expected)
PROTOCOL_CASES = [
    pytest.param(
        {"id": "abc"},
        ExtractOptions(
            quality="720",
            is_audio_only=False,
            full_audio=False,
            allow_h265=False,
            subtitle_lang=None,
        ),
        ExtractResult(
            url="https://cdn.example/abc.mp4",
            filename="fake_abc_720.mp4",
            audio_filename="fake_abc_audio",
        ),
        id="success",
    ),
    pytest.param(
        {"id": "abc"},
        ExtractOptions(
            quality="1080",
            is_audio_only=True,
            full_audio=False,
            allow_h265=False,
            subtitle_lang=None,
        ),
        ExtractResult(
            url="https://cdn.example/abc.mp4",
            filename="fake_abc_audio.mp4",
            audio_filename="fake_abc_audio",
        ),
        id="options reach the extractor",
    ),
    pytest.param(
        {},
        ExtractOptions(
            quality="720",
            is_audio_only=False,
            full_audio=False,
            allow_h265=False,
            subtitle_lang=None,
        ),
        ExtractError(ErrorCode.FETCH_EMPTY),
        id="error is returned, not raised",
    ),
]


@pytest.mark.parametrize(("params", "options", "expected"), PROTOCOL_CASES)
def test_fake_extractor_satisfies_protocol(
    params: dict[str, str], options: ExtractOptions, expected: object
) -> None:
    assert run(FakeExtractor(), params, options) == expected


def test_protocol_rejects_sync_extract() -> None:
    # This test is checked by mypy, not pytest. mypy --strict reports an unused
    # "type: ignore" comment, so if the Protocol ever accepted SyncExtractor,
    # mypy would fail on the next line.
    wrong: Extractor = SyncExtractor()  # type: ignore[assignment]
    assert wrong is not None


# --- Architecture ----------------------------------------------------------------

# ADR 0001: the domain does no I/O and imports no frameworks.
FORBIDDEN_IN_DOMAIN = {"fastapi", "starlette", "pydantic", "httpx", "redis"}


def _top_level_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    return names


@pytest.mark.parametrize("path", sorted(DOMAIN_DIR.glob("*.py")), ids=lambda p: p.name)
def test_domain_imports_no_frameworks(path: Path) -> None:
    assert _top_level_imports(path) & FORBIDDEN_IN_DOMAIN == set()
