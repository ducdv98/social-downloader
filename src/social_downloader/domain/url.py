import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

import tldextract

from social_downloader.domain.errors import ErrorCode, ExtractError

_EXTRACTOR = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)

FACEBOOK_ALIAS_KEYS = frozenset({"facebook", "fb"})
FACEBOOK_SHORT_HOST = "fb.watch"
TWITTER_ALT_HOSTS = frozenset({"x.com", "vxtwitter.com", "fixvx.com"})
TWITTER_ALLOWED_SUBDOMAINS = frozenset({"mobile", "www", ""})
VK_ALT_HOSTS = frozenset({"vkvideo.ru", "vk.ru"})
VK_ALT_DOMAINS = frozenset({"vk", "vkvideo"})
YOUTUBE_WATCH_PREFIXES = frozenset({"shorts", "live"})

QUERY_WHITELIST: dict[str, str] = {
    "bilibili": "p",
    "rutube": "p",
    "twitter": "post_id",
    "youtube": "v",
}

_ALWAYS_ALLOWED_SUBDOMAINS: frozenset[str] = frozenset({"www", ""})

_PARAM_NAME = r":([a-zA-Z0-9]+)"
_CHARSET = r"a-zA-Z0-9_~ %@.:-"
_DIGITS = re.compile(r"[0-9]+")
# ASCII characters that new URL() leaves unescaped in a path (WHATWG URL standard).
# quote() never escapes letters, digits and "_.-~", so they are not listed.
_PATH_SAFE = "!$%&'()*+,/:;=@[\\]|"


def compile_pattern(pattern: str) -> re.Pattern[str]:
    """Compile a cobalt-style pattern (":user/status/:id") to a regex."""

    chunks = re.split(_PARAM_NAME, pattern)
    pieces: list[str] = []

    for i, chunk in enumerate(chunks):
        if i % 2 == 0:
            # Even index: literal text
            pieces.append(re.escape(chunk))
        else:
            # Odd index: parameter name
            pieces.append(f"(?P<{chunk}>[{_CHARSET}]+)")

    return re.compile("".join(pieces))


def _facebook_tester(pattern: dict[str, str]) -> bool:
    return (
        ("shortLink" in pattern and len(pattern["shortLink"]) <= 11)
        or ("username" in pattern and len(pattern["username"]) <= 30)
        or ("caption" in pattern and len(pattern["caption"]) <= 255)
        or (
            "id" in pattern
            and len(pattern["id"]) <= 20
            and ("shareType" not in pattern or len(pattern["shareType"]) == 1)
        )
    )


def _reddit_tester(pattern: dict[str, str]) -> bool:
    def short(key: str, limit: int) -> bool:
        return key in pattern and len(pattern[key]) <= limit

    return (
        (short("id", 16) and "sub" not in pattern and "user" not in pattern)
        or (short("sub", 22) and short("id", 16))
        or (short("user", 22) and short("id", 16))
        or (short("sub", 22) and short("shareId", 16))
        or short("shortId", 16)
    )


