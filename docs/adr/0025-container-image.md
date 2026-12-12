# 0025: A two-stage Debian image with ffmpeg from apt, run as a non-root user

- **Status:** Accepted
- **Date:** 2026-12-12

## Context
Phase 8 runs the service in Docker. The image needs Python 3.12, the locked
dependencies, our package, the `ffmpeg` binary (merge, remux, mute, audio, GIF) and
a start command. ADR 0022 gave us the `social-downloader` entry point and JSON logs
on stdout, and ADR 0023 gave us `GET /health` for a `HEALTHCHECK`.

cobalt's `Dockerfile` has two stages on `node:24-alpine`: `build` runs
`pnpm install --prod --frozen-lockfile` and `pnpm deploy`, and `api` copies the
result with `--chown=node:node`, copies `.git` (for the commit and branch in `GET /`),
switches to `USER node`, `EXPOSE 9000` and runs `CMD ["node", "src/cobalt"]`. It ships
ffmpeg through the npm package `ffmpeg-static` and has no `HEALTHCHECK`.

## Options considered
1. **One stage with uv in it**, started with `uv run`. Simple, but uv ships in the
   image, and `uv run` tries to sync `.venv` at start.
2. **Alpine base.** Smaller, but musl instead of glibc, so some wheels build from source.
3. **Two stages on `python:3.12-slim-trixie`**: a `builder` with uv that fills
   `/app/.venv`, and a `runtime` with ffmpeg from apt that copies only `.venv`.

## Decision
Option 3 (`Dockerfile`, `.dockerignore`).

- Both stages use the same tag, pinned to Debian 13, because `.venv/bin/python`
  links to `/usr/local/bin/python3.12` and the scripts start with
  `#!/app/.venv/bin/python3`, so `.venv` must stay at `/app/.venv`.
- `builder`: uv 0.12.3 copied from `ghcr.io/astral-sh/uv`; `UV_COMPILE_BYTECODE=1`,
  `UV_LINK_MODE=copy`, `UV_PYTHON_DOWNLOADS=0`; `uv sync --locked --no-dev
  --no-install-project` after copying only `pyproject.toml`, `uv.lock` and
  `.python-version` (so a code edit reuses the dependency layer), then
  `uv sync --locked --no-dev --no-editable` after `README.md` and `src`. Both
  syncs use a cache mount. `--no-editable` puts our package inside `.venv`, so the
  runtime stage needs no `src/`.
- `runtime`: `apt-get install --no-install-recommends ffmpeg` in one `RUN` with the
  list cleanup; a user `app` with uid and gid 10001, no home and `nologin` (no
  `--system`, which expects ids below 1000); `.venv` copied **without** `--chown`, so
  root owns the code and `app` can only read and run it (unlike cobalt); `PATH`
  starts with `/app/.venv/bin`; `USER app`; `EXPOSE 9000`.
- `HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3` runs a
  `python -c` one-liner with `urllib.request` against
  `http://127.0.0.1:$API_PORT/health` (default 9000), because the slim image has no
  `curl`.
- `CMD ["social-downloader"]` in exec form, so the server is process 1 and gets
  `SIGTERM` from `docker stop`.
- `.dockerignore` is an allowlist (`*`, then `pyproject.toml`, `uv.lock`,
  `.python-version`, `README.md`, `src/`, minus `**/__pycache__`), so `.git`, `.venv`
  and `.env` files never reach the build.
- No `.git` in the image: `GitInfo` already leaves `commit` and `branch` as `None`.
- `domain/url.py::_EXTRACTOR` now passes `cache_dir=None`. Without a home folder,
  tldextract could not write its cache and logged `unable to cache ...` on the first
  `POST /`; the bundled snapshot is read into memory instead, so the domain layer
  no longer writes to disk.

## Consequences
- The image is 603 MB, mostly ffmpeg and its libraries (Debian's ffmpeg 7.1.6, with
  `libmp3lame`, `libopus` and `libvorbis`).
- Plain `docker run` only reports `healthy` or `unhealthy`; it doesn't restart the
  container. ADR 0023's Context says repeated failures make Docker restart it; that
  is only true for orchestrators (compose `depends_on` conditions, Swarm), and
  Kubernetes ignores `HEALTHCHECK` for its own probes.
- One process, in-memory stores, as with `uv run social-downloader`. Workers and
  Redis are Phase 8 items 2 and 3 (open questions 33, 51, 53, 56).
- Inside the container the server must keep a port of 1024 or above, because `app`
  can't bind lower ports; `docker run -p 80:9000` maps it.
- Checked live on 2026-12-12: the build has no warnings; `GET /health` gave
  `{"status":"ok"}`, `docker ps` showed `healthy`, `id` gave `uid=10001(app)`,
  writing to `/app/.venv` gave `Permission denied`, `POST /` with a made-up tweet
  gave `error.api.fetch.empty`, the log had only JSON lines and no tldextract
  warning, and `docker stop` took 0.34 s.
