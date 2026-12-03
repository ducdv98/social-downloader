"""services/resolve.py: pick the extractor, run it, add cobalt's error context.

cobalt: api/src/processing/match.js
  - no extractor for the host     → error.api.service.unsupported (no context)
  - r.error in a short list       → context { service: friendlyServiceName(host) }
  - anything else                 → passed on unchanged
"""

import asyncio

import pytest

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import (
    ExtractOptions,
    Extractor,
    ExtractResult,
)
from social_downloader.domain.url import Extracted
from social_downloader.services.resolve import resolve

OPTIONS = ExtractOptions(
    quality="1080",
    is_audio_only=False,
    full_audio=False,
    allow_h265=False,
    subtitle_lang=None,
)
EXTRACTED = Extracted("streamable", {"id": "p9cln4"})
RESULT = ExtractResult(
    url="https://cdn.example/v.mp4",
    filename="streamable_p9cln4_1157x720.mp4",
    audio_filename="streamable_p9cln4_audio",
)


class FakeExtractor:
    """Returns a fixed answer and remembers every call."""

    def __init__(self, answer: ExtractResult | ExtractError) -> None:
        self.answer = answer
        self.calls: list[tuple[dict[str, str], ExtractOptions]] = []

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        self.calls.append((params, options))
        return self.answer


def _run(
    extractors: dict[str, Extractor], extracted: Extracted = EXTRACTED
) -> ExtractResult | ExtractError:
    return asyncio.run(resolve(extracted, OPTIONS, extractors))


# (what the extractor returns, what resolve returns)
ANSWER_CASES = [
    pytest.param(RESULT, RESULT, id="success passes through"),
    pytest.param(
        ExtractError(ErrorCode.FETCH_FAIL),
        ExtractError(ErrorCode.FETCH_FAIL, {"service": "streamable"}),
        id="fetch.fail gets service context",
    ),
    pytest.param(
        ExtractError(ErrorCode.FETCH_EMPTY),
        ExtractError(ErrorCode.FETCH_EMPTY),
        id="fetch.empty stays without context",
    ),
]


@pytest.mark.parametrize(("answer", "expected"), ANSWER_CASES)
def test_resolve_answers(
    answer: ExtractResult | ExtractError, expected: ExtractResult | ExtractError
) -> None:
    assert _run({"streamable": FakeExtractor(answer)}) == expected


def test_no_extractor_gives_service_unsupported() -> None:
    # twitter routes fine (Phase 1) but has no extractor until Phase 4
    result = _run({"streamable": FakeExtractor(RESULT)}, Extracted("twitter", {}))
    assert result == ExtractError(ErrorCode.SERVICE_UNSUPPORTED)


def test_empty_registry_gives_service_unsupported() -> None:
    assert _run({}) == ExtractError(ErrorCode.SERVICE_UNSUPPORTED)


def test_extractor_gets_params_and_options() -> None:
    fake = FakeExtractor(RESULT)
    _run({"streamable": fake})
    assert fake.calls == [({"id": "p9cln4"}, OPTIONS)]


def test_only_the_matching_extractor_runs() -> None:
    streamable = FakeExtractor(RESULT)
    other = FakeExtractor(ExtractError(ErrorCode.FETCH_EMPTY))
    result = _run({"other": other, "streamable": streamable})
    assert result == RESULT
    assert len(streamable.calls) == 1
    assert other.calls == []


def test_extractor_error_is_not_changed_in_place() -> None:
    # ExtractError is frozen: resolve must build a new one for the context.
    original = ExtractError(ErrorCode.FETCH_FAIL)
    _run({"streamable": FakeExtractor(original)})
    assert original.context == {}
