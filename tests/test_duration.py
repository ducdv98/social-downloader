import pytest
from support import options

from social_downloader.api.settings import Settings
from social_downloader.domain.duration import (
    DEFAULT_DURATION_LIMIT_SECONDS,
    DurationUnit,
    is_too_long,
    limit_in_minutes,
)
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import Extractor, ExtractResult
from social_downloader.domain.url import Extracted
from social_downloader.services.resolve import resolve

# (duration, limit, unit, expected): only strictly above the limit is too long.
BOUNDARY_CASES = [
    pytest.param(10800, 10800, "seconds", False, id="seconds, at the limit"),
    pytest.param(10801, 10800, "seconds", True, id="seconds, one above"),
    pytest.param(10800.5, 10800, "seconds", True, id="fractional seconds"),
    pytest.param(10_800_000, 10800, "milliseconds", False, id="ms, at the limit"),
    pytest.param(10_800_001, 10800, "milliseconds", True, id="ms, one above"),
    pytest.param(0, 10800, "seconds", False, id="zero"),
]


@pytest.mark.parametrize(("duration", "limit", "unit", "expected"), BOUNDARY_CASES)
def test_is_too_long(
    duration: float, limit: int, unit: DurationUnit, expected: bool
) -> None:
    assert is_too_long(duration, limit, unit=unit) is expected


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(10800, "180"), (90, "1.5"), (100, "1.67"), (60, "1"), (1, "0.02")],
)
def test_limit_in_minutes_is_rounded_to_two_decimals(seconds: int, text: str) -> None:
    assert limit_in_minutes(seconds) == text


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param(None, 10800, id="unset"),
        pytest.param("600", 600, id="valid"),
        pytest.param(" 600 ", 600, id="spaces"),
        pytest.param("abc", 10800, id="not a number"),
        pytest.param("", 10800, id="empty"),
        pytest.param("0", 10800, id="zero"),
        pytest.param("-5", 10800, id="negative"),
    ],
)
def test_duration_limit_setting(
    monkeypatch: pytest.MonkeyPatch, value: str | None, expected: int
) -> None:
    if value is not None:
        monkeypatch.setenv("DURATION_LIMIT", value)
    assert Settings().duration_limit == expected
    assert DEFAULT_DURATION_LIMIT_SECONDS == 10800


class _TooLong:
    async def extract(self, params: dict[str, str], opts: object) -> ExtractError:
        return ExtractError(ErrorCode.CONTENT_TOO_LONG)


def test_resolve_adds_the_limit_in_minutes() -> None:
    import asyncio
    from dataclasses import replace

    extractors: dict[str, Extractor] = {"ok": _TooLong()}
    result = asyncio.run(
        resolve(
            Extracted("ok", {"id": "1"}),
            replace(options(), duration_limit=90),
            extractors,
        )
    )
    assert not isinstance(result, ExtractResult)
    assert result == ExtractError(ErrorCode.CONTENT_TOO_LONG, {"limit": "1.5"})
