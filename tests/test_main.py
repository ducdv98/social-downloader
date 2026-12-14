"""The entry point: `uv run social-downloader` or `python -m social_downloader`
(Phase 7, item 5a-2; workers in Phase 8, item 3c).

cobalt starts its server in core/api.js lines 350-374 (`app.listen` with
env.apiPort and env.listenAddress) and logs nothing per request. main() sets up
JSON logs first, then reads the settings, then runs uvicorn with its own logging
config off (log_config=None, so uvicorn's lines reach our JSON handler) and its
access log off (no IPs, no URLs, no tunnel keys in the logs; ADR 0022).

Several workers (ADR 0028): cobalt forks API_INSTANCE_COUNT - 1 extra processes
with node:cluster (misc/cluster.js lines 24-27). uvicorn spawns its workers: each
one is a fresh interpreter that imports the app from a "module:name" string, so
main() passes APP_FACTORY instead of the app object, and the factory sets up
logging inside every worker, where main() never runs.

uvicorn.run and configure_logging are replaced by fakes, so no server starts and
the global logging setup stays untouched. The tests that need the real thing run
in a fresh interpreter, which is what a spawned worker is.
"""

import importlib
import json
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from pydantic import ValidationError

import social_downloader.__main__ as main_module
from social_downloader.api.app import app

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"

# What several workers need (Settings._instances_share_state).
SHARED_STATE = {
    "API_REDIS_URL": "redis://redis:6379/0",
    "TUNNEL_HMAC_KEY": "long-enough-secret-value-0123456789",
    "RATE_SALT": "rate-salt-long-enough-0123456789abcd",
}


class Calls:
    """Records the fakes' calls in order, with uvicorn.run's arguments."""

    def __init__(self) -> None:
        self.order: list[str] = []
        self.run_args: tuple[Any, ...] = ()
        self.run_kwargs: dict[str, Any] = {}

    def configure_logging(self) -> None:
        self.order.append("configure_logging")

    def run(self, *args: Any, **kwargs: Any) -> None:
        self.order.append("uvicorn.run")
        self.run_args = args
        self.run_kwargs = kwargs


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    calls = Calls()
    # Patch the names main() looks up: configure_logging was imported into
    # __main__.py, and uvicorn.run is read from the uvicorn module at call time.
    monkeypatch.setattr(main_module, "configure_logging", calls.configure_logging)
    monkeypatch.setattr(uvicorn, "run", calls.run)
    return calls


