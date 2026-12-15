"""The load smoke check (Phase 8, item 4; ADR 0029): social_downloader/loadcheck.py.

cobalt has no load test. Its only runner, api/src/util/test.js (136 lines), sends
live service links one at a time (`for (const test of tests) { await runTest(...) }`)
and lets "finnicky" services fail. This tool sends many requests at once to a running
deployment and checks two things that single-request tests can't see: every worker
counts against one shared rate limit (items 3a and 3b), and answers stay correct
and quick under load.

The pure functions are tested with tables. The I/O functions run against fakes:
httpx.MockTransport for the ones that take a client, and respx (which patches
httpx) for run_latency and run_ratelimit, because they open their own client.
The contract tests at the bottom run the real app, so a renamed error code or
header breaks a test here instead of a live run.
"""

import argparse
import asyncio
import json
import subprocess
import sys
import time
from collections.abc import Callable, Coroutine
from typing import Any

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from social_downloader import loadcheck
from social_downloader.api.app import app
from social_downloader.api.errors import error_response, rate_exceeded_response
from social_downloader.api.ratelimit import rate_limit_headers
from social_downloader.domain.errors import ErrorCode
from social_downloader.domain.ratelimit import RateLimitDecision
from social_downloader.loadcheck import (
    DEFAULT_BASE_URL,
    JSON_HEADERS,
    LATENCY_CONCURRENCY,
    LATENCY_REQUESTS,
    LINK_UNSUPPORTED_CODE,
    MIN_RESET_SECONDS,
    P95_BUDGET_SECONDS,
    RATE_EXCEEDED_CODE,
    RATELIMIT_BURST_MAX,
    RATELIMIT_EXTRA,
    SCENARIOS,
    UNSUPPORTED_LINK,
    RateLimitState,
    Sample,
    Summary,
    Target,
    build_parser,
    check_latency,
    check_ratelimit,
    error_code_of,
    expected,
    format_summary,
    parse_ratelimit,
    positive_int,
    probe,
    run_burst,
    run_latency,
    run_ratelimit,
    send,
    summarize,
)

BASE_URL = "http://api.test"
HEALTH_BODY = {"status": "ok"}

type Handler = Callable[[httpx.Request], httpx.Response]


def _error_body(code: str) -> dict[str, object]:
    return {"status": "error", "error": {"code": code}}


def _sample(
    status: int | None, code: str | None = None, seconds: float = 0.01
) -> Sample:
    return Sample(status=status, error_code=code, seconds=seconds)


HEALTHY = _sample(200)
PASSED = _sample(400, LINK_UNSUPPORTED_CODE)
LIMITED = _sample(429, RATE_EXCEEDED_CODE)
NO_ANSWER = _sample(None)


# --- Constants ---------------------------------------------------------------


def test_constants() -> None:
    assert SCENARIOS == ("ratelimit", "latency")
    assert DEFAULT_BASE_URL == "http://127.0.0.1:9000"  # compose.yaml's port
    assert dict(JSON_HEADERS) == {
        "accept": "application/json",
        "content-type": "application/json",
    }
    # The burst limit leaves room for the default RATELIMIT_MAX (20).
    assert RATELIMIT_BURST_MAX >= 20
    assert MIN_RESET_SECONDS > 0
    assert RATELIMIT_EXTRA > 0


# --- error_code_of -----------------------------------------------------------

ERROR_CODE_CASES = [
    pytest.param(
        _error_body(LINK_UNSUPPORTED_CODE), LINK_UNSUPPORTED_CODE, id="error body"
    ),
    pytest.param(
        {"status": "error", "error": {"code": RATE_EXCEEDED_CODE, "context": {}}},
        RATE_EXCEEDED_CODE,
        id="error body with context",
    ),
    pytest.param(None, None, id="no body (the answer was not JSON)"),
    pytest.param(HEALTH_BODY, None, id="health body"),
    pytest.param({"error": "boom"}, None, id="error is a string"),
    pytest.param({"error": None}, None, id="error is null"),
    pytest.param({"error": {}}, None, id="error without code"),
    pytest.param({"error": {"code": 5}}, None, id="code is not a string"),
    pytest.param([_error_body(LINK_UNSUPPORTED_CODE)], None, id="list body"),
    pytest.param(LINK_UNSUPPORTED_CODE, None, id="string body"),
]


