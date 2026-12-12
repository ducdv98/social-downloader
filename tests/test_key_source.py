"""Loading the API key file (Phase 7, item 3c-2 and 3c-3).

cobalt: security/api-keys.js lines 143-180 (`updateKeys`, `loadRemoteKeys`,
`loadLocalKeys`, `wrapLoad`) and 239-252 (`setup`). It reads `API_KEY_URL` from
disk (`file:`) or with `fetch`, reloads a file when it changes and a URL every
`keyReloadInterval` (900 s), and only logs a failed load, even the first one.

Our deviations (ADR 0020): the first load must succeed or the server does not
start; both kinds of source reload on a timer; a remote answer that is not 2xx
is an error instead of a key file.

Async code runs through asyncio.run, like the rest of the suite (no
pytest-asyncio).
"""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping, MutableMapping
from contextlib import suppress
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

import social_downloader.api.app as app_module
from social_downloader.api.app import lifespan
from social_downloader.domain.apikey import ApiKey, KeyFileError
from social_downloader.domain.url import SERVICES
from social_downloader.infra.key_source import (
    KEY_LOAD_ERRORS,
    KEY_RELOAD_INTERVAL_SECONDS,
    load_keys,
    read_key_source,
    reload_keys_forever,
)

KEY = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
OTHER_KEY = "11111111-2222-3333-4444-555555555555"

KEYS_URL = "https://keys.example.com/keys.json"
MOVED_URL = "https://cdn.example.com/keys-v2.json"

# A fixed set, so these tests don't change when a new extractor is added.
ALL_SERVICES = frozenset({"tiktok", "twitter", "streamable"})


def write_keys(path: Path, data: object) -> str:
    """Write `data` as JSON and return the file:// URL for it."""
    path.write_text(json.dumps(data), encoding="utf-8")
    return path.as_uri()


def read(url: str) -> str:
    async def scenario() -> str:
        async with httpx.AsyncClient() as client:
            return await read_key_source(url, client)

    return asyncio.run(scenario())


def load(url: str, all_services: frozenset[str] = ALL_SERVICES) -> dict[str, ApiKey]:
    async def scenario() -> dict[str, ApiKey]:
        async with httpx.AsyncClient() as client:
            return await load_keys(url, client, all_services=all_services)

    return asyncio.run(scenario())


# --- constants ---------------------------------------------------------------------


def test_reload_interval_matches_cobalt() -> None:
    # cobalt: core/env.js:114, `keyReloadInterval: 900` (not read from the env).
    assert KEY_RELOAD_INTERVAL_SECONDS == 900


def test_load_errors_are_the_three_families() -> None:
    assert set(KEY_LOAD_ERRORS) == {OSError, httpx.HTTPError, ValueError}


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(KeyFileError("bad"), id="KeyFileError"),
        pytest.param(json.JSONDecodeError("bad", "{", 0), id="JSONDecodeError"),
        pytest.param(
            UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"), id="UnicodeDecodeError"
        ),
        pytest.param(FileNotFoundError("gone"), id="FileNotFoundError"),
        pytest.param(PermissionError("no"), id="PermissionError"),
        pytest.param(httpx.ConnectError("refused"), id="ConnectError"),
        pytest.param(httpx.ReadTimeout("slow"), id="ReadTimeout"),
    ],
)
def test_every_expected_failure_is_a_load_error(error: Exception) -> None:
    # The reload loop catches KEY_LOAD_ERRORS, so each of these must be inside it.
    assert isinstance(error, KEY_LOAD_ERRORS)


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(RuntimeError("bug"), id="RuntimeError"),
        pytest.param(TypeError("bug"), id="TypeError"),
        pytest.param(asyncio.CancelledError(), id="CancelledError"),
    ],
)
def test_bugs_and_cancellation_are_not_load_errors(error: BaseException) -> None:
    # A bug must not be hidden as "failed loading", and cancelling must stop the loop.
    assert not isinstance(error, KEY_LOAD_ERRORS)