def _patterns(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(compile_pattern(p) for p in patterns)


@dataclass(frozen=True)
class ServiceConfig:
    patterns: tuple[re.Pattern[str], ...]
    tester: Callable[[dict[str, str]], bool]
    tld: str = "com"
    subdomains: frozenset[str] | Literal["*"] = frozenset()
    pass_subdomain: bool = False  # add the matched host's subdomain to the params


SERVICES: dict[str, ServiceConfig] = {
    "twitter": ServiceConfig(
        patterns=_patterns(
            ":user/status/:id",
            ":user/status/:id/video/:index",
            ":user/status/:id/photo/:index",
            ":user/status/:id/mediaviewer",
            ":user/status/:id/mediaViewer",
            "i/bookmarks?post_id=:id",
        ),
        # Deviation from cobalt (ADR 0003): cobalt checks length only. We also
        # require ASCII digits, since Python int() raises where JS Number() is NaN.
        tester=lambda pattern: (
            "id" in pattern
            and _DIGITS.fullmatch(pattern["id"]) is not None
            and len(pattern["id"]) < 20
        ),  # Twitter IDs are 19 digits or less
        subdomains=frozenset({"mobile"}),
    ),
    "youtube": ServiceConfig(
        patterns=_patterns("watch?v=:id", "embed/:id", "watch/:id", "v/:id"),
        tester=lambda pattern: (
            "id" in pattern and len(pattern["id"]) <= 11
        ),  # YouTube IDs are 11 characters
        subdomains=frozenset({"m", "music"}),
    ),
    "streamable": ServiceConfig(
        patterns=_patterns(":id", "o/:id", "s/:id", "e/:id"),
        tester=lambda pattern: "id" in pattern and len(pattern["id"]) <= 6,
    ),
    "tiktok": ServiceConfig(
        patterns=_patterns(
            ":user/video/:postId",
            "i18n/share/video/:postId",
            ":shortLink",
            "t/:shortLink",
            ":user/photo/:postId",
            "v/:postId.html",
        ),
        tester=lambda pattern: (
            ("postId" in pattern and len(pattern["postId"]) <= 21)
            or ("shortLink" in pattern and len(pattern["shortLink"]) <= 21)
        ),
        subdomains=frozenset({"vt", "vm", "m", "t", "pro"}),
    ),
    "facebook": ServiceConfig(
        patterns=_patterns(
            "_shortLink/:shortLink",
            ":username/videos/:caption/:id",
            ":username/videos/:id",
            "reel/:id",
            "share/:shareType/:id",
        ),
        tester=_facebook_tester,
        subdomains=frozenset({"web", "m"}),
    ),
    "bilibili": ServiceConfig(
        patterns=_patterns(
            "video/:comId",
            "video/:comId?p=:partId",
            "_shortLink/:comShortLink",
            "_tv/:lang/video/:tvId",
            "_tv/video/:tvId",
        ),
        tester=lambda pattern: (
            (
                "comId" in pattern
                and len(pattern["comId"]) <= 12
                and len(pattern.get("partId", "")) <= 3
            )
            or ("comShortLink" in pattern and len(pattern["comShortLink"]) <= 16)
            or ("tvId" in pattern and len(pattern["tvId"]) <= 24)
        ),
        subdomains=frozenset({"m"}),
    ),
    "loom": ServiceConfig(
        patterns=_patterns("share/:id", "embed/:id"),
        tester=lambda pattern: "id" in pattern and len(pattern["id"]) <= 32,
    ),
    "snapchat": ServiceConfig(
        patterns=_patterns(
            ":shortLink",
            "spotlight/:spotlightId",
            "add/:username/:storyId",
            "u/:username/:storyId",
            "add/:username",
            "u/:username",
            "t/:shortLink",
            "o/:spotlightId",
        ),
        tester=lambda pattern: (
            (
                "username" in pattern
                and len(pattern["username"]) <= 32
                and len(pattern.get("storyId", "")) <= 255
            )
            or ("spotlightId" in pattern and len(pattern["spotlightId"]) <= 255)
            or ("shortLink" in pattern and len(pattern["shortLink"]) <= 16)
        ),
        subdomains=frozenset({"t", "story"}),
    ),
    "rutube": ServiceConfig(
        patterns=_patterns(
            "video/:id",
            "play/embed/:id",
            "shorts/:id",
            "yappy/:yappyId",
            "video/private/:id?p=:key",
            "video/private/:id",
        ),
        tester=lambda pattern: (
            (
                "id" in pattern
                and len(pattern["id"]) == 32
                and len(pattern.get("key", "")) <= 32
            )
            or ("yappyId" in pattern and len(pattern["yappyId"]) == 32)
        ),
        tld="ru",
    ),
    "dailymotion": ServiceConfig(
        patterns=_patterns("video/:id"),
        tester=lambda pattern: "id" in pattern and len(pattern["id"]) <= 32,
    ),
    "soundcloud": ServiceConfig(
        patterns=_patterns(":author/:song/s-:accessKey", ":author/:song", ":shortLink"),
        tester=lambda pattern: (
            (
                "author" in pattern
                and len(pattern["author"]) <= 255
                and len(pattern.get("song", "")) <= 255
                and "song" in pattern
            )
            or ("shortLink" in pattern and len(pattern["shortLink"]) <= 32)
        ),
        subdomains=frozenset({"on", "m"}),
    ),
    "vimeo": ServiceConfig(
        patterns=_patterns(
            ":id",
            "video/:id",
            ":id/:password",
            "channels/:user/:id",
            "groups/:groupId/videos/:id",
        ),
        tester=lambda pattern: (
            "id" in pattern
            and len(pattern["id"]) <= 11
            and len(pattern.get("password", "")) < 16
        ),
        subdomains=frozenset({"player"}),
    ),
    "vk": ServiceConfig(
        # Deviation from cobalt (ADR 0041): the order. `video-1_2_key` also fits
        # `video:ownerId_:videoId` (owner "-1_2") and `videos-1_2` fits it too
        # (owner "s-1"), so in cobalt's order the key patterns never matched and the
        # "duplicate id" links were read as videos with a nonsense owner.
        patterns=_patterns(
            "clips:duplicateId",
            "videos:duplicateId",
            "search/video",
            "video:ownerId_:videoId_:accessKey",
            "clip:ownerId_:videoId_:accessKey",
            "video:ownerId_:videoId",
            "clip:ownerId_:videoId",
        ),
        tester=lambda pattern: (
            "ownerId" in pattern
            and len(pattern["ownerId"]) <= 10
            and len(pattern.get("videoId", "")) <= 10
            and len(pattern.get("accessKey", "")) <= 18
        ),
        subdomains=frozenset({"m"}),
    ),
    "bsky": ServiceConfig(
        patterns=_patterns("profile/:user/post/:post"),
        tester=lambda pattern: (
            "user" in pattern
            and len(pattern["user"]) <= 128
            and len(pattern.get("post", "")) <= 128
        ),
        tld="app",
    ),
    "instagram": ServiceConfig(
        patterns=_patterns(
            "p/:postId",
            "tv/:postId",
            "reel/:postId",
            "reels/:postId",
            "stories/:username/:storyId",
            # share links and username links have the same shape, so the share
            # patterns are tested first (cobalt's comment applies here too)
            "share/:shareId",
            "share/p/:shareId",
            "share/reel/:shareId",
            ":username/p/:postId",
            ":username/reel/:postId",
        ),
        tester=lambda pattern: (
            ("postId" in pattern and len(pattern["postId"]) <= 48)
            or ("shareId" in pattern and len(pattern["shareId"]) <= 16)
            or (
                "username" in pattern
                and len(pattern["username"]) <= 30
                and len(pattern.get("storyId", "")) <= 24
                and "storyId" in pattern
            )
        ),
    ),
    "twitch": ServiceConfig(
        patterns=_patterns(":channel/clip/:clip"),
        tester=lambda pattern: (
            "channel" in pattern and 0 < len(pattern.get("clip", "")) <= 100
        ),
        tld="tv",
        subdomains=frozenset({"clips", "m"}),
    ),
    "reddit": ServiceConfig(
        patterns=_patterns(
            "comments/:id",
            "r/:sub/comments/:id",
            "r/:sub/comments/:id/:title",
            "r/:sub/comments/:id/comment/:commentId",
            "user/:user/comments/:id",
            "user/:user/comments/:id/:title",
            "user/:user/comments/:id/comment/:commentId",
            "r/u_:user/comments/:id",
            "r/u_:user/comments/:id/:title",
            "r/u_:user/comments/:id/comment/:commentId",
            "r/:sub/s/:shareId",
            "video/:shortId",
        ),
        tester=_reddit_tester,
        subdomains="*",
    ),
    "ok": ServiceConfig(
        patterns=_patterns("video/:id", "videoembed/:id"),
        tester=lambda pattern: "id" in pattern and len(pattern["id"]) <= 16,
        tld="ru",
    ),
    "pinterest": ServiceConfig(
        patterns=_patterns("pin/:id", "pin/:id/:garbage", "url_shortener/:shortLink"),
        tester=lambda pattern: (
            ("id" in pattern and len(pattern["id"]) <= 128)
            or ("shortLink" in pattern and len(pattern["shortLink"]) <= 32)
        ),
        # Any subdomain and any pinterest.<tld>: clean_url rewrites the host.
        subdomains="*",
    ),
    "tumblr": ServiceConfig(
        patterns=_patterns(
            "post/:id", "blog/view/:user/:id", ":user/:id", ":user/:id/:trackingId"
        ),
        tester=lambda pattern: (
            "id" in pattern
            and len(pattern["id"]) < 21
            and len(pattern.get("user", "")) <= 32
        ),
        subdomains="*",
        pass_subdomain=True,
    ),
    "newgrounds": ServiceConfig(
        patterns=_patterns("portal/view/:id", "audio/listen/:audioId"),
        tester=lambda pattern: (
            ("id" in pattern and len(pattern["id"]) <= 12)
            or ("audioId" in pattern and len(pattern["audioId"]) <= 12)
        ),
    ),
}


@dataclass(frozen=True)
class Extracted:
    service: str
    params: dict[str, str]


def percent_encode_path(url: str) -> str:
    parts = urlsplit(url)
    path = quote(parts.path, safe=_PATH_SAFE)
    return urlunsplit(parts._replace(path=path))


def _youtube_watch_url(video_id: str) -> str:
    return f"https://youtube.com/watch?v={quote(video_id, safe='')}"


def _facebook_video_url(video_id: str) -> str:
    return percent_encode_path(f"https://web.facebook.com/user/videos/{video_id}")


def _vk_z_link(query: str) -> str | None:
    """The real link a VK page keeps in `?z=video-1_2/pl_...` (the playlist is cut)."""
    values = [value for key, value in parse_qsl(query) if key == "z"]
    if not values or not values[0]:
        return None
    target = values[0].split("/")[0]
    return f"https://vk.com/{target}" if target else None


def _service_key(hostname: str | None) -> str:
    if not hostname:
        return ""
    return _EXTRACTOR(hostname).domain


def alias_url(url: str) -> str:
    """Rewrite alternate or short URLs into one canonical form.

    Pure and total: unknown or malformed input is returned unchanged.
    Validation (``link.invalid``) is a later step.
    """
    parts = urlsplit(url)
    host = parts.hostname
    # "/a/b" -> ["", "a", "b"]
    segments = parts.path.split("/")

    if not host:
        return url
    extracted_url = _EXTRACTOR(host)
    subdomain = extracted_url.subdomain
    base_domain = extracted_url.top_domain_under_public_suffix

    # Deviation from cobalt (ADR 0003): cobalt aliases exact hosts only, so
    # www.x.com fails. We also accept www./mobile.; any other subdomain is left
    # alone, otherwise api.x.com would skip the subdomain check in extract.
    if subdomain in TWITTER_ALLOWED_SUBDOMAINS and base_domain in TWITTER_ALT_HOSTS:
        return urlunsplit(parts._replace(netloc="twitter.com"))

    if host == "youtu.be" and len(segments) >= 2 and segments[1]:
        return _youtube_watch_url(segments[1])

    if host == "b23.tv" and len(segments) == 2 and segments[1]:
        return f"https://bilibili.com/_shortLink/{segments[1]}"

    if host == "clips.twitch.tv" and len(segments) >= 2 and segments[1]:
        return f"https://twitch.tv/_/clip/{segments[1]}"

    if extracted_url.domain == "bilibili" and extracted_url.suffix == "tv":
        return f"https://bilibili.com/_tv{parts.path}"

    if extracted_url.domain == "loom" and len(segments[-1]) > 32:
        return urlunsplit(parts._replace(path=f"/share/{segments[-1][-32:]}"))

    if extracted_url.domain in VK_ALT_DOMAINS and (
        host in VK_ALT_HOSTS
        or (subdomain in {"www", "m"} and base_domain in VK_ALT_HOSTS)
    ):
        z_link = _vk_z_link(parts.query)
        if z_link:
            return z_link
        return urlunsplit(parts._replace(netloc="vk.com"))

    if extracted_url.domain == "vk" and extracted_url.suffix == "com":
        z_link = _vk_z_link(parts.query)
        if z_link:
            return z_link

    if (
        extracted_url.domain == "ddinstagram"
        and extracted_url.suffix == "com"
        and subdomain in {"", "d", "g"}
    ):
        return urlunsplit(parts._replace(netloc="instagram.com"))

    if host == "dai.ly" and len(segments) == 2 and segments[1]:
        return f"https://dailymotion.com/video/{segments[1]}"

    if host == "v.redd.it" and len(segments) == 2 and segments[1]:
        return f"https://www.reddit.com/video/{segments[1]}"

    if host == "pin.it" and len(segments) == 2 and segments[1]:
        return f"https://pinterest.com/url_shortener/{quote(segments[1], safe='')}"

    service_key = _service_key(host)

    if (
        service_key == "youtube"
        and len(segments) >= 3
        and segments[1] in YOUTUBE_WATCH_PREFIXES
        and segments[2]
    ):
        return _youtube_watch_url(segments[2])

    if service_key in FACEBOOK_ALIAS_KEYS:
        values = [
            value
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if key == "v"
        ]
        if values and values[0]:
            return _facebook_video_url(values[0])
        if host == FACEBOOK_SHORT_HOST:
            short_link = segments[1] if len(segments) >= 2 else ""
            return f"https://web.facebook.com/_shortLink/{short_link}"

    return url


def clean_url(url: str) -> str:
    parts = urlsplit(url)
    service_key = _service_key(parts.hostname)

    clean_netloc = parts.hostname or ""
    if service_key == "pinterest":
        clean_netloc = "pinterest.com"

    query: str = ""
    path = parts.path.removesuffix("/")

    if service_key in QUERY_WHITELIST:
        param = QUERY_WHITELIST[service_key]
        matching = [(k, v) for k, v in parse_qsl(parts.query) if k == param]
        # Several matches (?v=a&v=b): keep only the first, like cobalt.
        query = urlencode(matching[:1])

    return urlunsplit(
        parts._replace(netloc=clean_netloc, path=path, query=query, fragment="")
    )


def get_host_if_valid(url: str) -> str | None:
    """Return the service key of a URL if it is a known service and valid, else None."""

    hostname = urlsplit(url).hostname
    if not hostname:
        return None

    extracted_url = _EXTRACTOR(hostname)
    domain = extracted_url.domain

    if not domain:
        return None

    service = SERVICES.get(domain)

    if service is None:
        return None

    if service.tld != extracted_url.suffix:
        return None

    if extracted_url.subdomain in _ALWAYS_ALLOWED_SUBDOMAINS:
        return extracted_url.domain

    if service.subdomains != "*" and extracted_url.subdomain not in service.subdomains:
        return None

    return extracted_url.domain


def extract(
    url: str, enabled_services: frozenset[str] = frozenset(SERVICES)
) -> Extracted | ExtractError:
    """Match a normalized URL to a service and its pattern params.

    Returns ExtractError with LINK_INVALID, SERVICE_DISABLED or LINK_UNSUPPORTED.
    """

    service_key = get_host_if_valid(url)
    if service_key is None:
        return ExtractError(ErrorCode.LINK_INVALID)

    if service_key not in enabled_services:
        return ExtractError(ErrorCode.SERVICE_DISABLED)

    parts = urlsplit(url)
    service = SERVICES[service_key]
    query = parts.query
    path = parts.path[1:]  # Remove leading slash

    target = path
    if query:
        target += "?" + query

    for pattern in service.patterns:
        match = pattern.fullmatch(target)
        if match is not None:
            params = match.groupdict()
            if not service.tester(params):
                return ExtractError(
                    ErrorCode.LINK_UNSUPPORTED, {"service": service_key}
                )
            if service.pass_subdomain:
                params["subdomain"] = _EXTRACTOR(parts.hostname or "").subdomain
            return Extracted(service_key, params)

    return ExtractError(ErrorCode.LINK_UNSUPPORTED, {"service": service_key})


def normalize_url(url: str) -> str:
    normalized = url.strip()
    if normalized.startswith("https//"):
        normalized = "https://" + normalized.removeprefix("https//")

    normalized = percent_encode_path(normalized)
    return clean_url(alias_url(normalized))
