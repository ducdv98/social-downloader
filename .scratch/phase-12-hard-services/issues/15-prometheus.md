# 15: Prometheus metrics

**Mode:** [new concept] full mentoring format, the owner writes the code (ADR 0036)

**What to build:** A `/metrics` endpoint exposes request counts, errors by code, rate-limit hits and tunnel counts for a Prometheus scraper (open question 54).

**Blocked by:** None (can start immediately)

**Status:** done (2026-12-19)

- [x] Metric names and labels settled in an ADR, with label values kept low-cardinality (service key and error code, never URLs)
- [x] Counters updated by the request path without extra I/O
- [x] Works with several uvicorn workers (multiprocess mode or the chosen design)
- [x] Access to `/metrics` is restricted as the ADR decides
- [x] Tests read the endpoint after known requests
- [x] Tests are green, ruff and mypy are clean
- [x] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
