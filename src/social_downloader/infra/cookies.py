"""Cookies from a JSON file, one list of "a=1; b=2" strings per service.

cobalt: `processing/cookie/manager.js`. Differences, on purpose (ADR 0039):

- Several workers are separate processes here. Each keeps its own copy and, when it
  flushes, re-reads the file under an exclusive lock, applies only the cookies it
  changed, and replaces the file atomically. Another worker's changes survive, and
  the merged state becomes this worker's copy.
- The file is written only when something changed, from a timer (`FLUSH_INTERVAL`).
"""

import asyncio
import contextlib
import fcntl
import json
import os
import random
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, Final

import structlog

from social_downloader.domain.cookie import Cookie, parse_set_cookie

FLUSH_INTERVAL_SECONDS: Final = 60
VALID_SERVICES: Final = frozenset(
    {"instagram", "instagram_bearer", "reddit", "twitter", "youtube", "vimeo_bearer"}
)

logger = structlog.get_logger(__name__)


class CookieHandle:
    """One cookie picked from the store: `service` and `index` say where it lives."""

    def __init__(self, service: str, index: int, cookie: Cookie) -> None:
        self.service = service
        self.index = index
        self.cookie = cookie


class CookieStore:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._cookies: dict[str, list[Cookie]] = {}
        self._invalid: dict[str, Any] = {}  # written back exactly as read
        self._dirty: set[tuple[str, int]] = set()

    # --- loading ---

    @classmethod
    def load(cls, path: Path | None) -> "CookieStore":
        store = cls(path)
        if path is None:
            return store
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("the file must hold a JSON object")
        except (OSError, ValueError):
            logger.warning("cookies.load_failed", path=str(path), exc_info=True)
            return store
        store._cookies, store._invalid = _split(raw)
        logger.info("cookies.loaded", services=sorted(store._cookies))
        return store

    # --- use ---

    def get(self, service: str) -> CookieHandle | None:
        if service not in VALID_SERVICES:
            logger.error("cookies.service_not_allowed", service=service)
            return None
        cookies = self._cookies.get(service)
        if not cookies:
            return None
        index = random.randrange(len(cookies))  # noqa: S311  (not a secret)
        return CookieHandle(service, index, cookies[index])

    def update_values(self, handle: CookieHandle, values: Mapping[str, str]) -> bool:
        changed = False
        for key, value in values.items():
            changed = handle.cookie.set(key, value) or changed
        if changed:
            self._dirty.add((handle.service, handle.index))
        return changed

    def update_from_headers(
        self, handle: CookieHandle | None, set_cookie_headers: list[str]
    ) -> bool:
        if handle is None:
            return False
        to_set, to_remove = parse_set_cookie(set_cookie_headers)
        removed = handle.cookie.unset(to_remove)
        if removed:
            self._dirty.add((handle.service, handle.index))
        return self.update_values(handle, to_set) or removed

    # --- saving ---

    @property
    def dirty(self) -> bool:
        return bool(self._dirty)

    def flush(self) -> bool:
        """Write the changes; True when the file was written. Blocking."""
        if self._path is None or not self._dirty:
            return False
        changed = {key: str(self._cookies[key[0]][key[1]]) for key in self._dirty}
        self._dirty = set()
        try:
            with _locked(self._path):
                on_disk = _read_object(self._path)
                for (service, index), text in changed.items():
                    entries = on_disk.get(service)
                    if isinstance(entries, list) and index < len(entries):
                        entries[index] = text
                _write_atomically(self._path, on_disk)
                self._cookies, self._invalid = _split(on_disk, log=False)
        except OSError:
            logger.warning("cookies.write_failed", path=str(self._path), exc_info=True)
            self._dirty.update(changed)
            return False
        return True

    async def flush_forever(self, interval: float = FLUSH_INTERVAL_SECONDS) -> None:
        while True:
            await asyncio.sleep(interval)
            await asyncio.to_thread(self.flush)


def _split(
    raw: dict[str, Any], *, log: bool = True
) -> tuple[dict[str, list[Cookie]], dict[str, Any]]:
    cookies: dict[str, list[Cookie]] = {}
    invalid: dict[str, Any] = {}
    for service, entries in raw.items():
        if service not in VALID_SERVICES:
            if log:
                logger.warning("cookies.unknown_service", service=service)
        elif not isinstance(entries, list):
            if log:
                logger.warning("cookies.not_a_list", service=service)
        elif any(not isinstance(entry, str) for entry in entries):
            if log:
                logger.warning("cookies.non_string_entry", service=service)
        else:
            cookies[service] = [Cookie.from_string(entry) for entry in entries]
            continue
        invalid[service] = entries
    return cookies, invalid


def _read_object(path: Path) -> dict[str, Any]:
    """The file's object; {} when it is missing. Raises OSError when it is unreadable.

    A file that exists but doesn't parse must not be replaced by our few changes:
    that would erase the operator's other cookies.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    try:
        raw = json.loads(text)
    except ValueError as error:
        raise OSError(f"{path} is not valid JSON") from error
    if not isinstance(raw, dict):
        raise OSError(f"{path} does not hold a JSON object")
    return raw


@contextlib.contextmanager
def _locked(path: Path) -> Iterator[None]:
    # A separate lock file: the data file itself is replaced, so its lock would be lost.
    lock_path = path.with_name(path.name + ".lock")
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _write_atomically(path: Path, data: dict[str, Any]) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, indent=4), encoding="utf-8")
    os.replace(temporary, path)
