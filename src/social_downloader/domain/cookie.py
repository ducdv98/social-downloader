"""A cookie as the operator writes it ("a=1; b=2") and Set-Cookie parsing.

cobalt: `processing/cookie/cookie.js` and `updateCookie` in `manager.js`.
Pure: no files, no HTTP.
"""

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime


class Cookie:
    def __init__(self, values: Mapping[str, str] | None = None) -> None:
        self._values: dict[str, str] = dict(values or {})

    @classmethod
    def from_string(cls, text: str) -> "Cookie":
        # Like cobalt: split on "; ", the value is everything after the first "=".
        values: dict[str, str] = {}
        for part in text.split("; "):
            key, _, value = part.partition("=")
            values[key] = value
        return cls(values)

    def set(self, key: str, value: str) -> bool:
        """Store a value; True when it changed."""
        if key in self._values and self._values[key] == value:
            return False
        self._values[key] = value
        return True

    def unset(self, keys: Iterable[str]) -> bool:
        changed = False
        for key in keys:
            if key in self._values:
                del self._values[key]
                changed = True
        return changed

    def values(self) -> dict[str, str]:
        return dict(self._values)

    def __str__(self) -> str:
        return "; ".join(f"{k}={v}" for k, v in self._values.items())

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Cookie) and self._values == other._values

    def __repr__(self) -> str:
        # Values are secrets (tokens): show the names only.
        return f"Cookie({list(self._values)})"


def parse_set_cookie(
    headers: Iterable[str], *, now: datetime | None = None
) -> tuple[dict[str, str], list[str]]:
    """Split Set-Cookie header values into (values to set, names to remove).

    A cookie that has already expired (Expires in the past, or Max-Age of 0 or less)
    removes the name, like cobalt's `updateCookie`. Attributes other than expiry
    (Path, Domain, Secure, ...) are ignored; values are kept undecoded.
    """
    current = now or datetime.now(UTC)
    to_set: dict[str, str] = {}
    to_remove: list[str] = []
    for header in headers:
        first, *attributes = header.split(";")
        name, equals, value = first.strip().partition("=")
        if not equals or not name:
            continue
        expired = False
        for attribute in attributes:
            key, _, raw = attribute.strip().partition("=")
            key = key.lower()
            if key == "max-age":
                try:
                    expired = expired or int(raw) <= 0
                except ValueError:
                    pass
            elif key == "expires":
                try:
                    expires = parsedate_to_datetime(raw)
                except (TypeError, ValueError):
                    continue
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=UTC)
                expired = expired or expires < current
        if expired:
            to_remove.append(name)
        else:
            to_set[name] = value
    return to_set, to_remove