# --- read_key_source: file:// -------------------------------------------------------


def test_reads_a_file(tmp_path: Path) -> None:
    path = tmp_path / "keys.json"
    path.write_text('{"hello": "world"}', encoding="utf-8")
    assert read(path.as_uri()) == '{"hello": "world"}'


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("my keys.json", id="space (%20 in the URL)"),
        pytest.param("khóa.json", id="non-ASCII (%C3%B3 in the URL)"),
        pytest.param("100%.json", id="percent sign (%25 in the URL)"),
    ],
)
def test_reads_a_file_whose_name_is_escaped_in_the_url(
    tmp_path: Path, name: str
) -> None:
    # url2pathname turns the %-escapes back into the real characters.
    path = tmp_path / name
    path.write_text("{}", encoding="utf-8")
    url = path.as_uri()
    assert "%" in url
    assert read(url) == "{}"


def test_reads_the_file_as_utf8(tmp_path: Path) -> None:
    path = tmp_path / "keys.json"
    path.write_bytes('{"name": "Đức"}'.encode())
    assert read(path.as_uri()) == '{"name": "Đức"}'


def test_a_missing_file_raises_file_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        read((tmp_path / "missing.json").as_uri())


def test_a_directory_raises_an_os_error(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        read(tmp_path.as_uri())


def test_a_file_that_is_not_utf8_raises_unicode_decode_error(tmp_path: Path) -> None:
    path = tmp_path / "keys.json"
    path.write_bytes(b"\xff\xfe{}")
    with pytest.raises(UnicodeDecodeError):
        read(path.as_uri())


def test_a_file_url_makes_no_http_request(tmp_path: Path) -> None:
    # respx with no routes: any request through httpx would fail the test.
    path = tmp_path / "keys.json"
    path.write_text("{}", encoding="utf-8")
    with respx.mock(assert_all_called=False) as router:
        read(path.as_uri())
    assert router.calls.call_count == 0


def test_the_file_is_read_on_a_worker_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A plain read_text() inside `async def` blocks every request until it ends.
    path = tmp_path / "keys.json"
    path.write_text("{}", encoding="utf-8")

    called: list[object] = []
    real_to_thread = asyncio.to_thread

    async def spy(func: Callable[..., str], /, *args: object, **kwargs: object) -> str:
        called.append(func)
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(asyncio, "to_thread", spy)
    assert read(path.as_uri()) == "{}"
    assert len(called) == 1


# --- read_key_source: http(s):// ----------------------------------------------------


def test_reads_a_remote_file() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(KEYS_URL).respond(200, text='{"hello": "world"}')
        assert read(KEYS_URL) == '{"hello": "world"}'


def test_reads_a_plain_http_url() -> None:
    url = "http://keys.internal:8080/keys.json"
    with respx.mock(assert_all_called=True) as router:
        router.get(url).respond(200, text="{}")
        assert read(url) == "{}"


def test_follows_a_redirect() -> None:
    # cobalt's fetch() follows redirects; httpx only does when it is told to.
    with respx.mock(assert_all_called=True) as router:
        router.get(KEYS_URL).respond(302, headers={"location": MOVED_URL})
        router.get(MOVED_URL).respond(200, text="{}")
        assert read(KEYS_URL) == "{}"


def test_uses_the_client_it_is_given() -> None:
    # A MockTransport answers only requests sent through this client; a new
    # client made inside read_key_source would try the real network and fail.
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, text="{}")

    async def scenario() -> str:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await read_key_source(KEYS_URL, client)

    assert asyncio.run(scenario()) == "{}"
    assert seen == [KEYS_URL]


@pytest.mark.parametrize("status", [404, 403, 500, 503])
def test_an_error_status_raises(status: int) -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(KEYS_URL).respond(status, text="{}")
        with pytest.raises(httpx.HTTPStatusError):
            read(KEYS_URL)