@pytest.mark.parametrize(("body", "code"), ERROR_CODE_CASES)
def test_error_code_of(body: object, code: str | None) -> None:
    assert error_code_of(body) == code


# --- parse_ratelimit ---------------------------------------------------------

FULL_HEADERS = {
    "ratelimit-policy": "20;w=60",
    "ratelimit-limit": "20",
    "ratelimit-remaining": "7",
    "ratelimit-reset": "42",
}
FULL_STATE = RateLimitState(limit=20, remaining=7, reset_seconds=42)


def _without(name: str) -> dict[str, str]:
    return {k: v for k, v in FULL_HEADERS.items() if k != name}


def _with(name: str, value: str) -> dict[str, str]:
    return {**FULL_HEADERS, name: value}


PARSE_CASES = [
    pytest.param(FULL_HEADERS, FULL_STATE, id="all headers"),
    pytest.param(_without("ratelimit-policy"), FULL_STATE, id="policy not needed"),
    pytest.param(
        _with("ratelimit-remaining", "0"),
        RateLimitState(limit=20, remaining=0, reset_seconds=42),
        id="nothing left",
    ),
    pytest.param(_without("ratelimit-limit"), None, id="no limit"),
    pytest.param(_without("ratelimit-remaining"), None, id="no remaining"),
    pytest.param(_without("ratelimit-reset"), None, id="no reset"),
    pytest.param({}, None, id="no headers at all"),
    pytest.param(_with("ratelimit-limit", "abc"), None, id="limit not a number"),
    pytest.param(_with("ratelimit-remaining", ""), None, id="remaining empty"),
    pytest.param(_with("ratelimit-reset", "1.5"), None, id="reset not an integer"),
]


@pytest.mark.parametrize(("headers", "state"), PARSE_CASES)
def test_parse_ratelimit(headers: dict[str, str], state: RateLimitState | None) -> None:
    assert parse_ratelimit(headers) == state


def test_parse_ratelimit_reads_httpx_headers_in_any_case() -> None:
    # The real argument is httpx.Headers, whose lookups ignore case.
    headers = httpx.Headers(
        {"RateLimit-Limit": "20", "RateLimit-Remaining": "7", "RateLimit-Reset": "42"}
    )
    assert parse_ratelimit(headers) == FULL_STATE


def test_ratelimit_state_is_frozen() -> None:
    with pytest.raises(AttributeError):
        FULL_STATE.remaining = 0  # type: ignore[misc]


# --- expected ----------------------------------------------------------------

EXPECTED_CASES = [
    pytest.param("health", HEALTHY, True, id="health 200"),
    pytest.param("health", _sample(500), False, id="health 500"),
    pytest.param("health", LIMITED, False, id="health 429"),
    pytest.param("health", NO_ANSWER, False, id="health no answer"),
    pytest.param("process", PASSED, True, id="process link.unsupported"),
    pytest.param(
        "process",
        _sample(400, "error.api.link.invalid"),
        False,
        id="process another 400 code",
    ),
    pytest.param("process", _sample(400), False, id="process 400 without a code"),
    pytest.param("process", LIMITED, False, id="process 429"),
    pytest.param("process", HEALTHY, False, id="process 200"),
    pytest.param("process", NO_ANSWER, False, id="process no answer"),
]


@pytest.mark.parametrize(("target", "sample", "ok"), EXPECTED_CASES)
def test_expected(target: Target, sample: Sample, ok: bool) -> None:
    assert expected(target, sample) is ok


def test_sample_is_frozen() -> None:
    with pytest.raises(AttributeError):
        HEALTHY.status = 500  # type: ignore[misc]


# --- summarize ---------------------------------------------------------------


def test_summarize_numbers() -> None:
    # 0.01 s, 0.02 s, ..., 1.00 s: statistics.quantiles(method="inclusive")
    # puts the 50th cut point at 0.505 and the 95th at 0.9505.
    samples = [_sample(200, seconds=i / 100) for i in range(1, 101)]

    summary = summarize(samples, target="health", elapsed=2.0)

    assert summary.count == 100
    assert summary.failures == 0
    assert summary.p50 == pytest.approx(0.505)
    assert summary.p95 == pytest.approx(0.9505)
    assert summary.max == pytest.approx(1.0)
    assert summary.requests_per_second == pytest.approx(50.0)


