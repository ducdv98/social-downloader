from collections.abc import Mapping
from http.cookiejar import CookieJar, DefaultCookiePolicy
from importlib import metadata
from typing import Final

import httpx

HTTP_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
GENERIC_USER_AGENT: Final = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"
)

SERVICE_HEADERS: Final[Mapping[str, Mapping[str, str]]] = {
    "tiktok": {"referer": "https://www.tiktok.com/"},
}

APP_USER_AGENT: Final = (
    f"social-downloader/{metadata.version('social-downloader')} "
    "(+https://github.com/ducdv98/social-downloader)"
)


def upstream_headers(
    extractor_headers: Mapping[str, str], service: str, range_header: str | None
) -> dict[str, str]:
    headers = dict(extractor_headers)
    headers.update({"user-agent": GENERIC_USER_AGENT})
    headers.update(SERVICE_HEADERS.get(service, {}))
    headers.update({"accept-encoding": "identity"})
    if range_header is not None:
        headers["range"] = range_header
    return headers


def create_http_client() -> httpx.AsyncClient:
    cookies_jar = CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))
    return httpx.AsyncClient(timeout=HTTP_TIMEOUT, cookies=cookies_jar)
