"""JSON logs (Phase 7, item 5a-1).

cobalt has no logging library: it writes coloured text with console.log
(misc/console-text.js) and never logs a request, because of its zero-log policy
(web/i18n/en/about/general.md line 36). We keep the policy and write JSON lines
instead, so a log collector can filter on fields (ADR 0022).

configure_logging changes global state (the root logger and structlog's config),
so an autouse fixture puts everything back after each test. Without it, the
handler from one test would stay on the root logger, and pytest's own log
capture would be gone for every test that runs later.
"""

import io
import json
import logging
from collections.abc import Iterator
from datetime import datetime, timedelta

import pytest
import structlog
from structlog.testing import capture_logs

from social_downloader.infra.logs import LOG_LEVEL, QUIET_LOGGERS, configure_logging

LOGGER_NAME = "social_downloader.test"


@pytest.fixture(autouse=True)
def _restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    handlers = root.handlers[:]
    level = root.level
    quiet_levels = {name: logging.getLogger(name).level for name in QUIET_LOGGERS}
    yield
    root.handlers = handlers
    root.setLevel(level)
    for name, quiet_level in quiet_levels.items():
        logging.getLogger(name).setLevel(quiet_level)
    structlog.reset_defaults()


def configure() -> io.StringIO:
    stream = io.StringIO()
    configure_logging(stream=stream)
    return stream


def lines(stream: io.StringIO) -> list[dict[str, object]]:
    """Every line must be one JSON object; json.loads fails the test otherwise."""
    return [json.loads(line) for line in stream.getvalue().splitlines()]


# --- constants --------------------------------------------------------------------


def test_the_level_is_info() -> None:
    assert LOG_LEVEL == logging.INFO


def test_httpx_and_httpcore_are_the_quiet_loggers() -> None:
    # httpx logs every request at INFO with its full URL (httpx/_client.py line
    # 1025), and that URL is the media the user asked for.
    assert QUIET_LOGGERS == ("httpx", "httpcore")


# --- our own events (structlog) ---------------------------------------------------


def test_an_event_is_one_json_line_with_its_fields() -> None:
    stream = configure()
    structlog.stdlib.get_logger(LOGGER_NAME).info("thing.happened", count=3)

    [line] = lines(stream)
    timestamp = line.pop("timestamp")
    assert isinstance(timestamp, str)
    assert line == {
        "event": "thing.happened",
        "count": 3,
        "level": "info",
        "logger": LOGGER_NAME,
    }


def test_the_timestamp_is_iso_8601_in_utc() -> None:
    stream = configure()
    structlog.stdlib.get_logger(LOGGER_NAME).info("thing.happened")

    [line] = lines(stream)
    timestamp = line["timestamp"]
    assert isinstance(timestamp, str)
    assert timestamp.endswith("Z")
    assert datetime.fromisoformat(timestamp).utcoffset() == timedelta(0)


@pytest.mark.parametrize("level", ["info", "warning", "error", "critical"])
def test_each_level_from_info_up_is_written(level: str) -> None:
    stream = configure()
    getattr(structlog.stdlib.get_logger(LOGGER_NAME), level)("thing.happened")

    [line] = lines(stream)
    assert line["level"] == level


def test_debug_is_hidden() -> None:
    stream = configure()
    structlog.stdlib.get_logger(LOGGER_NAME).debug("thing.happened")
    assert stream.getvalue() == ""


def test_an_exception_stays_in_one_line() -> None:
    stream = configure()
    # Raised and caught, like the reload loop's error: an exception that was
    # never raised has no traceback, only its "Type: message" line.
    try:
        raise FileNotFoundError("gone")
    except FileNotFoundError as error:
        structlog.stdlib.get_logger(LOGGER_NAME).warning("thing.failed", exc_info=error)

    [line] = lines(stream)
    exception = line["exception"]
    assert isinstance(exception, str)
    assert exception.startswith("Traceback")
    assert "FileNotFoundError: gone" in exception
    # format_exc_info replaced exc_info with the text; the raw value is gone.
    assert "exc_info" not in line


# --- records from standard logging (uvicorn, httpx, ...) -------------------------


def test_a_standard_logging_record_has_the_same_shape() -> None:
    # uvicorn logs with the standard library; its lines must look like ours.
    stream = configure()
    logging.getLogger("uvicorn.error").info("Started server process [%d]", 42)

    [line] = lines(stream)
    timestamp = line.pop("timestamp")
    assert isinstance(timestamp, str)
    assert line == {
        "event": "Started server process [42]",
        "level": "info",
        "logger": "uvicorn.error",
    }


def test_a_standard_logging_exception_stays_in_one_line() -> None:
    stream = configure()
    try:
        raise ValueError("broken")
    except ValueError:
        logging.getLogger("uvicorn.error").exception("Exception in ASGI application")

    [line] = lines(stream)
    assert line["level"] == "error"
    exception = line["exception"]
    assert isinstance(exception, str)
    assert "ValueError: broken" in exception


def test_standard_logging_debug_is_hidden() -> None:
    stream = configure()
    logging.getLogger("uvicorn.error").debug("noise")
    assert stream.getvalue() == ""


@pytest.mark.parametrize("name", QUIET_LOGGERS)
def test_a_quiet_logger_hides_info(name: str) -> None:
    stream = configure()
    logging.getLogger(name).info(
        'HTTP Request: GET https://cdn.example.com/video.mp4 "HTTP/1.1 200 OK"'
    )
    assert stream.getvalue() == ""


@pytest.mark.parametrize("name", QUIET_LOGGERS)
def test_a_quiet_logger_still_shows_warnings(name: str) -> None:
    stream = configure()
    logging.getLogger(name).warning("something is wrong")

    [line] = lines(stream)
    assert line["logger"] == name


# --- setup ------------------------------------------------------------------------


def test_the_root_logger_gets_one_handler_and_the_level() -> None:
    configure()
    root = logging.getLogger()
    assert len(root.handlers) == 1
    assert root.level == LOG_LEVEL


def test_calling_twice_does_not_write_lines_twice() -> None:
    first = configure()
    second = configure()
    structlog.stdlib.get_logger(LOGGER_NAME).info("thing.happened")

    assert len(logging.getLogger().handlers) == 1
    assert first.getvalue() == ""  # the old handler was replaced, not kept
    assert len(lines(second)) == 1


def test_writes_to_stdout_by_default(capsys: pytest.CaptureFixture[str]) -> None:
    # sys.stdout is read when the function runs, so pytest's capture sees it.
    configure_logging()
    structlog.stdlib.get_logger(LOGGER_NAME).info("thing.happened")

    out = capsys.readouterr().out
    [line] = [json.loads(text) for text in out.splitlines()]
    assert line["event"] == "thing.happened"


def test_a_logger_already_used_still_follows_a_later_config() -> None:
    # A module-level `logger` (key_source.py makes one at import) is used under
    # one config and must still follow the next one, such as capture_logs() in
    # tests. With cache_logger_on_first_use=True it would keep the processors it
    # saw first, and this event would go to the stream instead of `captured`.
    stream = configure()
    logger = structlog.stdlib.get_logger(LOGGER_NAME)
    logger.info("first.use")

    with capture_logs() as captured:
        logger.info("second.use")

    assert [line["event"] for line in lines(stream)] == ["first.use"]
    assert captured == [{"event": "second.use", "log_level": "info"}]