def test_summarize_order_does_not_matter() -> None:
    forward = [_sample(200, seconds=i / 100) for i in range(1, 101)]
    backward = list(reversed(forward))

    assert summarize(backward, target="health", elapsed=2.0) == summarize(
        forward, target="health", elapsed=2.0
    )


def test_summarize_two_samples_is_enough() -> None:
    samples = [_sample(200, seconds=0.1), _sample(200, seconds=0.3)]

    summary = summarize(samples, target="health", elapsed=1.0)

    assert summary.p50 == pytest.approx(0.2)
    assert summary.max == pytest.approx(0.3)


@pytest.mark.parametrize(
    ("target", "failures"),
    [
        pytest.param("health", 3, id="health: the 400s and the 429 fail"),
        pytest.param("process", 4, id="process: the 200s and the 429 fail"),
    ],
)
def test_summarize_counts_failures_for_the_target(
    target: Target, failures: int
) -> None:
    samples = [HEALTHY, HEALTHY, HEALTHY, PASSED, PASSED, LIMITED]

    assert summarize(samples, target=target, elapsed=1.0).failures == failures


def test_summarize_counts_no_answer_as_a_failure() -> None:
    summary = summarize([HEALTHY, NO_ANSWER], target="health", elapsed=1.0)

    assert summary.failures == 1


@pytest.mark.parametrize(
    ("samples", "elapsed"),
    [
        pytest.param([], 1.0, id="no samples"),
        pytest.param([HEALTHY], 1.0, id="one sample"),
        pytest.param([HEALTHY, HEALTHY], 0.0, id="elapsed zero"),
        pytest.param([HEALTHY, HEALTHY], -1.0, id="elapsed negative"),
    ],
)
def test_summarize_rejects(samples: list[Sample], elapsed: float) -> None:
    with pytest.raises(ValueError):
        summarize(samples, target="health", elapsed=elapsed)


# --- format_summary ----------------------------------------------------------


def test_format_summary() -> None:
    summary = Summary(
        count=1000,
        failures=0,
        p50=0.0081,
        p95=0.0214,
        max=0.0402,
        requests_per_second=950.4,
    )

    assert format_summary("process", summary) == (
        "process: 1000 requests, 0 unexpected, p50 8.1 ms, p95 21.4 ms, "
        "max 40.2 ms, 950 requests/s"
    )


def test_format_summary_names_the_target() -> None:
    summary = Summary(
        count=2, failures=1, p50=0.5, p95=1.0, max=1.0, requests_per_second=2.0
    )

    assert format_summary("health", summary) == (
        "health: 2 requests, 1 unexpected, p50 500.0 ms, p95 1000.0 ms, "
        "max 1000.0 ms, 2 requests/s"
    )


# --- check_latency -----------------------------------------------------------


def _summary(*, failures: int = 0, p95: float = 0.05) -> Summary:
    return Summary(
        count=100,
        failures=failures,
        p50=0.01,
        p95=p95,
        max=p95,
        requests_per_second=100.0,
    )


CHECK_LATENCY_CASES = [
    pytest.param("process", _summary(), 1.0, [], id="all good"),
    pytest.param("process", _summary(p95=1.0), 1.0, [], id="p95 equal to budget"),
    pytest.param(
        "process",
        _summary(failures=3),
        1.0,
        ["process: 3 unexpected answers"],
        id="unexpected answers",
    ),
    pytest.param(
        "process",
        _summary(p95=1.2),
        1.0,
        ["process: p95 1.20 s is over the 1.00 s budget"],
        id="p95 over budget",
    ),
    pytest.param(
        "health",
        _summary(failures=1, p95=2.0),
        0.5,
        [
            "health: 1 unexpected answers",
            "health: p95 2.00 s is over the 0.50 s budget",
        ],
        id="both, failures first",
    ),
]


@pytest.mark.parametrize(
    ("target", "summary", "budget", "problems"), CHECK_LATENCY_CASES
)
def test_check_latency(
    target: Target, summary: Summary, budget: float, problems: list[str]
) -> None:
    assert check_latency(target, summary, budget=budget) == problems


