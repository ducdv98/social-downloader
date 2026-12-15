"""Load smoke check against a running deployment (Phase 8, item 4; ADR 0029).

Run it with `uv run python -m social_downloader.loadcheck ratelimit|latency`.
The server never imports this module. cobalt has no load test: its only runner,
api/src/util/test.js, sends live service links one at a time.

The check never calls TikTok or Twitter. It uses GET /health and POST / with a
link that fails inside our own pipeline (link.unsupported), so it measures our
stack and nothing else.
"""

import argparse
import asyncio
import statistics
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, assert_never

import httpx

DEFAULT_BASE_URL: Final = "http://127.0.0.1:9000"
# A known service with a path no pattern matches: the full pipeline runs, including
# the rate limit, and the answer is 400 link.unsupported without any network call.
UNSUPPORTED_LINK: Final = "https://twitter.com/u"
JSON_HEADERS: Final[Mapping[str, str]] = {
    "accept": "application/json",
    "content-type": "application/json",
}
# Plain strings, not the server's enums: this is a client checking the wire contract.
LINK_UNSUPPORTED_CODE: Final = "error.api.link.unsupported"
RATE_EXCEEDED_CODE: Final = "error.api.rate_exceeded"

LATENCY_REQUESTS: Final = 1000
LATENCY_CONCURRENCY: Final = 50
P95_BUDGET_SECONDS: Final = 1.0
REQUEST_TIMEOUT: Final = httpx.Timeout(10.0)

RATELIMIT_EXTRA: Final = 10  # requests sent beyond what is left in the window
RATELIMIT_BURST_MAX: Final = 500  # refuse a limit left high by a latency run
MIN_RESET_SECONDS: Final = 5  # wait for a fresh window when less is left

SCENARIOS: Final = ("ratelimit", "latency")

type Target = Literal["health", "process"]


@dataclass(frozen=True)
class Sample:
    status: int | None  # None: no answer (transport error)
    error_code: str | None
    seconds: float


@dataclass(frozen=True)
class Summary:
    count: int
    failures: int
    p50: float
    p95: float
    max: float
    requests_per_second: float


@dataclass(frozen=True)
class RateLimitState:
    limit: int
    remaining: int
    reset_seconds: int


def error_code_of(body: object) -> str | None:
    if not isinstance(body, dict):
        return None
    error = body.get("error")
    if not isinstance(error, dict):
        return None
    code = error.get("code")
    return code if isinstance(code, str) else None


def parse_ratelimit(headers: Mapping[str, str]) -> RateLimitState | None:
    values: list[int] = []
    for name in ("ratelimit-limit", "ratelimit-remaining", "ratelimit-reset"):
        raw = headers.get(name)
        if raw is None:
            return None
        try:
            values.append(int(raw))
        except ValueError:
            return None
    limit, remaining, reset_seconds = values
    return RateLimitState(limit=limit, remaining=remaining, reset_seconds=reset_seconds)


def expected(target: Target, sample: Sample) -> bool:
    match target:
        case "health":
            return sample.status == 200
        case "process":
            return sample.status == 400 and sample.error_code == LINK_UNSUPPORTED_CODE
        case _:
            assert_never(target)


def summarize(samples: Sequence[Sample], *, target: Target, elapsed: float) -> Summary:
    # statistics.quantiles needs two data points on Python 3.12 (3.13 accepts one).
    if len(samples) < 2:
        raise ValueError("summarize needs at least two samples")
    if elapsed <= 0:
        raise ValueError("elapsed must be positive")
    seconds = [sample.seconds for sample in samples]
    cuts = statistics.quantiles(seconds, n=100, method="inclusive")  # 99 cut points
    return Summary(
        count=len(samples),
        failures=sum(1 for sample in samples if not expected(target, sample)),
        p50=cuts[49],
        p95=cuts[94],
        max=max(seconds),
        requests_per_second=len(samples) / elapsed,
    )


def format_summary(target: Target, summary: Summary) -> str:
    return (
        f"{target}: {summary.count} requests, {summary.failures} unexpected, "
        f"p50 {summary.p50 * 1000:.1f} ms, p95 {summary.p95 * 1000:.1f} ms, "
        f"max {summary.max * 1000:.1f} ms, "
        f"{summary.requests_per_second:.0f} requests/s"
    )


def check_latency(target: Target, summary: Summary, *, budget: float) -> list[str]:
    problems: list[str] = []
    if summary.failures > 0:
        problems.append(f"{target}: {summary.failures} unexpected answers")
    if summary.p95 > budget:
        problems.append(
            f"{target}: p95 {summary.p95:.2f} s is over the {budget:.2f} s budget"
        )
    return problems


def check_ratelimit(samples: Sequence[Sample], *, remaining: int) -> list[str]:
    passed = sum(1 for sample in samples if expected("process", sample))
    limited = sum(
        1
        for sample in samples
        if sample.status == 429 and sample.error_code == RATE_EXCEEDED_CODE
    )
    other = len(samples) - passed - limited
    should_be_limited = len(samples) - remaining

    problems: list[str] = []
    if passed != remaining:
        problems.append(
            f"{passed} requests passed where {remaining} were left: "
            "the workers do not share one counter"
        )
    if limited != should_be_limited:
        problems.append(f"{limited} requests got 429, expected {should_be_limited}")
    if other > 0:
        problems.append(f"{other} answers were neither link.unsupported nor 429")
    return problems