def test_a_404_with_a_json_body_is_not_an_empty_key_file() -> None:
    # The deviation from cobalt: its fetch(...).then(a => a.json()) would parse
    # this `{}` and replace every key with nothing.
    with respx.mock(assert_all_called=True) as router:
        router.get(KEYS_URL).respond(404, json={})
        with pytest.raises(httpx.HTTPStatusError):
            load(KEYS_URL)


def test_a_network_error_raises_an_http_error() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(KEYS_URL).mock(side_effect=httpx.ConnectError("refused"))
        with pytest.raises(httpx.HTTPError):
            read(KEYS_URL)


# --- load_keys ----------------------------------------------------------------------


def test_loads_a_key_file_from_disk(tmp_path: Path) -> None:
    url = write_keys(tmp_path / "keys.json", {KEY: {"name": "me", "limit": 50}})
    keys = load(url)
    assert keys == {KEY: ApiKey(key=KEY, name="me", limit=50)}


def test_loads_a_key_file_from_a_url() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(KEYS_URL).respond(200, json={KEY: {}, OTHER_KEY: {"limit": 5}})
        keys = load(KEYS_URL)
    assert keys == {KEY: ApiKey(key=KEY), OTHER_KEY: ApiKey(key=OTHER_KEY, limit=5)}


def test_an_empty_object_is_a_valid_file_with_no_keys(tmp_path: Path) -> None:
    assert load(write_keys(tmp_path / "keys.json", {})) == {}


def test_passes_all_services_to_the_parser(tmp_path: Path) -> None:
    url = write_keys(tmp_path / "keys.json", {KEY: {"allowedServices": "all"}})
    keys = load(url, all_services=frozenset({"only-this-one"}))
    assert keys[KEY].allowed_services == frozenset({"only-this-one"})


def test_text_that_is_not_json_raises_json_decode_error(tmp_path: Path) -> None:
    path = tmp_path / "keys.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        load(path.as_uri())


