# 14: Live test suite on a schedule

**Mode:** [task] CI work; Claude writes it on request

**What to build:** A test suite that fetches one real link per supported service and checks that the answer is not an error, run by a scheduled CI job that does not block pull requests. Each later service ticket adds its own link.

**Blocked by:** None (can start immediately)

**Status:** done (2026-12-19)

- [x] A pytest marker for live tests, off by default
- [x] One link per service already done, with a table to add to
- [x] A scheduled GitHub Actions job (and a manual trigger) that runs only the live tests and shows which service broke
- [x] README says how to run the live tests locally
- [x] Tests are green, ruff and mypy are clean
- [x] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
