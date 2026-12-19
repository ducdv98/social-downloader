from collections.abc import Mapping
from http.cookiejar import CookieJar, DefaultCookiePolicy
from importlib import metadata
from typing import Final

import httpx
from httpx._utils import get_environment_proxies

HTTP_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
GENERIC_USER_AGENT: Final = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"
)

# The VK Video iOS app's user agent, used for its API and CDN (cobalt `vkClientAgent`).
VK_CLIENT_AGENT: Final = (
    "com.vk.vkvideo.prod/1955 (iPhone, iOS 16.7.15, iPhone10,4, Scale/2.0) SAK/1.135"
)

SERVICE_HEADERS: Final[Mapping[str, Mapping[str, str]]] = {
    "bilibili": {"referer": "https://www.bilibili.com/"},
    "tiktok": {"referer": "https://www.tiktok.com/"},
    "vk": {"user-agent": VK_CLIENT_AGENT},
    "youtube": {
        "accept": "*/*",
        "origin": "https://www.youtube.com",
        "referer": "https://www.youtube.com",
        "dnt": "?1",
    },
}

APP_USER_AGENT: Final = (
    f"social-downloader/{metadata.version('social-downloader')} "
    "(+https://github.com/ducdv98/social-downloader)"
)

PROBE_TIMEOUT: Final = httpx.Timeout(3.0)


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


def outbound_proxy_routes() -> dict[str, str | None]:
    routes = get_environment_proxies()
    if routes.get("http://") is not None:
        routes.setdefault("https://", routes["http://"])
    return routes


def create_http_client(
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    mounts: Mapping[str, httpx.AsyncBaseTransport | None] | None = None,
) -> httpx.AsyncClient:
    cookies_jar = CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))
    if transport is None:
        transport = httpx.AsyncHTTPTransport()
        proxy_mounts = {
            pattern: None if proxy is None else httpx.AsyncHTTPTransport(proxy=proxy)
            for pattern, proxy in outbound_proxy_routes().items()
        }
        mounts = {**proxy_mounts, **(mounts or {})}
    return httpx.AsyncClient(
        timeout=HTTP_TIMEOUT, cookies=cookies_jar, transport=transport, mounts=mounts
    )


async def probe_length(
    client: httpx.AsyncClient, url: str, headers: Mapping[str, str]
) -> int | None:
    try:
        response = await client.head(
            url, headers=headers, timeout=PROBE_TIMEOUT, follow_redirects=True
        )
    except httpx.HTTPError:
        return None

    if response.status_code != 200:
        return None

    content_length = response.headers.get("content-length")
    if content_length is None:
        return None
    try:
        return int(content_length)
    except ValueError:
        return None
