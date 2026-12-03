from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Final

import httpx

HTTP_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
GENERIC_USER_AGENT: Final = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"
)


def create_http_client() -> httpx.AsyncClient:
    cookies_jar = CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))
    return httpx.AsyncClient(timeout=HTTP_TIMEOUT, cookies=cookies_jar)
