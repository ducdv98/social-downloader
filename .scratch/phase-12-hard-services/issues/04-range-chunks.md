# 04: 8 MB Range chunking for large inputs

**Mode:** [new concept] full mentoring format, the owner writes the code (ADR 0036)

**What to build:** Services whose CDN throttles or rejects full downloads (VK, YouTube) are read through the internal tunnel in 8 MB `Range` chunks, with a retry for a failed chunk.

**Blocked by:** 01

**Status:** ready-for-agent

- [ ] A per-service switch that makes the internal tunnel fetch in 8 MB chunks and join them into one stream
- [ ] A failed chunk is retried; a repeated failure ends the stream with a clear error
- [ ] A client disconnect cancels the chunk in flight
- [ ] Local CDN tests check byte-exact output, the last short chunk, and a server that ignores `Range`
- [ ] Tests are green, ruff and mypy are clean
- [ ] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