def test_an_empty_file_raises_json_decode_error(tmp_path: Path) -> None:
    path = tmp_path / "keys.json"
    path.write_text("", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        load(path.as_uri())


@pytest.mark.parametrize(
    ("data", "message"),
    [
        pytest.param([], "input is not an object", id="a list"),
        pytest.param({"not-a-uuid": {}}, "invalid key", id="a bad key"),
        pytest.param({KEY: {"limit": 0}}, "invalid limit", id="a bad limit"),
    ],
)
def test_valid_json_that_is_a_bad_key_file_raises_key_file_error(
    tmp_path: Path, data: object, message: str
) -> None:
    url = write_keys(tmp_path / "keys.json", data)
    with pytest.raises(KeyFileError, match=message):
        load(url)


def test_a_missing_file_propagates(tmp_path: Path) -> None:
    # No try/except in load_keys: the caller decides what a failure means.
    with pytest.raises(FileNotFoundError):
        load((tmp_path / "missing.json").as_uri())


# --- reload_keys_forever ------------------------------------------------------------

KEYS_A: Mapping[str, ApiKey] = {KEY: ApiKey(key=KEY)}
KEYS_B: Mapping[str, ApiKey] = {OTHER_KEY: ApiKey(key=OTHER_KEY)}


class FakeLoader:
    """Returns (or raises) the given results in order, then waits forever."""

    def __init__(self, *results: Mapping[str, ApiKey] | Exception) -> None:
        self._results = list(results)
        self.calls = 0

    async def __call__(self) -> Mapping[str, ApiKey]:
        self.calls += 1
        if not self._results:
            await asyncio.Event().wait()  # never set: blocks until cancelled
        result = self._results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


async def _wait_for(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(2):
        while not condition():
            await asyncio.sleep(0)


async def _stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def run_reload(
    loader: FakeLoader,
    *,
    until: Callable[[list[Mapping[str, ApiKey]]], bool],
    interval: float = 0.0,
) -> list[Mapping[str, ApiKey]]:
    """Run the loop until `until(loaded)` is true, then cancel it."""
    loaded: list[Mapping[str, ApiKey]] = []

    async def scenario() -> None:
        task = asyncio.create_task(
            reload_keys_forever(loader, loaded.append, interval=interval)
        )
        try:
            await _wait_for(lambda: until(loaded))
        finally:
            await _stop(task)

    asyncio.run(scenario())
    return loaded


def test_each_load_is_passed_to_on_loaded_in_order() -> None:
    loader = FakeLoader(KEYS_A, KEYS_B)
    loaded = run_reload(loader, until=lambda loaded: len(loaded) == 2)
    assert loaded == [KEYS_A, KEYS_B]


def test_passes_the_same_mapping_it_loaded() -> None:
    # No copy: on_loaded stores exactly what load() returned.
    loader = FakeLoader(KEYS_A)
    loaded = run_reload(loader, until=lambda loaded: len(loaded) == 1)
    assert loaded[0] is KEYS_A


def test_sleeps_before_the_first_load() -> None:
    # The lifespan has already loaded the keys; loading again at once is waste.
    loader = FakeLoader(KEYS_A)
    loaded: list[Mapping[str, ApiKey]] = []

    async def scenario() -> None:
        task = asyncio.create_task(
            reload_keys_forever(loader, loaded.append, interval=60)
        )
        for _ in range(20):
            await asyncio.sleep(0)
        await _stop(task)

    asyncio.run(scenario())
    assert loader.calls == 0
    assert loaded == []


def test_waits_the_interval_between_loads() -> None:
    loader = FakeLoader(KEYS_A, KEYS_B)
    loaded: list[Mapping[str, ApiKey]] = []

    async def scenario() -> float:
        task = asyncio.create_task(
            reload_keys_forever(loader, loaded.append, interval=0.05)
        )
        start = time.monotonic()
        try:
            await _wait_for(lambda: len(loaded) == 2)
        finally:
            await _stop(task)
        return time.monotonic() - start

    elapsed = asyncio.run(scenario())
    assert elapsed >= 0.1  # two sleeps of 0.05 s


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(FileNotFoundError("gone"), id="missing file"),
        pytest.param(httpx.ConnectError("refused"), id="network"),
        pytest.param(json.JSONDecodeError("bad", "{", 0), id="not json"),
        pytest.param(KeyFileError("input is not an object"), id="bad key file"),
    ],
)
def test_a_failed_load_keeps_going(error: Exception) -> None:
    # cobalt: wrapLoad's .catch() only logs; the old keys stay.
    loader = FakeLoader(error, KEYS_B)
    loaded = run_reload(loader, until=lambda loaded: len(loaded) == 1)
    assert loaded == [KEYS_B]  # the failure never reached on_loaded
    assert loader.calls == 2


def test_several_failures_in_a_row_keep_going() -> None:
    loader = FakeLoader(OSError("1"), ValueError("2"), httpx.ReadTimeout("3"), KEYS_A)
    loaded = run_reload(loader, until=lambda loaded: len(loaded) == 1)
    assert loaded == [KEYS_A]
    assert loader.calls == 4


def test_a_failed_load_logs_a_warning() -> None:
    # cobalt: console.error("Failed loading API keys at ...") and the error
    # (api-keys.js lines 180-181). The exception itself goes in exc_info, so the
    # JSON line gets its traceback and the operator can see why.
    error = FileNotFoundError("gone")
    loader = FakeLoader(error, KEYS_A)
    with capture_logs() as logs:
        run_reload(loader, until=lambda loaded: len(loaded) == 1)
    assert logs == [
        {"event": "api_keys.reload_failed", "log_level": "warning", "exc_info": error}
    ]


def test_each_failure_logs_its_own_warning() -> None:
    first, second = OSError("1"), ValueError("2")
    loader = FakeLoader(first, second, KEYS_A)
    with capture_logs() as logs:
        run_reload(loader, until=lambda loaded: len(loaded) == 1)
    assert [entry["exc_info"] for entry in logs] == [first, second]