def _share_state(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in SHARED_STATE.items():
        monkeypatch.setenv(name, value)


# --- main() -----------------------------------------------------------------------


def test_runs_the_worker_factory_by_its_import_string(calls: Calls) -> None:
    # uvicorn refuses an app object with workers > 1 ("You must pass the
    # application as an import string", uvicorn/main.py lines 614-618), so one
    # code path for every count: always the string, always factory=True.
    main_module.main()
    assert calls.run_args == (main_module.APP_FACTORY,)
    assert calls.run_kwargs["factory"] is True


def test_one_worker_by_default(calls: Calls) -> None:
    # cobalt: instanceCount defaults to 1 (core/env.js line 113).
    main_module.main()
    assert calls.run_kwargs["workers"] == 1


def test_reads_the_worker_count_from_the_environment(
    calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    _share_state(monkeypatch)
    monkeypatch.setenv("API_INSTANCE_COUNT", "3")
    main_module.main()
    assert calls.run_kwargs["workers"] == 3


def test_several_workers_without_shared_state_stop_before_the_server_starts(
    calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("API_INSTANCE_COUNT", "2")
    with pytest.raises(ValidationError, match="API_INSTANCE_COUNT above 1 needs"):
        main_module.main()
    assert calls.order == ["configure_logging"]


def test_listens_on_cobalts_default_port_on_every_interface(calls: Calls) -> None:
    # cobalt: apiPort = env.API_PORT || 9000 (core/env.js line 64).
    main_module.main()
    assert calls.run_kwargs["host"] == "0.0.0.0"
    assert calls.run_kwargs["port"] == 9000


def test_reads_the_port_and_address_from_the_environment(
    calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("API_PORT", "8080")
    monkeypatch.setenv("API_LISTEN_ADDRESS", "127.0.0.1")
    main_module.main()
    assert calls.run_kwargs["host"] == "127.0.0.1"
    assert calls.run_kwargs["port"] == 8080


def test_uvicorn_keeps_its_hands_off_logging(calls: Calls) -> None:
    # Without log_config=None, uvicorn applies its own dictConfig (text lines,
    # its own handlers, no propagation), and its lines skip our JSON handler.
    main_module.main()
    assert "log_config" in calls.run_kwargs
    assert calls.run_kwargs["log_config"] is None


def test_the_access_log_is_off(calls: Calls) -> None:
    # The access line holds the client IP and the full query string, which for
    # GET /tunnel includes `sec` and `iv`, the tunnel's decryption key.
    main_module.main()
    assert calls.run_kwargs["access_log"] is False


def test_passes_only_the_expected_options(calls: Calls) -> None:
    # Any other option (reload, timeout_worker_healthcheck, ...) is a decision
    # for an ADR. factory and workers come from ADR 0028.
    main_module.main()
    assert set(calls.run_kwargs) == {
        "factory",
        "workers",
        "host",
        "port",
        "log_config",
        "access_log",
    }


def test_logging_is_set_up_before_the_server_starts(calls: Calls) -> None:
    # main() sets up the parent's logging; the factory is uvicorn's to call.
    main_module.main()
    assert calls.order == ["configure_logging", "uvicorn.run"]


def test_a_bad_setting_stops_before_the_server_starts(
    calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("API_PORT", "abc")
    with pytest.raises(ValidationError, match="api_port"):
        main_module.main()
    # Logging is ready first, so the failure can be logged; the server never runs.
    assert calls.order == ["configure_logging"]


# --- create_worker_app() ----------------------------------------------------------


def test_the_factory_string_names_create_worker_app() -> None:
    # A typo in the string only shows up when a worker starts, so check it here
    # the way uvicorn resolves it: import the module, then read the attribute.
    module_name, _, attribute = main_module.APP_FACTORY.partition(":")
    module = importlib.import_module(module_name)
    assert getattr(module, attribute) is main_module.create_worker_app


def test_the_factory_returns_our_app(calls: Calls) -> None:
    assert main_module.create_worker_app() is app


def test_the_factory_sets_up_logging(calls: Calls) -> None:
    # In a spawned worker, main() never ran, so nothing else would.
    main_module.create_worker_app()
    assert calls.order == ["configure_logging"]


def test_the_factory_reads_no_settings(
    calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Settings are the lifespan's job; a bad variable must fail there (one
    # place, one message), not in the factory.
    monkeypatch.setenv("API_PORT", "abc")
    assert main_module.create_worker_app() is app


def test_a_worker_logs_json_from_its_first_line() -> None:
    # What a spawned worker does, in a fresh interpreter: uvicorn's own
    # configure_logging (uvicorn/_subprocess.py, subprocess_started), then
    # config.load() calls our factory, then "Started server process"
    # (uvicorn/server.py lines 96-103). Without the factory's
    # configure_logging, this INFO line would be dropped.
    code = (
        "import logging\n"
        "from uvicorn.config import Config\n"
        "from social_downloader.__main__ import APP_FACTORY\n"
        "config = Config(\n"
        "    APP_FACTORY, factory=True, log_config=None, access_log=False\n"
        ")\n"
        "config.configure_logging()\n"
        "config.load()\n"
        "logging.getLogger('uvicorn.error').info('Started server process [%d]', 42)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    [line] = result.stdout.splitlines()
    record = json.loads(line)
    assert record["event"] == "Started server process [42]"
    assert record["logger"] == "uvicorn.error"
    assert record["level"] == "info"


def test_importing_the_entry_module_starts_nothing() -> None:
    # Each worker imports social_downloader.__main__ to find the factory. The
    # `if __name__ == "__main__"` guard keeps main() from running there, or
    # every worker would start a supervisor of its own.
    result = subprocess.run(
        [sys.executable, "-c", "import social_downloader.__main__"],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    assert result.stdout == ""
    assert result.stderr == ""


# --- packaging --------------------------------------------------------------------


def test_the_console_script_points_to_main() -> None:
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    scripts = project["project"]["scripts"]
    assert scripts == {"social-downloader": "social_downloader.__main__:main"}


def test_structlog_is_a_runtime_dependency() -> None:
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    names = [
        dep.split(">")[0].split("=")[0] for dep in project["project"]["dependencies"]
    ]
    assert "structlog" in names


def test_importing_a_submodule_does_not_load_the_app() -> None:
    # Python runs the package's __init__.py before any submodule. If main() and
    # its import of api.app lived there, `import social_downloader.domain.url`
    # would load the whole app (and api.app -> social_downloader -> api.app is a
    # circular import). A fresh interpreter, so this test's imports don't count.
    code = (
        "import sys, social_downloader.domain.url; "
        "print('social_downloader.api.app' in sys.modules)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "False"


def test_the_package_has_no_main_left_in_init() -> None:
    import social_downloader

    assert not hasattr(social_downloader, "main")