async def send(client: httpx.AsyncClient, target: Target) -> Sample:
    # perf_counter is monotonic: unlike time.time(), a clock change can't skew it.
    start = time.perf_counter()
    try:
        match target:
            case "health":
                response = await client.get("/health")
            case "process":
                response = await client.post(
                    "/", json={"url": UNSUPPORTED_LINK}, headers=JSON_HEADERS
                )
            case _:
                assert_never(target)
    except httpx.TransportError:
        return Sample(status=None, error_code=None, seconds=time.perf_counter() - start)

    body: object
    try:
        body = response.json()
    except ValueError:  # an empty or non-JSON body
        body = None
    return Sample(
        status=response.status_code,
        error_code=error_code_of(body),
        seconds=time.perf_counter() - start,
    )


async def send_limited(
    client: httpx.AsyncClient, target: Target, semaphore: asyncio.Semaphore
) -> Sample:
    async with semaphore:
        return await send(client, target)


async def probe(client: httpx.AsyncClient) -> RateLimitState | None:
    # A TransportError goes through on purpose: main() reports it.
    response = await client.post(
        "/", json={"url": UNSUPPORTED_LINK}, headers=JSON_HEADERS
    )
    return parse_ratelimit(response.headers)


async def run_burst(
    client: httpx.AsyncClient, target: Target, *, total: int, concurrency: int
) -> tuple[list[Sample], float]:
    # All `total` tasks start at once; the semaphore lets `concurrency` of them
    # send at a time. gather returns the results in the order of the tasks.
    semaphore = asyncio.Semaphore(concurrency)
    start = time.perf_counter()
    samples = await asyncio.gather(
        *(send_limited(client, target, semaphore) for _ in range(total))
    )
    return list(samples), time.perf_counter() - start


async def run_latency(
    base_url: str, *, total: int, concurrency: int, budget: float
) -> list[str]:
    async with httpx.AsyncClient(
        base_url=base_url,
        timeout=REQUEST_TIMEOUT,
        limits=httpx.Limits(max_connections=concurrency),
    ) as client:
        state = await probe(client)
        if state is None:
            return ["no ratelimit headers on POST /"]
        if state.remaining < total:
            return [
                f"only {state.remaining} requests are left in the window "
                f"(RATELIMIT_MAX is {state.limit}); restart the API with "
                f"RATELIMIT_MAX of at least {total + 1}"
            ]

        problems: list[str] = []
        targets: tuple[Target, ...] = ("health", "process")
        for target in targets:
            samples, elapsed = await run_burst(
                client, target, total=total, concurrency=concurrency
            )
            summary = summarize(samples, target=target, elapsed=elapsed)
            print(format_summary(target, summary))
            problems += check_latency(target, summary, budget=budget)
        return problems


async def run_ratelimit(base_url: str, *, extra: int) -> list[str]:
    async with httpx.AsyncClient(
        base_url=base_url,
        timeout=REQUEST_TIMEOUT,
        limits=httpx.Limits(max_connections=RATELIMIT_BURST_MAX + extra),
    ) as client:
        state = await probe(client)
        if state is None:
            return ["no ratelimit headers on POST /"]
        # Start in a fresh window, so a reset in the middle can't spoil the count.
        if state.remaining == 0 or state.reset_seconds < MIN_RESET_SECONDS:
            wait = state.reset_seconds + 1
            print(f"ratelimit: waiting {wait} s for a fresh window")
            await asyncio.sleep(wait)
            state = await probe(client)
            if state is None:
                return ["no ratelimit headers on POST /"]
        if state.remaining > RATELIMIT_BURST_MAX:
            return [
                f"{state.remaining} requests are left in the window (RATELIMIT_MAX "
                f"is {state.limit}); restart the API with the default RATELIMIT_MAX"
            ]

        total = state.remaining + extra
        samples, _ = await run_burst(client, "process", total=total, concurrency=total)
        print(f"ratelimit: {state.remaining} left in the window, sent {total}")
        return check_ratelimit(samples, remaining=state.remaining)


def positive_int(text: str) -> int:
    # argparse prints an ArgumentTypeError's message as it is.
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1: {text!r}")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m social_downloader.loadcheck",
        description="Load smoke check against a running social-downloader.",
    )
    parser.add_argument("scenario", choices=SCENARIOS)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--requests", type=positive_int, default=LATENCY_REQUESTS)
    parser.add_argument("--concurrency", type=positive_int, default=LATENCY_CONCURRENCY)
    parser.add_argument("--p95-budget", type=float, default=P95_BUDGET_SECONDS)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # Namespace attributes are Any to mypy, so each one gets a typed name.
    scenario: str = args.scenario
    base_url: str = args.base_url
    total: int = args.requests
    concurrency: int = args.concurrency
    budget: float = args.p95_budget

    try:
        if scenario == "ratelimit":
            problems = asyncio.run(run_ratelimit(base_url, extra=RATELIMIT_EXTRA))
        else:
            problems = asyncio.run(
                run_latency(
                    base_url, total=total, concurrency=concurrency, budget=budget
                )
            )
    except httpx.TransportError as exc:
        print(f"cannot reach {base_url}: {exc}", file=sys.stderr)
        return 2

    for problem in problems:
        print(f"FAIL: {problem}", file=sys.stderr)
    if problems:
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
