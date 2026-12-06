import math
from collections.abc import Sequence
from typing import Final

from social_downloader.domain.action import AudioSettings

REMUX_MULTIPLIER: Final = 1.1  # container overhead (cobalt's default argument)
AUDIO_OVERHEAD: Final = 1.1  # cobalt: estimateAudioMultiplier(...) * 1.1
GIF_MULTIPLIER: Final = 60.0  # cobalt: convertGif passes 60
WAV_KBPS: Final = 1411  # uncompressed CD audio, 44.1 kHz × 16 bit × 2 channels
REFERENCE_KBPS: Final = 128  # the bitrate cobalt assumes the source has


def audio_multiplier(audio: AudioSettings) -> float:
    if audio.format == "wav":
        return WAV_KBPS / REFERENCE_KBPS
    if audio.copy:
        return 1.0
    return int(audio.bitrate) / REFERENCE_KBPS


def estimate_length(sizes: Sequence[int | None], multiplier: float) -> int | None:
    known: list[int] = []
    for size in sizes:
        if size is None or size <= 0:
            return None
        known.append(size)  # mypy knows size is int here
    if not known:
        return None
    return math.floor(sum(known) * multiplier)
