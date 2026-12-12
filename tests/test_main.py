"""The entry point: `uv run social-downloader` or `python -m social_downloader`
(Phase 7, item 5a-2).

cobalt starts its server in core/api.js lines 350-374 (`app.listen` with
env.apiPort and env.listenAddress) and logs nothing per request. main() sets up
JSON logs first, then reads the settings, then runs uvicorn with its own logging
config off (log_config=None, so uvicorn's lines reach our JSON handler) and its
access log off (no IPs, no URLs, no tunnel keys in the logs; ADR 0022).

uvicorn.run and configure_logging are replaced by fakes, so no server starts and
the global logging setup stays untouched.
"""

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


def test_runs_our_app(calls: Calls) -> None:
    main_module.main()
    assert calls.run_args == (app,)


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
    # Any other option (workers, reload, ...) is a decision for an ADR.
    main_module.main()
    assert set(calls.run_kwargs) == {"host", "port", "log_config", "access_log"}


def test_logging_is_set_up_before_the_server_starts(calls: Calls) -> None:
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
