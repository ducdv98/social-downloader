"""The entry point: `uv run social-downloader` or `python -m social_downloader`
(Phase 7, item 5a-2; workers in Phase 8, item 3c; TCP_NODELAY in Phase 8, item 4).

cobalt starts its server in core/api.js lines 350-374 (`app.listen` with
env.apiPort and env.listenAddress) and logs nothing per request. main() sets up
JSON logs first, then reads the settings, then runs uvicorn with its own logging
config off (log_config=None, so uvicorn's lines reach our JSON handler) and its
access log off (no IPs, no URLs, no tunnel keys in the logs; ADR 0022).

Several workers (ADR 0028): cobalt forks API_INSTANCE_COUNT - 1 extra processes
with node:cluster (misc/cluster.js lines 24-27). uvicorn spawns its workers: each
one is a fresh interpreter that imports the app from a "module:name" string, so
the config names APP_FACTORY instead of the app object, and the factory sets up
logging inside every worker, where main() never runs.

TCP_NODELAY (ADR 0028, item 4 amendment): with workers > 1, uvicorn.run binds the
socket with `socket.socket(family=family)`, so `sock.proto` is 0 and asyncio's
`_set_nodelay` (asyncio/base_events.py, `sock.proto == socket.IPPROTO_TCP`) skips
every accepted connection. Nagle's algorithm then holds the response body until
the client's delayed ACK, about 40 ms per request on a reused connection (found by
the load check on 2026-12-14: 43.8 ms with 2 workers, 0.3 ms with 1). Node turns
Nagle off by default (`http.createServer`'s `noDelay: true`), so cobalt never
needed this. main() now does uvicorn.run's last steps itself: build_config, then
serve, which binds the socket through bind_listener with TCP_NODELAY on. Accepted
sockets inherit the option from the listening socket.

configure_logging, serve, Multiprocess and uvicorn.Server are replaced by fakes,
so no server starts. Building a uvicorn.Config changes the uvicorn loggers, so an
autouse fixture puts them back. The tests that need the real thing run in a fresh
interpreter, which is what a spawned worker is.
"""

import importlib
import json
import logging
import os
import socket
import subprocess
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
import uvicorn.supervisors
from pydantic import ValidationError
from uvicorn.config import STARTUP_FAILURE

import social_downloader.__main__ as main_module
from social_downloader.api.app import app
from social_downloader.api.settings import Settings

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"

# What several workers need (Settings._instances_share_state).
SHARED_STATE = {
    "API_REDIS_URL": "redis://redis:6379/0",
    "TUNNEL_HMAC_KEY": "long-enough-secret-value-0123456789",
    "RATE_SALT": "rate-salt-long-enough-0123456789abcd",
}

UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


@pytest.fixture(autouse=True)
def _restore_uvicorn_loggers() -> Iterator[None]:
    """uvicorn.Config() runs its configure_logging, which empties the
    uvicorn.access handlers and turns off its propagation (access_log=False).
    Put every uvicorn logger back, so other test modules see what they expect."""
    saved = [
        (logger, list(logger.handlers), logger.propagate, logger.level)
        for logger in map(logging.getLogger, UVICORN_LOGGERS)
    ]
    yield
    for logger, handlers, propagate, level in saved:
        logger.handlers = handlers
        logger.propagate = propagate
        logger.setLevel(level)


class Calls:
    """Records the fakes' calls in order, with the config main() passes to serve."""

    def __init__(self) -> None:
        self.order: list[str] = []
        self.config: uvicorn.Config | None = None

    def configure_logging(self) -> None:
        self.order.append("configure_logging")

    def serve(self, config: uvicorn.Config) -> None:
        self.order.append("serve")
        self.config = config

    @property
    def served(self) -> uvicorn.Config:
        assert self.config is not None, "main() did not call serve()"
        return self.config


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    calls = Calls()
    # Patch the names main() looks up in its own module: configure_logging was
    # imported into __main__.py, and serve is defined there.
    monkeypatch.setattr(main_module, "configure_logging", calls.configure_logging)
    monkeypatch.setattr(main_module, "serve", calls.serve)
    return calls


def _share_state(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in SHARED_STATE.items():
        monkeypatch.setenv(name, value)


def _config(workers: int = 1, port: int = 0) -> uvicorn.Config:
    return uvicorn.Config(
        main_module.APP_FACTORY,
        factory=True,
        workers=workers,
        host="127.0.0.1",
        port=port,
        log_config=None,
        access_log=False,
    )


def _nodelay(sock: socket.socket) -> bool:
    return sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY) != 0


