"""audio_multiplier() and estimate_length(): the arithmetic behind the
Estimated-Content-Length header (Phase 6, item 5a).

cobalt: stream/shared.js lines 56-91 (`estimateTunnelLength`, `estimateAudioMultiplier`)
and the multipliers its callers pass in stream/ffmpeg.js (remux: the default 1.1,
convertAudio: `estimateAudioMultiplier(streamInfo) * 1.1`, convertGif: 60).

Pure functions: no network, no ffmpeg.
"""

from collections.abc import Sequence

import pytest

from social_downloader.domain.action import AudioSettings
from social_downloader.domain.estimate import (
    AUDIO_OVERHEAD,
    GIF_MULTIPLIER,
    REFERENCE_KBPS,
    REMUX_MULTIPLIER,
    WAV_KBPS,
    audio_multiplier,
    estimate_length,
)
from social_downloader.domain.options import AudioBitrate, OutputAudioFormat

# --- constants ----------------------------------------------------------------------

# (value, expected): cobalt's exact numbers.
CONSTANT_CASES = [
    pytest.param(REMUX_MULTIPLIER, 1.1, id="remux: estimateTunnelLength's default"),
    pytest.param(AUDIO_OVERHEAD, 1.1, id="audio: convertAudio's * 1.1"),
    pytest.param(GIF_MULTIPLIER, 60.0, id="gif: convertGif passes 60"),
    pytest.param(WAV_KBPS, 1411, id="wav: 44.1 kHz x 16 bit x 2 channels"),
    pytest.param(REFERENCE_KBPS, 128, id="the bitrate cobalt assumes for the source"),
]


@pytest.mark.parametrize(("value", "expected"), CONSTANT_CASES)
def test_constants(value: float, expected: float) -> None:
    assert value == expected


# --- audio_multiplier ---------------------------------------------------------------
#
# Every expected value is exact in binary floating point (a division by 128 is a
# power of two), so == is safe here.

# (format, bitrate, copy, expected)
AUDIO_CASES = [
    pytest.param("mp3", "128", False, 1.0, id="128 kbps is the reference"),
    pytest.param("mp3", "320", False, 2.5, id="mp3 320"),
    pytest.param("mp3", "256", False, 2.0, id="mp3 256"),
    pytest.param("ogg", "96", False, 0.75, id="ogg 96"),
    pytest.param("opus", "64", False, 0.5, id="opus 64"),
    pytest.param("mp3", "8", False, 0.0625, id="mp3 8"),
    pytest.param("m4a", "128", True, 1.0, id="copy: the bitrate is ignored"),
    pytest.param("m4a", "320", True, 1.0, id="copy with 320 is still 1"),
    pytest.param("opus", "8", True, 1.0, id="copy with 8 is still 1"),
    pytest.param("wav", "128", False, 1411 / 128, id="wav"),
    pytest.param("wav", "8", False, 1411 / 128, id="wav ignores the bitrate"),
    pytest.param("wav", "128", True, 1411 / 128, id="wav is checked before copy"),
]


@pytest.mark.parametrize(("fmt", "bitrate", "copy", "expected"), AUDIO_CASES)
def test_audio_multiplier(
    fmt: OutputAudioFormat, bitrate: AudioBitrate, copy: bool, expected: float
) -> None:
    audio = AudioSettings(format=fmt, bitrate=bitrate, copy=copy)
    assert audio_multiplier(audio) == expected


# --- estimate_length ----------------------------------------------------------------
#
# Rule: every size must be a positive int, otherwise there is no estimate (None).
# cobalt's reducer `cur <= 0 ? acc * 2 : acc + cur` meant to guess a missing size,
# but a failed probe is `undefined`, `undefined <= 0` is false, and the sum becomes
# NaN, so cobalt answers -1 too. It only doubles for `content-length: 0` in the
# second position; we don't (the rows marked "cobalt: ...").

# (sizes, multiplier, expected)
ESTIMATE_CASES = [
    pytest.param([1000], 1.1, 1100, id="one input x 1.1"),
    pytest.param([1000, 500], 1.1, 1650, id="merge: the sizes are added"),
    pytest.param([999], 1.1, 1098, id="floors 1098.9 down, not to the nearest"),
    pytest.param([1], 1.1, 1, id="tiny"),
    pytest.param([2_000_000], 60.0, 120_000_000, id="gif x 60"),
    pytest.param([3_000_000], 2.5 * 1.1, 8_250_000, id="mp3 320"),
    pytest.param([1000], 0.0625 * 1.1, 68, id="mp3 8: smaller than the source"),
    pytest.param([1_000_000], 1411 / 128 * 1.1, 12_125_781, id="wav"),
    pytest.param([], 1.1, None, id="no input"),
    pytest.param([None], 1.1, None, id="the probe failed"),
    pytest.param([1000, None], 1.1, None, id="audio probe failed (cobalt: -1)"),
    pytest.param([None, 1000], 1.1, None, id="video probe failed (cobalt: -1)"),
    pytest.param([None, None], 1.1, None, id="both probes failed"),
    pytest.param([0], 1.1, None, id="content-length 0"),
    pytest.param([1000, 0], 1.1, None, id="zero second (cobalt doubles: 2200)"),
    pytest.param([0, 1000], 1.1, None, id="zero first (cobalt: 1100)"),
    pytest.param([-5], 1.1, None, id="negative"),
    pytest.param([1000, -5], 1.1, None, id="one negative"),
]


@pytest.mark.parametrize(("sizes", "multiplier", "expected"), ESTIMATE_CASES)
def test_estimate_length(
    sizes: Sequence[int | None], multiplier: float, expected: int | None
) -> None:
    assert estimate_length(sizes, multiplier) == expected


def test_estimate_is_an_int_not_a_float() -> None:
    # 1100.0 == 1100 is True, so the table above can't see the type. The header
    # must say "1100", not "1100.0".
    result = estimate_length([1000], 1.1)
    assert type(result) is int


def test_estimate_accepts_a_tuple() -> None:
    # asyncio.gather returns a list, but the signature says Sequence.
    assert estimate_length((1000, 500), 1.1) == 1650
