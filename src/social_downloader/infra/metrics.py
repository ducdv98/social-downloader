"""Prometheus counters (ADR 0043).

Labels are bounded sets only: a service key, an error code, a processing type, a rule
name, a status code. Never a URL, an id or an address. Updating a counter is a
function call in memory (or a write to a memory-mapped file with several workers), so
the request path does no extra I/O.

With several workers each process counts for itself and `prometheus_client` adds the
files up when `/metrics` is read. That mode is on when `PROMETHEUS_MULTIPROC_DIR` is
set before the first import of `prometheus_client`; `__main__.serve` does it.
"""

import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Final

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    REGISTRY,
    CollectorRegistry,
    Counter,
    generate_latest,
    multiprocess,
    values,
)

MULTIPROC_ENV: Final = "PROMETHEUS_MULTIPROC_DIR"
NAMESPACE: Final = "social_downloader"

REQUESTS: Final = Counter(
    "requests_total",
    "Answers of POST /, by service and outcome (redirect, tunnel, picker, ..., error).",
    ["service", "outcome"],
    namespace=NAMESPACE,
)
ERRORS: Final = Counter(
    "errors_total",
    "Error answers of POST /, by service and error code.",
    ["service", "code"],
    namespace=NAMESPACE,
)
RATE_LIMIT_HITS: Final = Counter(
    "rate_limit_hits_total",
    "Requests refused by a rate limit rule (api, tunnel, session).",
    ["rule"],
    namespace=NAMESPACE,
)
TUNNELS_CREATED: Final = Counter(
    "tunnels_created_total",
    "Tunnels created by POST /, by processing type.",
    ["processing"],
    namespace=NAMESPACE,
)
TUNNEL_ANSWERS: Final = Counter(
    "tunnel_answers_total",
    "Answers of GET /tunnel, by processing type and HTTP status.",
    ["processing", "status"],
    namespace=NAMESPACE,
)
TUNNEL_TRANSPLANTS: Final = Counter(
    "tunnel_transplants_total",
    "YouTube media URL refreshes, by outcome.",
    ["outcome"],
    namespace=NAMESPACE,
)


def is_multiprocess() -> bool:
    """True when the counters of this process live in files (several workers)."""
    return values.ValueClass is not values.MutexValue


def render() -> tuple[bytes, str]:
    """The text a Prometheus server scrapes, and its content type."""
    if is_multiprocess():
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)  # type: ignore[no-untyped-call]
        return generate_latest(registry), CONTENT_TYPE_LATEST
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST


@contextmanager
def multiprocess_directory() -> Iterator[str]:
    """A fresh directory for the workers' counter files, removed when serving ends.

    Set before the workers start: they inherit the variable, and only then do they
    choose file-backed counters.
    """
    previous = os.environ.get(MULTIPROC_ENV)
    path = tempfile.mkdtemp(prefix="social-downloader-metrics-")
    os.environ[MULTIPROC_ENV] = path
    try:
        yield path
    finally:
        if previous is None:
            os.environ.pop(MULTIPROC_ENV, None)
        else:
            os.environ[MULTIPROC_ENV] = previous
        shutil.rmtree(path, ignore_errors=True)