# --- check_ratelimit ---------------------------------------------------------

CHECK_RATELIMIT_CASES = [
    pytest.param([PASSED] * 20 + [LIMITED] * 10, 20, 0, id="one shared counter"),
    pytest.param([PASSED] * 3 + [LIMITED] * 10, 3, 0, id="partly used window"),
    pytest.param([LIMITED] * 10, 0, 0, id="nothing left"),
    pytest.param(
        [PASSED] * 30, 20, 2, id="per-worker counters: too many passed, none limited"
    ),
    pytest.param([PASSED] * 19 + [LIMITED] * 11, 20, 2, id="one too few passed"),
    pytest.param(
        [PASSED] * 20 + [LIMITED] * 9 + [_sample(500)],
        20,
        2,
        id="a 500: one limited short, one other",
    ),
    pytest.param(
        [PASSED] * 20 + [LIMITED] * 9 + [NO_ANSWER],
        20,
        2,
        id="no answer counts as other",
    ),
    pytest.param(
        [PASSED] * 20 + [LIMITED] * 9 + [_sample(429)],
        20,
        2,
        id="a 429 without the rate_exceeded code is other",
    ),
]


@pytest.mark.parametrize(("samples", "remaining", "count"), CHECK_RATELIMIT_CASES)
def test_check_ratelimit(samples: list[Sample], remaining: int, count: int) -> None:
    assert len(check_ratelimit(samples, remaining=remaining)) == count


def test_check_ratelimit_message_names_both_numbers() -> None:
    problems = check_ratelimit([PASSED] * 30, remaining=20)

    assert any("30" in p and "20" in p for p in problems)


# --- positive_int ------------------------------------------------------------


@pytest.mark.parametrize(("text", "value"), [("1", 1), ("50", 50), ("1000", 1000)])
def test_positive_int(text: str, value: int) -> None:
    assert positive_int(text) == value


@pytest.mark.parametrize("text", ["0", "-3", "abc", "", "1.5"])
def test_positive_int_rejects(text: str) -> None:
    # ArgumentTypeError, not ValueError: argparse prints its message as-is, so the
    # usage error can say what was wrong.
    with pytest.raises(argparse.ArgumentTypeError):
        positive_int(text)


# --- build_parser ------------------------------------------------------------


def test_parser_defaults() -> None:
    args = build_parser().parse_args(["latency"])

    assert args.scenario == "latency"
    assert args.base_url == DEFAULT_BASE_URL
    assert args.requests == LATENCY_REQUESTS
    assert args.concurrency == LATENCY_CONCURRENCY
    assert args.p95_budget == P95_BUDGET_SECONDS