def test_a_successful_load_logs_nothing() -> None:
    # cobalt logs a reload from a URL only when it fails (wrapLoad, `initial ||
    # reader`). The first load is logged by the lifespan, not here.
    with capture_logs() as logs:
        run_reload(FakeLoader(KEYS_A), until=lambda loaded: len(loaded) == 1)
    assert logs == []


def test_the_log_does_not_contain_the_keys() -> None:
    # A key is a password. Only the error goes to the log, never the file.
    loader = FakeLoader(KeyFileError("detail object contains invalid limit"), KEYS_A)
    with capture_logs() as logs:
        run_reload(loader, until=lambda loaded: len(loaded) == 1)
    assert len(logs) == 1
    assert KEY not in repr(logs)


def test_cancelling_ends_the_task_during_the_sleep() -> None:
    async def scenario() -> asyncio.Task[None]:
        task = asyncio.create_task(
            reload_keys_forever(FakeLoader(), lambda keys: None, interval=60)
        )
        await asyncio.sleep(0)
        await _stop(task)
        return task

    assert asyncio.run(scenario()).cancelled()


def test_cancelling_ends_the_task_during_a_load() -> None:
    # FakeLoader() with no results blocks inside load(). CancelledError is a
    # BaseException, so `except KEY_LOAD_ERRORS` must let it through.
    loader = FakeLoader()
    loaded: list[Mapping[str, ApiKey]] = []

    async def scenario() -> asyncio.Task[None]:
        task = asyncio.create_task(
            reload_keys_forever(loader, loaded.append, interval=0)
        )
        await _wait_for(lambda: loader.calls == 1)
        await _stop(task)
        return task

    assert asyncio.run(scenario()).cancelled()
    assert loaded == []


# --- the lifespan (3c-3) ------------------------------------------------------------
#
# Each test builds a fresh app with the real lifespan: a bare TestClient shares
# app.state across tests, and an `api_keys` left by one test would hide a bug in
# the next.


def fresh_app() -> FastAPI:
    return FastAPI(lifespan=lifespan)