# --- main() -----------------------------------------------------------------------


def test_logging_is_set_up_before_the_server_starts(calls: Calls) -> None:
    # main() sets up the parent's logging; the factory is uvicorn's to call.
    main_module.main()
    assert calls.order == ["configure_logging", "serve"]


def test_serves_the_config_built_from_the_settings(calls: Calls) -> None:
    main_module.main()
    config = calls.served
    assert config.app == main_module.APP_FACTORY
    assert config.factory is True
    assert config.workers == 1
    assert (config.host, config.port) == ("0.0.0.0", 9000)
    assert config.log_config is None
    assert config.access_log is False


def test_reads_the_worker_count_from_the_environment(
    calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    _share_state(monkeypatch)
    monkeypatch.setenv("API_INSTANCE_COUNT", "3")
    main_module.main()
    assert calls.served.workers == 3


def test_reads_the_port_and_address_from_the_environment(
    calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("API_PORT", "8080")
    monkeypatch.setenv("API_LISTEN_ADDRESS", "127.0.0.1")
    main_module.main()
    assert (calls.served.host, calls.served.port) == ("127.0.0.1", 8080)


def test_several_workers_without_shared_state_stop_before_the_server_starts(
    calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("API_INSTANCE_COUNT", "2")
    with pytest.raises(ValidationError, match="API_INSTANCE_COUNT above 1 needs"):
        main_module.main()
    assert calls.order == ["configure_logging"]


def test_a_bad_setting_stops_before_the_server_starts(
    calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("API_PORT", "abc")
    with pytest.raises(ValidationError, match="api_port"):
        main_module.main()
    # Logging is ready first, so the failure can be logged; the server never runs.
    assert calls.order == ["configure_logging"]


def test_main_no_longer_calls_uvicorn_run(
    calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    # uvicorn.run binds a socket without TCP_NODELAY when workers > 1; serve()
    # replaces it for every worker count.
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("main() called uvicorn.run")

    monkeypatch.setattr(uvicorn, "run", refuse)
    main_module.main()
    assert calls.order == ["configure_logging", "serve"]


# --- build_config() ---------------------------------------------------------------


def test_build_config_names_the_worker_factory_by_its_import_string() -> None:
    # uvicorn refuses an app object with workers > 1 ("You must pass the
    # application as an import string", uvicorn/main.py lines 614-618), so one
    # code path for every count: always the string, always factory=True.
    config = main_module.build_config(Settings())
    assert config.app == main_module.APP_FACTORY
    assert config.factory is True


def test_build_config_one_worker_by_default() -> None:
    # cobalt: instanceCount defaults to 1 (core/env.js line 113).
    assert main_module.build_config(Settings()).workers == 1


def test_build_config_takes_the_worker_count(monkeypatch: pytest.MonkeyPatch) -> None:
    _share_state(monkeypatch)
    monkeypatch.setenv("API_INSTANCE_COUNT", "4")
    assert main_module.build_config(Settings()).workers == 4


def test_build_config_ignores_web_concurrency(monkeypatch: pytest.MonkeyPatch) -> None:
    # uvicorn.Config reads WEB_CONCURRENCY only when workers is None; we always
    # pass the setting, so API_INSTANCE_COUNT is the one place that decides.
    monkeypatch.setenv("WEB_CONCURRENCY", "8")
    assert main_module.build_config(Settings()).workers == 1


def test_build_config_listens_on_cobalts_default_port_on_every_interface() -> None:
    # cobalt: apiPort = env.API_PORT || 9000 (core/env.js line 64).
    config = main_module.build_config(Settings())
    assert (config.host, config.port) == ("0.0.0.0", 9000)


def test_build_config_takes_the_port_and_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("API_PORT", "8080")
    monkeypatch.setenv("API_LISTEN_ADDRESS", "127.0.0.1")
    config = main_module.build_config(Settings())
    assert (config.host, config.port) == ("127.0.0.1", 8080)


def test_build_config_keeps_uvicorn_hands_off_logging() -> None:
    # Without log_config=None, uvicorn applies its own dictConfig (text lines,
    # its own handlers, no propagation), and its lines skip our JSON handler.
    assert main_module.build_config(Settings()).log_config is None


def test_build_config_turns_the_access_log_off() -> None:
    # The access line holds the client IP and the full query string, which for
    # GET /tunnel includes `sec` and `iv`, the tunnel's decryption key.
    assert main_module.build_config(Settings()).access_log is False


def test_build_config_sets_only_the_expected_options() -> None:
    # Any other option (reload, timeout_keep_alive, ...) is a decision for an
    # ADR. Compare every attribute with a default Config. A fresh interpreter,
    # because a default Config applies uvicorn's own dictConfig to the loggers.
    code = (
        "import json, uvicorn\n"
        "from social_downloader.__main__ import APP_FACTORY, build_config\n"
        "from social_downloader.api.settings import Settings\n"
        "ours = vars(build_config(Settings()))\n"
        "default = vars(uvicorn.Config(APP_FACTORY))\n"
        "print(json.dumps(sorted(k for k in default if default[k] != ours[k])))\n"
    )
    env = {k: v for k, v in os.environ.items() if k != "WEB_CONCURRENCY"}
    env |= SHARED_STATE | {"API_INSTANCE_COUNT": "3", "API_PORT": "8080"}
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
        env=env,
    )
    assert json.loads(result.stdout.splitlines()[-1]) == [
        "access_log",
        "factory",
        "host",
        "log_config",
        "port",
        "workers",
    ]


# --- bind_listener() -------------------------------------------------------------


@pytest.fixture
def listener() -> Iterator[socket.socket]:
    sock = main_module.bind_listener(_config(workers=2))
    yield sock
    sock.close()


def test_uvicorn_alone_binds_a_socket_without_tcp_nodelay() -> None:
    # The bug this step fixes. If a uvicorn upgrade makes this test fail, uvicorn
    # sets the option itself and bind_listener may no longer be needed.
    sock = _config(workers=2).bind_socket()
    try:
        assert sock.proto == 0
        assert not _nodelay(sock)
    finally:
        sock.close()


def test_bind_listener_turns_on_tcp_nodelay(listener: socket.socket) -> None:
    assert _nodelay(listener)


def test_an_accepted_connection_inherits_tcp_nodelay(listener: socket.socket) -> None:
    # The fix relies on this: asyncio accepts the connections inside the workers,
    # where we can't reach them, and each one copies the listener's option.
    listener.listen()
    with socket.create_connection(listener.getsockname()[:2], timeout=5):
        accepted, _ = listener.accept()
        with accepted:
            assert _nodelay(accepted)


def test_bind_listener_keeps_what_uvicorn_sets(listener: socket.socket) -> None:
    # bind_socket's own work stays: the address, SO_REUSEADDR (a restart can bind
    # again at once), and inheritable (spawned workers receive the socket).
    assert listener.getsockname()[0] == "127.0.0.1"
    assert listener.getsockname()[1] > 0
    assert listener.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR) != 0
    assert listener.get_inheritable()
    assert listener.type == socket.SOCK_STREAM


def test_bind_listener_works_for_ipv6() -> None:
    config = uvicorn.Config(
        main_module.APP_FACTORY, host="::1", port=0, log_config=None
    )
    try:
        sock = main_module.bind_listener(config)
    except SystemExit:  # bind_socket exits when ::1 can't be bound
        pytest.skip("no IPv6 loopback on this machine")
    try:
        assert sock.family == socket.AF_INET6
        assert _nodelay(sock)
    finally:
        sock.close()


# --- serve() ----------------------------------------------------------------------


class FakeSupervisor:
    """Stands in for uvicorn.supervisors.Multiprocess and uvicorn.Server, and
    records what serve() does with them, in order."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        started: bool = True,
        interrupt: bool = False,
    ) -> None:
        self.order: list[str] = []
        self.socket = socket.socket()
        self.bound_config: uvicorn.Config | None = None
        self.multiprocess_args: tuple[uvicorn.Config, list[socket.socket]] | None = None
        self.server_config: uvicorn.Config | None = None
        self.server_sockets: list[socket.socket] | None = None
        fake = self

        def bind_listener(config: uvicorn.Config) -> socket.socket:
            fake.order.append("bind_listener")
            fake.bound_config = config
            return fake.socket

        class Multiprocess:
            def __init__(
                self, config: uvicorn.Config, sockets: list[socket.socket]
            ) -> None:
                fake.order.append("Multiprocess")
                fake.multiprocess_args = (config, sockets)

            def run(self) -> None:
                fake.order.append("Multiprocess.run")

        class Server:
            def __init__(self, config: uvicorn.Config) -> None:
                fake.order.append("Server")
                fake.server_config = config
                self.started = False

            def run(self, sockets: list[socket.socket] | None = None) -> None:
                fake.order.append("Server.run")
                fake.server_sockets = sockets
                self.started = started
                if interrupt:
                    raise KeyboardInterrupt

        monkeypatch.setattr(main_module, "bind_listener", bind_listener)
        monkeypatch.setattr(main_module, "Multiprocess", Multiprocess)
        monkeypatch.setattr(uvicorn, "Server", Server)

    def close(self) -> None:
        self.socket.close()


@pytest.fixture
def supervisor(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeSupervisor]:
    fake = FakeSupervisor(monkeypatch)
    yield fake
    fake.close()


@pytest.mark.parametrize("workers", [2, 3])
def test_serve_several_workers_through_the_supervisor(
    supervisor: FakeSupervisor, workers: int
) -> None:
    config = _config(workers=workers)
    main_module.serve(config)
    assert supervisor.order == ["bind_listener", "Multiprocess", "Multiprocess.run"]
    assert supervisor.bound_config is config
    assert supervisor.multiprocess_args == (config, [supervisor.socket])


def test_the_workers_start_with_a_metrics_directory(
    supervisor: FakeSupervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Spawned workers inherit PROMETHEUS_MULTIPROC_DIR, so their counters go to files
    # that /metrics adds up (ADR 0043). The directory is gone when serving ends.
    seen: list[str | None] = []

    class Spy:
        def __init__(
            self, config: uvicorn.Config, sockets: list[socket.socket]
        ) -> None:
            pass

        def run(self) -> None:
            seen.append(os.environ.get("PROMETHEUS_MULTIPROC_DIR"))

    monkeypatch.setattr(main_module, "Multiprocess", Spy)
    monkeypatch.delenv("PROMETHEUS_MULTIPROC_DIR", raising=False)
    main_module.serve(_config(workers=2))
    assert seen[0] is not None
    assert not Path(seen[0]).exists()
    assert "PROMETHEUS_MULTIPROC_DIR" not in os.environ


def test_one_worker_needs_no_metrics_directory(
    supervisor: FakeSupervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PROMETHEUS_MULTIPROC_DIR", raising=False)
    main_module.serve(_config(workers=1))
    assert "PROMETHEUS_MULTIPROC_DIR" not in os.environ


def test_serve_one_worker_on_our_socket(supervisor: FakeSupervisor) -> None:
    # One worker uses the same socket, so the option never depends on
    # asyncio's proto check.
    config = _config(workers=1)
    main_module.serve(config)
    assert supervisor.order == ["bind_listener", "Server", "Server.run"]
    assert supervisor.bound_config is config
    assert supervisor.server_config is config
    assert supervisor.server_sockets == [supervisor.socket]


def test_serve_exits_with_startup_failure_when_the_server_never_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # uvicorn.run's last lines: a failed lifespan (say, the Redis ping) leaves
    # server.started False, and the process exits with 3, so Docker sees it.
    fake = FakeSupervisor(monkeypatch, started=False)
    try:
        with pytest.raises(SystemExit) as caught:
            main_module.serve(_config(workers=1))
    finally:
        fake.close()
    assert caught.value.code == STARTUP_FAILURE == 3


def test_serve_swallows_ctrl_c_after_a_clean_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # uvicorn's Server catches SIGINT, shuts down, then raises the signal again;
    # uvicorn.run catches the KeyboardInterrupt, and so does serve().
    fake = FakeSupervisor(monkeypatch, started=True, interrupt=True)
    try:
        main_module.serve(_config(workers=1))
    finally:
        fake.close()
    assert fake.order == ["bind_listener", "Server", "Server.run"]


def test_serve_ctrl_c_before_the_server_started_is_a_startup_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeSupervisor(monkeypatch, started=False, interrupt=True)
    try:
        with pytest.raises(SystemExit) as caught:
            main_module.serve(_config(workers=1))
    finally:
        fake.close()
    assert caught.value.code == STARTUP_FAILURE


def test_serve_uses_uvicorns_supervisor() -> None:
    # The name serve() calls is uvicorn's own Multiprocess (not documented, but
    # in uvicorn.supervisors.__all__; ADR 0028, item 4 amendment).
    # vars(): mypy --strict refuses `main_module.Multiprocess`, an imported name
    # that __main__.py doesn't re-export.
    assert vars(main_module)["Multiprocess"] is uvicorn.supervisors.Multiprocess
    assert "Multiprocess" in uvicorn.supervisors.__all__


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
