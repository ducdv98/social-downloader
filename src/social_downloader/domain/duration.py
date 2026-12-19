from typing import Final, Literal

# cobalt's default for DURATION_LIMIT (core/env.js:89), in seconds (3 hours).
DEFAULT_DURATION_LIMIT_SECONDS: Final = 10800

type DurationUnit = Literal["seconds", "milliseconds"]


def is_too_long(
    duration: float,
    limit_seconds: int,
    *,
    unit: DurationUnit = "seconds",
) -> bool:
    """True when a duration is strictly above the limit (cobalt uses `>`).

    Services report seconds or milliseconds; the unit is named at the call site so
    nobody compares a Bilibili duration in milliseconds with a limit in seconds.
    """
    seconds = duration / 1000 if unit == "milliseconds" else duration
    return seconds > limit_seconds


def limit_in_minutes(limit_seconds: int) -> str:
    """The limit for the error context, as cobalt prints it.

    cobalt: `parseFloat((limit / 60).toFixed(2))`, so 10800 gives "180" and 90
    gives "1.5" (no trailing zeros).
    """
    return f"{round(limit_seconds / 60, 2):g}"