def wait_until(condition: Callable[[], bool], timeout: float = 3.0) -> bool:
    """Poll from the test thread; TestClient runs the app's loop in another one."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return condition()


@pytest.fixture
def fast_reload(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # The lifespan passes the name imported into api/app.py, so patch it there.
    monkeypatch.setattr(app_module, "KEY_RELOAD_INTERVAL_SECONDS", 0.02)
    yield


def test_without_a_key_url_no_keys_are_loaded() -> None:
    app = fresh_app()
    with TestClient(app):
        assert not hasattr(app.state, "api_keys")


def test_without_a_key_url_no_reload_task_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[float] = []

    async def spy(
        load: Callable[[], Awaitable[Mapping[str, ApiKey]]],
        on_loaded: Callable[[Mapping[str, ApiKey]], None],
        *,
        interval: float,
    ) -> None:
        started.append(interval)

    monkeypatch.setattr(app_module, "reload_keys_forever", spy)
    with TestClient(fresh_app()):
        pass
    assert started == []


def test_loads_the_keys_from_a_file_at_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = write_keys(tmp_path / "keys.json", {KEY: {"name": "me"}})
    monkeypatch.setenv("API_KEY_URL", url)
    app = fresh_app()
    with TestClient(app):
        assert app.state.api_keys == {KEY: ApiKey(key=KEY, name="me")}


def test_loads_the_keys_from_a_url_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_KEY_URL", KEYS_URL)
    app = fresh_app()
    with respx.mock(assert_all_called=True) as router:
        router.get(KEYS_URL).respond(200, json={KEY: {}})
        with TestClient(app):
            assert app.state.api_keys == {KEY: ApiKey(key=KEY)}


def test_the_parser_gets_every_service_not_only_the_enabled_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # cobalt validates allowedServices against env.allServices (api-keys.js:85),
    # so disabling a service must not make a key file that names it invalid.
    url = write_keys(tmp_path / "keys.json", {KEY: {"allowedServices": "all"}})
    monkeypatch.setenv("API_KEY_URL", url)
    monkeypatch.setenv("DISABLED_SERVICES", "tiktok")
    app = fresh_app()
    with TestClient(app):
        assert app.state.api_keys[KEY].allowed_services == frozenset(SERVICES)


def test_a_disabled_service_in_allowed_services_still_loads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = write_keys(tmp_path / "keys.json", {KEY: {"allowedServices": ["tiktok"]}})
    monkeypatch.setenv("API_KEY_URL", url)
    monkeypatch.setenv("DISABLED_SERVICES", "tiktok")
    app = fresh_app()
    with TestClient(app):
        assert app.state.api_keys[KEY].allowed_services == frozenset({"tiktok"})


def loaded_events(
    logs: list[MutableMapping[str, Any]],
) -> list[MutableMapping[str, Any]]:
    return [entry for entry in logs if entry["event"] == "api_keys.loaded"]


def test_the_first_load_logs_how_many_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # cobalt: console.log("[✓] api keys loaded successfully!") (api-keys.js 175).
    url = write_keys(tmp_path / "keys.json", {KEY: {}, OTHER_KEY: {}})
    monkeypatch.setenv("API_KEY_URL", url)
    with capture_logs() as logs:
        with TestClient(fresh_app()):
            pass
    assert loaded_events(logs) == [
        {"event": "api_keys.loaded", "log_level": "info", "count": 2}
    ]


def test_an_empty_key_file_logs_a_count_of_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("API_KEY_URL", write_keys(tmp_path / "keys.json", {}))
    with capture_logs() as logs:
        with TestClient(fresh_app()):
            pass
    assert [entry["count"] for entry in loaded_events(logs)] == [0]


def test_without_a_key_url_nothing_is_logged() -> None:
    with capture_logs() as logs:
        with TestClient(fresh_app()):
            pass
    assert loaded_events(logs) == []


def test_the_loaded_event_does_not_contain_the_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = write_keys(tmp_path / "keys.json", {KEY: {"name": "me"}})
    monkeypatch.setenv("API_KEY_URL", url)
    with capture_logs() as logs:
        with TestClient(fresh_app()):
            pass
    assert len(loaded_events(logs)) == 1
    assert KEY not in repr(logs)


def test_a_failed_first_load_logs_no_loaded_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("API_KEY_URL", (tmp_path / "missing.json").as_uri())
    with capture_logs() as logs:
        with pytest.raises(FileNotFoundError):
            with TestClient(fresh_app()):
                pass
    assert loaded_events(logs) == []


def test_a_reload_does_not_log_loaded_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fast_reload: None
) -> None:
    path = tmp_path / "keys.json"
    monkeypatch.setenv("API_KEY_URL", write_keys(path, {KEY: {}}))
    app = fresh_app()
    with capture_logs() as logs:
        with TestClient(app):
            write_keys(path, {OTHER_KEY: {}})
            assert wait_until(lambda: set(app.state.api_keys) == {OTHER_KEY})
    assert [entry["count"] for entry in loaded_events(logs)] == [1]


# Fail fast (decision 1): cobalt logs and starts with no keys; we refuse to start.


def test_a_missing_key_file_stops_the_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("API_KEY_URL", (tmp_path / "missing.json").as_uri())
    with pytest.raises(FileNotFoundError):
        with TestClient(fresh_app()):
            pass


def test_a_bad_key_file_stops_the_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = write_keys(tmp_path / "keys.json", {"not-a-uuid": {}})
    monkeypatch.setenv("API_KEY_URL", url)
    with pytest.raises(KeyFileError, match="invalid key"):
        with TestClient(fresh_app()):
            pass


def test_an_unreachable_key_url_stops_the_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("API_KEY_URL", KEYS_URL)
    with respx.mock(assert_all_called=True) as router:
        router.get(KEYS_URL).respond(503)
        with pytest.raises(httpx.HTTPStatusError):
            with TestClient(fresh_app()):
                pass


def test_starts_the_reload_loop_with_cobalts_interval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = write_keys(tmp_path / "keys.json", {KEY: {}})
    monkeypatch.setenv("API_KEY_URL", url)
    started: list[float] = []

    async def spy(
        load: Callable[[], Awaitable[Mapping[str, ApiKey]]],
        on_loaded: Callable[[Mapping[str, ApiKey]], None],
        *,
        interval: float,
    ) -> None:
        started.append(interval)

    monkeypatch.setattr(app_module, "reload_keys_forever", spy)
    with TestClient(fresh_app()):
        pass
    assert started == [900]


def test_the_loop_gets_working_load_and_store_functions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The spy calls the two closures the lifespan built: load() reads the file
    # again, and on_loaded() puts the result in app.state.
    path = tmp_path / "keys.json"
    monkeypatch.setenv("API_KEY_URL", write_keys(path, {KEY: {}}))
    reloaded: list[Mapping[str, ApiKey]] = []

    async def spy(
        load: Callable[[], Awaitable[Mapping[str, ApiKey]]],
        on_loaded: Callable[[Mapping[str, ApiKey]], None],
        *,
        interval: float,
    ) -> None:
        write_keys(path, {OTHER_KEY: {}})
        keys = await load()
        reloaded.append(keys)
        on_loaded(keys)

    monkeypatch.setattr(app_module, "reload_keys_forever", spy)
    app = fresh_app()
    with TestClient(app):
        assert wait_until(lambda: len(reloaded) == 1)
        assert app.state.api_keys is reloaded[0]
    assert reloaded == [{OTHER_KEY: ApiKey(key=OTHER_KEY)}]


def test_a_changed_file_is_picked_up_while_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fast_reload: None
) -> None:
    path = tmp_path / "keys.json"
    monkeypatch.setenv("API_KEY_URL", write_keys(path, {KEY: {}}))
    app = fresh_app()
    with TestClient(app):
        assert set(app.state.api_keys) == {KEY}
        write_keys(path, {OTHER_KEY: {}})
        assert wait_until(lambda: set(app.state.api_keys) == {OTHER_KEY})


def test_a_broken_file_keeps_the_old_keys_until_it_is_fixed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fast_reload: None
) -> None:
    path = tmp_path / "keys.json"
    monkeypatch.setenv("API_KEY_URL", write_keys(path, {KEY: {}}))
    app = fresh_app()
    with TestClient(app):
        before = app.state.api_keys
        path.write_text("{broken", encoding="utf-8")
        time.sleep(0.2)  # about ten reloads, all failing
        assert app.state.api_keys is before

        write_keys(path, {OTHER_KEY: {}})  # the loop is still alive
        assert wait_until(lambda: set(app.state.api_keys) == {OTHER_KEY})


def test_a_reload_replaces_the_mapping_instead_of_changing_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fast_reload: None
) -> None:
    # A request halfway through authorize() keeps the mapping it started with.
    path = tmp_path / "keys.json"
    monkeypatch.setenv("API_KEY_URL", write_keys(path, {KEY: {}}))
    app = fresh_app()
    with TestClient(app):
        old = app.state.api_keys
        write_keys(path, {OTHER_KEY: {}})
        assert wait_until(lambda: app.state.api_keys is not old)
    assert set(old) == {KEY}


def test_shutdown_cancels_the_reload_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("API_KEY_URL", write_keys(tmp_path / "keys.json", {KEY: {}}))
    events: list[str] = []

    async def spy(
        load: Callable[[], Awaitable[Mapping[str, ApiKey]]],
        on_loaded: Callable[[Mapping[str, ApiKey]], None],
        *,
        interval: float,
    ) -> None:
        events.append("started")
        try:
            await reload_keys_forever(load, on_loaded, interval=interval)
        except asyncio.CancelledError:
            events.append("cancelled")
            raise

    monkeypatch.setattr(app_module, "reload_keys_forever", spy)
    with TestClient(fresh_app()):
        assert wait_until(lambda: events == ["started"])
    # The lifespan's finally: cancelled and awaited before TestClient returned.
    assert events == ["started", "cancelled"]