def test_parser_reads_every_option() -> None:
    args = build_parser().parse_args(
        [
            "ratelimit",
            "--base-url",
            "http://example.test:1",
            "--requests",
            "7",
            "--concurrency",
            "3",
            "--p95-budget",
            "0.5",
        ]
    )

    assert args.scenario == "ratelimit"
    assert args.base_url == "http://example.test:1"
    assert args.requests == 7
    assert args.concurrency == 3
    assert args.p95_budget == 0.5


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param([], id="no scenario"),
        pytest.param(["boom"], id="unknown scenario"),
        pytest.param(["latency", "--requests", "0"], id="zero requests"),
        pytest.param(["latency", "--concurrency", "-1"], id="negative concurrency"),
        pytest.param(["latency", "--requests", "abc"], id="requests not a number"),
        pytest.param(["latency", "--p95-budget", "fast"], id="budget not a number"),
    ],
)
def test_parser_rejects(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        build_parser().parse_args(argv)

    assert caught.value.code == 2  # argparse's usage error
    assert "usage:" in capsys.readouterr().err


# --- send (httpx.MockTransport) ----------------------------------------------


def _with_client[T](
    handler: Handler, use: Callable[[httpx.AsyncClient], Coroutine[Any, Any, T]]
) -> tuple[T, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    async def scenario() -> T:
        transport = httpx.MockTransport(record)
        async with httpx.AsyncClient(base_url=BASE_URL, transport=transport) as client:
            return await use(client)

    return asyncio.run(scenario()), seen


def _answer(status: int, body: object = None, **headers: str) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        if body is None:
            return httpx.Response(status, headers=headers)
        return httpx.Response(status, json=body, headers=headers)

    return handler


def _raise(error: type[httpx.TransportError]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error("simulated", request=request)

    return handler


def _assert_process_request(request: httpx.Request) -> None:
    assert request.method == "POST"
    assert request.url == f"{BASE_URL}/"
    assert request.headers["accept"] == "application/json"
    assert request.headers["content-type"] == "application/json"
    assert json.loads(request.content) == {"url": UNSUPPORTED_LINK}


def test_send_health() -> None:
    sample, seen = _with_client(
        _answer(200, HEALTH_BODY), lambda client: send(client, "health")
    )

    assert (sample.status, sample.error_code) == (200, None)
    assert sample.seconds >= 0
    [request] = seen
    assert request.method == "GET"
    assert request.url == f"{BASE_URL}/health"


def test_send_process() -> None:
    sample, seen = _with_client(
        _answer(400, _error_body(LINK_UNSUPPORTED_CODE)),
        lambda client: send(client, "process"),
    )

    assert (sample.status, sample.error_code) == (400, LINK_UNSUPPORTED_CODE)
    [request] = seen
    _assert_process_request(request)


def test_send_rate_exceeded() -> None:
    sample, _ = _with_client(
        _answer(429, _error_body(RATE_EXCEEDED_CODE)),
        lambda client: send(client, "process"),
    )

    assert (sample.status, sample.error_code) == (429, RATE_EXCEEDED_CODE)


@pytest.mark.parametrize(
    "handler",
    [
        pytest.param(_answer(429), id="empty body"),
        pytest.param(
            lambda request: httpx.Response(500, text="Internal Server Error"),
            id="text body",
        ),
    ],
)
def test_send_body_not_json(handler: Handler) -> None:
    sample, _ = _with_client(handler, lambda client: send(client, "process"))

    assert sample.error_code is None
    assert sample.status in (429, 500)


@pytest.mark.parametrize(
    "error", [httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError]
)
def test_send_no_answer(error: type[httpx.TransportError]) -> None:
    sample, _ = _with_client(_raise(error), lambda client: send(client, "health"))

    assert (sample.status, sample.error_code) == (None, None)
    assert sample.seconds >= 0


def test_send_measures_the_request() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        time.sleep(0.05)
        return httpx.Response(200, json=HEALTH_BODY)

    sample, _ = _with_client(slow, lambda client: send(client, "health"))

    assert sample.seconds >= 0.05


# --- probe -------------------------------------------------------------------


def test_probe_reads_the_headers() -> None:
    state, seen = _with_client(
        _answer(400, _error_body(LINK_UNSUPPORTED_CODE), **FULL_HEADERS), probe
    )

    assert state == FULL_STATE
    [request] = seen
    _assert_process_request(request)


def test_probe_reads_the_headers_of_a_429() -> None:
    state, _ = _with_client(
        _answer(
            429,
            _error_body(RATE_EXCEEDED_CODE),
            **_with("ratelimit-remaining", "0"),
        ),
        probe,
    )

    assert state == RateLimitState(limit=20, remaining=0, reset_seconds=42)


def test_probe_without_headers() -> None:
    state, _ = _with_client(_answer(400, _error_body(LINK_UNSUPPORTED_CODE)), probe)

    assert state is None


def test_probe_lets_transport_errors_through() -> None:
    # main() catches them and says the server can't be reached.
    with pytest.raises(httpx.ConnectError):
        _with_client(_raise(httpx.ConnectError), probe)


# --- run_burst ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("target", "handler", "sample"),
    [
        pytest.param("health", _answer(200, HEALTH_BODY), HEALTHY, id="health"),
        pytest.param(
            "process",
            _answer(400, _error_body(LINK_UNSUPPORTED_CODE)),
            PASSED,
            id="process",
        ),
    ],
)
def test_run_burst_sends_total(
    target: Target, handler: Handler, sample: Sample
) -> None:
    (samples, elapsed), seen = _with_client(
        handler, lambda client: run_burst(client, target, total=25, concurrency=5)
    )

    assert len(samples) == 25
    assert len(seen) == 25
    assert {(s.status, s.error_code) for s in samples} == {
        (sample.status, sample.error_code)
    }
    assert elapsed > 0


class InFlight:
    """An async handler that counts how many requests it is serving at once."""

    def __init__(self) -> None:
        self.now = 0
        self.peak = 0

    async def handler(self, request: httpx.Request) -> httpx.Response:
        self.now += 1
        self.peak = max(self.peak, self.now)
        await asyncio.sleep(0.01)
        self.now -= 1
        return httpx.Response(200, json=HEALTH_BODY)


@pytest.mark.parametrize(
    ("total", "concurrency", "peak"),
    [
        pytest.param(20, 5, 5, id="semaphore caps at 5"),
        pytest.param(5, 1, 1, id="one at a time"),
        pytest.param(3, 10, 3, id="fewer requests than the cap"),
    ],
)
def test_run_burst_respects_concurrency(
    total: int, concurrency: int, peak: int
) -> None:
    counter = InFlight()

    async def scenario() -> list[Sample]:
        transport = httpx.MockTransport(counter.handler)
        async with httpx.AsyncClient(base_url=BASE_URL, transport=transport) as client:
            samples, _ = await run_burst(
                client, "health", total=total, concurrency=concurrency
            )
            return samples

    samples = asyncio.run(scenario())

    assert len(samples) == total
    assert counter.peak == peak


# --- run_ratelimit and run_latency (respx) -----------------------------------


class FakeApi:
    """The deployed API as the load check sees it.

    POST / answers link.unsupported until the rate limit is used up, then 429,
    with the ratelimit-* headers on both. GET /health answers health_status.
    workers=2 gives each worker its own counter and sends requests to them in
    turn: the per-process counters that items 3a and 3b replaced.
    """

    def __init__(
        self,
        *,
        limit: int = 20,
        used: int = 0,
        reset_seconds: int = 60,
        workers: int = 1,
        headers: bool = True,
        health_status: int = 200,
    ) -> None:
        self.limit = limit
        self.counts = [used] * workers
        self.reset_seconds = reset_seconds
        self.headers = headers
        self.health_status = health_status
        self.posts = 0
        self.health_checks = 0

    def process(self, request: httpx.Request) -> httpx.Response:
        _assert_process_request(request)
        worker = self.posts % len(self.counts)
        self.posts += 1
        self.counts[worker] += 1
        count = self.counts[worker]
        headers: dict[str, str] = {}
        if self.headers:
            headers = {
                "ratelimit-policy": f"{self.limit};w=60",
                "ratelimit-limit": str(self.limit),
                "ratelimit-remaining": str(max(self.limit - count, 0)),
                "ratelimit-reset": str(self.reset_seconds),
            }
        if count > self.limit:
            return httpx.Response(
                429, json=_error_body(RATE_EXCEEDED_CODE), headers=headers
            )
        return httpx.Response(
            400, json=_error_body(LINK_UNSUPPORTED_CODE), headers=headers
        )

    def health(self, request: httpx.Request) -> httpx.Response:
        self.health_checks += 1
        return httpx.Response(self.health_status, json=HEALTH_BODY)

    def new_window(self) -> None:
        self.counts = [0] * len(self.counts)
        self.reset_seconds = 60


def _against(
    api: FakeApi, run: Callable[[], Coroutine[Any, Any, list[str]]]
) -> list[str]:
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as router:
        router.post("/").mock(side_effect=api.process)
        router.get("/health").mock(side_effect=api.health)
        return asyncio.run(run())


def _fake_sleep(monkeypatch: pytest.MonkeyPatch, api: FakeApi) -> list[float]:
    """Replace asyncio.sleep: record the wait and start a fresh window at once.

    loadcheck must call `asyncio.sleep(...)` through the module (not
    `from asyncio import sleep`) for this patch to reach it.
    """
    real_sleep = asyncio.sleep
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        if seconds <= 0:
            await real_sleep(0)
            return
        sleeps.append(seconds)
        api.new_window()

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    return sleeps


def _ratelimit(api: FakeApi, extra: int = 10) -> list[str]:
    return _against(api, lambda: run_ratelimit(BASE_URL, extra=extra))


def test_run_ratelimit_one_shared_counter(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    api = FakeApi()
    sleeps = _fake_sleep(monkeypatch, api)

    assert _ratelimit(api) == []
    assert sleeps == []
    assert api.posts == 1 + 19 + 10  # the probe, what is left, the extra
    assert "ratelimit: 19 left in the window, sent 29" in capsys.readouterr().out


def test_run_ratelimit_partly_used_window(monkeypatch: pytest.MonkeyPatch) -> None:
    api = FakeApi(used=5)
    _fake_sleep(monkeypatch, api)

    assert _ratelimit(api, extra=3) == []
    assert api.posts == 1 + 14 + 3


def test_run_ratelimit_finds_per_worker_counters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = FakeApi(workers=2)
    _fake_sleep(monkeypatch, api)

    # The probe used worker 0; worker 1 still has all 20, so all 29 pass.
    assert len(_ratelimit(api)) == 2


def test_run_ratelimit_waits_when_the_window_ends_soon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = FakeApi(used=5, reset_seconds=MIN_RESET_SECONDS - 1)
    sleeps = _fake_sleep(monkeypatch, api)

    assert _ratelimit(api) == []
    assert sleeps == [MIN_RESET_SECONDS]  # reset_seconds + 1
    assert api.posts == 2 + 19 + 10  # two probes


def test_run_ratelimit_does_not_wait_at_min_reset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = FakeApi(reset_seconds=MIN_RESET_SECONDS)
    sleeps = _fake_sleep(monkeypatch, api)

    assert _ratelimit(api) == []
    assert sleeps == []


def test_run_ratelimit_waits_when_nothing_is_left(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = FakeApi(used=20)  # the probe gets a 429 with remaining 0
    sleeps = _fake_sleep(monkeypatch, api)

    assert _ratelimit(api) == []
    assert sleeps == [61]


def test_run_ratelimit_refuses_a_raised_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    api = FakeApi(limit=100_000)
    _fake_sleep(monkeypatch, api)

    [problem] = _ratelimit(api)

    assert "RATELIMIT_MAX" in problem
    assert api.posts == 1  # no burst


def test_run_ratelimit_without_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    api = FakeApi(headers=False)
    _fake_sleep(monkeypatch, api)

    assert _ratelimit(api) == ["no ratelimit headers on POST /"]
    assert api.posts == 1


def _latency(api: FakeApi, *, total: int = 20, budget: float = 10.0) -> list[str]:
    return _against(
        api,
        lambda: run_latency(BASE_URL, total=total, concurrency=5, budget=budget),
    )


def test_run_latency_all_good(capsys: pytest.CaptureFixture[str]) -> None:
    api = FakeApi(limit=100_000)

    assert _latency(api) == []
    assert api.health_checks == 20
    assert api.posts == 1 + 20
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("health: 20 requests, 0 unexpected, p50 ")
    assert lines[1].startswith("process: 20 requests, 0 unexpected, p50 ")


def test_run_latency_runs_when_exactly_enough_is_left() -> None:
    api = FakeApi(limit=21)  # the probe leaves 20

    assert _latency(api) == []
    assert api.posts == 21


def test_run_latency_refuses_a_low_limit() -> None:
    api = FakeApi(limit=20)  # the probe leaves 19, and 20 are needed

    [problem] = _latency(api)

    assert "RATELIMIT_MAX" in problem
    assert "21" in problem
    assert api.posts == 1
    assert api.health_checks == 0


def test_run_latency_reports_unexpected_answers() -> None:
    api = FakeApi(limit=100_000, health_status=500)

    assert _latency(api) == ["health: 20 unexpected answers"]


def test_run_latency_reports_a_slow_p95() -> None:
    api = FakeApi(limit=100_000)

    problems = _latency(api, budget=0.0)

    assert len(problems) == 2
    assert problems[0].startswith("health: p95 ")
    assert problems[1].startswith("process: p95 ")
    assert all(p.endswith("is over the 0.00 s budget") for p in problems)


def test_run_latency_without_headers() -> None:
    api = FakeApi(headers=False)

    assert _latency(api) == ["no ratelimit headers on POST /"]
    assert api.health_checks == 0


# --- main --------------------------------------------------------------------


def test_main_latency_passes_the_options(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[tuple[str, int, int, float]] = []

    async def fake(
        base_url: str, *, total: int, concurrency: int, budget: float
    ) -> list[str]:
        calls.append((base_url, total, concurrency, budget))
        return []

    monkeypatch.setattr(loadcheck, "run_latency", fake)

    argv = ["latency", "--base-url", "http://x.test:1", "--requests", "7"]
    argv += ["--concurrency", "3", "--p95-budget", "0.5"]
    assert loadcheck.main(argv) == 0
    assert calls == [("http://x.test:1", 7, 3, 0.5)]
    assert capsys.readouterr().out.strip().endswith("OK")


def test_main_latency_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, int, int, float]] = []

    async def fake(
        base_url: str, *, total: int, concurrency: int, budget: float
    ) -> list[str]:
        calls.append((base_url, total, concurrency, budget))
        return []

    monkeypatch.setattr(loadcheck, "run_latency", fake)

    assert loadcheck.main(["latency"]) == 0
    assert calls == [
        (DEFAULT_BASE_URL, LATENCY_REQUESTS, LATENCY_CONCURRENCY, P95_BUDGET_SECONDS)
    ]


def test_main_ratelimit(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, int]] = []

    async def fake(base_url: str, *, extra: int) -> list[str]:
        calls.append((base_url, extra))
        return []

    monkeypatch.setattr(loadcheck, "run_ratelimit", fake)

    assert loadcheck.main(["ratelimit"]) == 0
    assert calls == [(DEFAULT_BASE_URL, RATELIMIT_EXTRA)]


def test_main_reports_problems(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fake(base_url: str, *, extra: int) -> list[str]:
        return ["first problem", "second problem"]

    monkeypatch.setattr(loadcheck, "run_ratelimit", fake)

    assert loadcheck.main(["ratelimit"]) == 1
    captured = capsys.readouterr()
    assert "FAIL: first problem" in captured.err
    assert "FAIL: second problem" in captured.err
    assert "OK" not in captured.out


def test_main_cannot_reach_the_server(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fake(base_url: str, *, extra: int) -> list[str]:
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(loadcheck, "run_ratelimit", fake)

    assert loadcheck.main(["ratelimit"]) == 2
    err = capsys.readouterr().err
    assert f"cannot reach {DEFAULT_BASE_URL}" in err
    assert "connection refused" in err


def test_python_dash_m_runs_main() -> None:
    # `python -m social_downloader.loadcheck` runs the module as __main__.
    help_run = subprocess.run(
        [sys.executable, "-m", "social_downloader.loadcheck", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    no_scenario = subprocess.run(
        [sys.executable, "-m", "social_downloader.loadcheck"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert help_run.returncode == 0
    assert "ratelimit" in help_run.stdout
    assert "latency" in help_run.stdout
    assert no_scenario.returncode == 2


# --- Contract with the real server -------------------------------------------
# The tool deliberately doesn't import the server's codes (it checks the wire
# contract as a client sees it). These tests import both, so drift fails here.


def test_codes_match_the_server() -> None:
    _, unsupported = error_response(ErrorCode.LINK_UNSUPPORTED, {"service": "twitter"})
    _, limited = rate_exceeded_response(60)

    assert unsupported.error.code == LINK_UNSUPPORTED_CODE
    assert limited.error.code == RATE_EXCEEDED_CODE


def test_parse_ratelimit_reads_the_server_headers() -> None:
    decision = RateLimitDecision(allowed=True, limit=20, remaining=7, reset_seconds=42)

    assert parse_ratelimit(rate_limit_headers(decision, 60)) == FULL_STATE


def test_real_app_answers_as_the_check_expects() -> None:
    with TestClient(app) as client:
        health = client.get("/health")
        answers = [
            client.post("/", json={"url": UNSUPPORTED_LINK}, headers=dict(JSON_HEADERS))
            for _ in range(21)  # the default RATELIMIT_MAX is 20
        ]

    assert expected(
        "health", Sample(health.status_code, error_code_of(health.json()), 0)
    )

    first, last = answers[0], answers[-1]
    assert expected(
        "process", Sample(first.status_code, error_code_of(first.json()), 0)
    )
    state = parse_ratelimit(first.headers)
    assert state is not None
    assert (state.limit, state.remaining) == (20, 19)

    assert last.status_code == 429
    assert error_code_of(last.json()) == RATE_EXCEEDED_CODE
    assert parse_ratelimit(last.headers) is not None
