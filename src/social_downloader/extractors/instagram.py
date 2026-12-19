"""Instagram: several ways to read a post, tried in order until one gives data.

cobalt `processing/services/instagram.js`. A post is read with (1) the mobile API
(needs the media id from the oembed endpoint; with the bearer token, with no cookie,
then with the cookie), (2) the embed page, (3) the web app's GraphQL endpoint (each of
the last two without a cookie, then with it). A method that finds nothing returns
None and the next one runs. When all fail, `_error_context` asks Instagram why.
"""

import base64
import json
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from typing import Any, Final

import httpx

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import (
    ExtractOptions,
    ExtractResult,
    MediaItem,
)
from social_downloader.extractors.redirect import resolve_redirecting_url
from social_downloader.infra.cookies import CookieHandle, CookieStore
from social_downloader.infra.http import GENERIC_USER_AGENT

OEMBED_URL: Final = "https://i.instagram.com/api/v1/oembed/"
MEDIA_INFO_URL: Final = "https://i.instagram.com/api/v1/media/{id}/info/"
EMBED_URL: Final = "https://www.instagram.com/p/{id}/embed/captioned/"
POST_URL: Final = "https://www.instagram.com/p/{id}/"
GQL_URL: Final = "https://www.instagram.com/graphql/query"
HOME_URL: Final = "https://www.instagram.com/"
ROUTES_URL: Final = "https://www.instagram.com/ajax/bulk-route-definitions/"
RULING_URL: Final = (
    "https://www.instagram.com/api/v1/web/get_ruling_for_media_content_logged_out"
)
PROFILE_URL: Final = "https://www.instagram.com/api/v1/users/web_profile_info/"
STORY_URL: Final = "https://www.instagram.com/api/graphql/"
SHARE_URL: Final = "https://www.instagram.com/share/{id}/"
APP_ID: Final = "936619743392459"
DTSG_TTL_SECONDS: Final = 86390

_COMMON: Final = {
    "user-agent": GENERIC_USER_AGENT,
    "sec-gpc": "1",
    "sec-fetch-site": "same-origin",
    "x-ig-app-id": APP_ID,
}
_MOBILE: Final = {
    "x-ig-app-locale": "en_US",
    "x-ig-device-locale": "en_US",
    "x-ig-mapped-locale": "en_US",
    "user-agent": (
        "Instagram 275.0.0.27.98 Android (33/13; 280dpi; 720x1423; Xiaomi; Redmi 7; "
        "onclite; qcom; en_US; 458229237)"
    ),
    "accept-language": "en-US",
    "x-fb-http-engine": "Liger",
    "x-fb-client-ip": "True",
    "x-fb-server-cluster": "True",
}
_EMBED: Final = {
    "accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,"
        "image/webp,image/apng,*/*;q=0.8"
    ),
    "accept-language": "en-GB,en;q=0.9",
    "cache-control": "max-age=0",
    "dnt": "1",
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "none",
    "sec-fetch-user": "?1",
    "upgrade-insecure-requests": "1",
    "user-agent": GENERIC_USER_AGENT,
}

type Attempt = Callable[[], Awaitable[dict[str, Any] | None]]


def has_data(data: dict[str, Any] | None) -> bool:
    """cobalt `hasData`: a mobile item, or an embed/GraphQL answer with a media."""
    if not data:
        return False
    if "gql_data" not in data:
        return True
    gql = data["gql_data"]
    return gql is not None and gql.get("xdt_shortcode_media", True) is not None


def _dig(data: object, *path: str) -> Any:
    """`data[a][b]...`, or None when a step is missing or not an object (JS `?.`)."""
    for key in path:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def _biggest(versions: list[dict[str, Any]]) -> dict[str, Any]:
    best = versions[0]
    for version in versions[1:]:
        # cobalt: `a.width * a.height < b.width * b.height ? b : a`
        if best.get("width", 0) * best.get("height", 0) < version.get(
            "width", 0
        ) * version.get("height", 0):
            best = version
    return best


def _entries(html: str, name: str) -> dict[str, Any] | None:
    """cobalt `getObjectFromEntries`: `["Name",[],{...},123]` blobs in a page."""
    found = re.search(r'\["' + re.escape(name) + r'",.*?,(\{.*?\}),\d+\]', html)
    if not found:
        return None
    try:
        parsed = json.loads(found.group(1))
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _number(name: str, html: str) -> int | None:
    found = re.search(name + r"=(\d+)", html)
    return int(found.group(1)) if found and int(found.group(1)) else None


def _token(nbytes: int) -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(nbytes)).decode().rstrip("=")


def _picker_item(
    kind: str, url: str, thumb: str | None
) -> MediaItem:  # kind is "video" or "photo"
    return MediaItem(type="video" if kind == "video" else "photo", url=url, thumb=thumb)


def extract_old_post(data: dict[str, Any], post_id: str) -> ExtractResult | None:
    """The web/embed shape: `gql_data.shortcode_media` (or `xdt_shortcode_media`)."""
    gql = data.get("gql_data") or {}
    media = gql.get("shortcode_media") or gql.get("xdt_shortcode_media") or {}

    sidecar = media.get("edge_sidecar_to_children")
    if sidecar:
        items: list[MediaItem] = []
        for edge in sidecar.get("edges", []):
            node = edge.get("node") or {}
            if not node.get("display_url"):
                continue
            is_video = bool(node.get("is_video") and node.get("video_url"))
            items.append(
                _picker_item(
                    "video" if is_video else "photo",
                    node["video_url"] if is_video else node["display_url"],
                    node["display_url"],
                )
            )
        if items:
            return ExtractResult(
                url="",
                filename=f"instagram_{post_id}",
                audio_filename=f"instagram_{post_id}_audio",
                items=tuple(items),
            )
    if media.get("video_url"):
        return ExtractResult(
            url=media["video_url"],
            filename=f"instagram_{post_id}.mp4",
            audio_filename=f"instagram_{post_id}_audio",
        )
    if media.get("display_url"):
        return ExtractResult(
            url=media["display_url"],
            is_photo=True,
            filename=f"instagram_{post_id}.jpg",
            audio_filename=f"instagram_{post_id}_audio",
        )
    return None


def extract_new_post(data: dict[str, Any], post_id: str) -> ExtractResult | None:
    """The mobile API shape: `carousel_media`, `video_versions`, `image_versions2`."""
    carousel = data.get("carousel_media")
    if carousel:
        items: list[MediaItem] = []
        for entry in carousel:
            if not entry or not entry.get("image_versions2"):
                continue
            candidates = entry["image_versions2"].get("candidates") or []
            if not candidates:
                continue
            image = candidates[0]["url"]
            if entry.get("video_versions"):
                items.append(
                    _picker_item(
                        "video", _biggest(entry["video_versions"])["url"], image
                    )
                )
            else:
                items.append(_picker_item("photo", image, image))
        if items:
            return ExtractResult(
                url="",
                filename=f"instagram_{post_id}",
                audio_filename=f"instagram_{post_id}_audio",
                items=tuple(items),
            )
        return None
    if data.get("video_versions"):
        return ExtractResult(
            url=_biggest(data["video_versions"])["url"],
            filename=f"instagram_{post_id}.mp4",
            audio_filename=f"instagram_{post_id}_audio",
        )
    candidates = (data.get("image_versions2") or {}).get("candidates")
    if candidates:
        return ExtractResult(
            url=candidates[0]["url"],
            is_photo=True,
            filename=f"instagram_{post_id}.jpg",
            audio_filename=f"instagram_{post_id}_audio",
        )
    return None


class InstagramExtractor:
    def __init__(self, client: httpx.AsyncClient, cookies: CookieStore) -> None:
        self.client = client
        self.cookies = cookies
        self._dtsg = ""
        self._dtsg_expiry = 0.0
        self._claims: dict[int, str] = {}

    # --- requests ----------------------------------------------------------------

    async def _send(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        data: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
    ) -> httpx.Response | None:
        try:
            return await self.client.request(
                method, url, headers=headers, data=data, params=params
            )
        except httpx.HTTPError:
            return None

    @staticmethod
    def _json(response: httpx.Response | None) -> Any:
        if response is None:
            return None
        try:
            return response.json()
        except ValueError:
            return None

    @staticmethod
    def _cookie_header(handle: CookieHandle | None) -> dict[str, str]:
        return {"cookie": str(handle.cookie)} if handle is not None else {}

    # --- the methods -------------------------------------------------------------

    async def _media_id(
        self, post_id: str, *, cookie: CookieHandle | None, token: str | None
    ) -> str | None:
        headers = dict(_MOBILE)
        if token:
            headers["authorization"] = f"Bearer {token}"
        headers.update(self._cookie_header(cookie))
        answer = self._json(
            await self._send(
                "GET",
                OEMBED_URL,
                headers=headers,
                params={"url": f"https://www.instagram.com/p/{post_id}/"},
            )
        )
        media_id = answer.get("media_id") if isinstance(answer, dict) else None
        return str(media_id) if media_id else None

    async def _mobile(
        self, media_id: str, *, cookie: CookieHandle | None, token: str | None
    ) -> dict[str, Any] | None:
        headers = dict(_MOBILE)
        if token:
            headers["authorization"] = f"Bearer {token}"
        headers.update(self._cookie_header(cookie))
        answer = self._json(
            await self._send("GET", MEDIA_INFO_URL.format(id=media_id), headers=headers)
        )
        items = answer.get("items") if isinstance(answer, dict) else None
        return items[0] if isinstance(items, list) and items else None

    async def _embed(
        self, post_id: str, cookie: CookieHandle | None
    ) -> dict[str, Any] | None:
        response = await self._send(
            "GET",
            EMBED_URL.format(id=post_id),
            headers={**_EMBED, **self._cookie_header(cookie)},
        )
        found = re.search(
            r'"init",\[\],\[(.*?)\]\],', response.text if response else ""
        )
        if not found:
            return None
        try:
            context = json.loads(json.loads(found.group(1))["contextJSON"])
        except (ValueError, KeyError, TypeError):
            return None
        return context if isinstance(context, dict) else None

    async def _gql_params(
        self, post_id: str, cookie: CookieHandle | None
    ) -> tuple[dict[str, str], dict[str, str]]:
        response = await self._send(
            "GET",
            POST_URL.format(id=post_id),
            headers={**_EMBED, **self._cookie_header(cookie)},
        )
        html = response.text if response else ""
        site = _entries(html, "SiteData") or {}
        polaris = _entries(html, "PolarisSiteData") or {}
        web_config = _entries(html, "DGWWebConfig") or {}
        push = _entries(html, "InstagramWebPushInfo") or {}
        lsd = (_entries(html, "LSD") or {}).get("token") or _token(8)
        csrf = (_entries(html, "InstagramSecurityConfig") or {}).get("csrf_token")
        anon_cookie = "; ".join(
            part
            for part in (
                csrf and f"csrftoken={csrf}",
                polaris.get("device_id") and f"ig_did={polaris['device_id']}",
                "wd=1280x720",
                "dpr=2",
                polaris.get("machine_id") and f"mid={polaris['machine_id']}",
                "ig_nrcb=1",
            )
            if part
        )
        headers = {
            "x-ig-app-id": str(web_config.get("appId") or APP_ID),
            "x-fb-lsd": str(lsd),
            "x-csrftoken": str(csrf or ""),
            "x-bloks-version-id": str(
                (_entries(html, "WebBloksVersioningID") or {}).get("versioningID") or ""
            ),
            "x-asbd-id": "129477",
            "cookie": anon_cookie,
        }
        body = {
            "__d": "www",
            "__a": "1",
            "__s": "::" + _token(4).lower().replace("_", "")[:6],
            "__hs": str(
                site.get("haste_session") or "20126.HYP:instagram_web_pkg.2.1...0"
            ),
            "__req": "b",
            "__ccg": "EXCELLENT",
            "__rev": str(push.get("rollout_hash") or "1019933358"),
            "__hsi": str(site.get("hsi") or "7436540909012459023"),
            "__dyn": _token(154),
            "__csr": _token(154),
            "__user": "0",
            "__comet_req": str(_number("__comet_req", html) or 7),
            "av": "0",
            "dpr": "2",
            "lsd": str(lsd),
            "jazoest": str(_number("jazoest", html) or secrets.randbelow(10000)),
            "__spin_r": str(site.get("__spin_r") or "1019933358"),
            "__spin_b": str(site.get("__spin_b") or "trunk"),
            "__spin_t": str(site.get("__spin_t") or 0),
        }
        return headers, body

    async def _gql(
        self, post_id: str, cookie: CookieHandle | None
    ) -> dict[str, Any] | None:
        headers, body = await self._gql_params(post_id, cookie)
        response = await self._send(
            "POST",
            GQL_URL,
            headers={
                **_EMBED,
                **headers,
                **({"cookie": str(cookie.cookie)} if cookie is not None else {}),
                "content-type": "application/x-www-form-urlencoded",
                "x-fb-friendly-name": "PolarisPostActionLoadPostQueryQuery",
            },
            data={
                **body,
                "fb_api_caller_class": "RelayModern",
                "fb_api_req_friendly_name": "PolarisPostActionLoadPostQueryQuery",
                "variables": json.dumps(
                    {
                        "shortcode": post_id,
                        "fetch_tagged_user_count": None,
                        "hoisted_comment_id": None,
                        "hoisted_reply_id": None,
                    }
                ),
                "server_timestamps": "true",
                "doc_id": "8845758582119845",
            },
        )
        answer = self._json(response)
        data = answer.get("data") if isinstance(answer, dict) else None
        return {"gql_data": data}

    async def _error_context(self, post_id: str) -> ExtractError:
        """Ask Instagram why a post is not readable (cobalt `getErrorContext`)."""
        headers, body = await self._gql_params(post_id, None)
        response = await self._send(
            "POST",
            ROUTES_URL,
            headers={
                **_EMBED,
                **headers,
                "content-type": "application/x-www-form-urlencoded",
                "x-ig-d": "www",
            },
            data={
                "route_urls[0]": f"/p/{post_id}/",
                "routing_namespace": "igx_www",
                **body,
            },
        )
        if response is None:
            return ExtractError(ErrorCode.FETCH_FAIL)
        text = response.text
        if '"tracePolicy":"polaris.privatePostPage"' in text:
            return ExtractError(ErrorCode.CONTENT_POST_PRIVATE)
        ids = re.search(r'"media_id":\s*?"(\d+)","media_owner_id":\s*?"(\d+)"', text)
        if ids:
            ruling = self._json(
                await self._send(
                    "GET",
                    RULING_URL,
                    headers={**headers, **_COMMON},
                    params={"media_id": ids.group(1), "owner_id": ids.group(2)},
                )
            )
            title = ruling.get("title") if isinstance(ruling, dict) else None
            if isinstance(title, str) and "Restricted" in title:
                return ExtractError(ErrorCode.CONTENT_POST_AGE)
        return ExtractError(ErrorCode.FETCH_EMPTY)

    # --- the chain ---------------------------------------------------------------

    @staticmethod
    def _result(data: dict[str, Any], post_id: str) -> ExtractResult | None:
        """The media of one payload, or None when it holds none (or is malformed)."""
        try:
            if "gql_data" in data:
                return extract_old_post(data, post_id)
            return extract_new_post(data, post_id)
        except (KeyError, IndexError, TypeError, AttributeError):
            return None

    async def _get_post(self, post_id: str) -> ExtractResult | ExtractError:
        cookie = self.cookies.get("instagram")
        bearer = self.cookies.get("instagram_bearer")
        token = bearer.cookie.values().get("token") if bearer is not None else None

        media_id = await self._media_id(post_id, cookie=None, token=None)
        if not media_id and token:
            media_id = await self._media_id(post_id, cookie=None, token=token)
        if not media_id and cookie:
            media_id = await self._media_id(post_id, cookie=cookie, token=None)

        attempts: list[Attempt] = []
        if media_id:
            mid = media_id
            if token:
                attempts.append(lambda: self._mobile(mid, cookie=None, token=token))
            attempts.append(lambda: self._mobile(mid, cookie=None, token=None))
            if cookie:
                attempts.append(lambda: self._mobile(mid, cookie=cookie, token=None))
        attempts.append(lambda: self._embed(post_id, None))
        if cookie:
            attempts.append(lambda: self._embed(post_id, cookie))
        attempts.append(lambda: self._gql(post_id, None))
        if cookie:
            attempts.append(lambda: self._gql(post_id, cookie))

        # A payload counts only when it holds media; otherwise the next method runs.
        saw_data = False
        for attempt in attempts:
            data = await attempt()
            if not has_data(data) or data is None:
                continue
            saw_data = True
            result = self._result(data, post_id)
            if result is not None:
                return result
        if saw_data:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        return await self._error_context(post_id)

    # --- stories (need a cookie) -------------------------------------------------

    async def _find_dtsg(self, cookie: CookieHandle) -> str | None:
        if self._dtsg and self._dtsg_expiry > time.time():
            return self._dtsg
        response = await self._send(
            "GET", HOME_URL, headers={**_COMMON, **self._cookie_header(cookie)}
        )
        found = re.search(
            r'"dtsg":\{"token":"(.*?)"', response.text if response else ""
        )
        if not found:
            return None
        self._dtsg = found.group(1)
        self._dtsg_expiry = time.time() + DTSG_TTL_SECONDS
        return self._dtsg

    async def _story_request(
        self,
        method: str,
        url: str,
        cookie: CookieHandle,
        data: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
    ) -> Any:
        headers = {
            **_COMMON,
            "x-ig-www-claim": self._claims.get(cookie.index, "0"),
            "x-csrftoken": cookie.cookie.values().get("csrftoken", ""),
            **self._cookie_header(cookie),
        }
        if method == "POST":
            headers["content-type"] = "application/x-www-form-urlencoded"
        response = await self._send(
            method, url, headers=headers, data=data, params=params
        )
        if response is None:
            return None
        claim = response.headers.get("x-ig-set-www-claim")
        if claim:
            self._claims[cookie.index] = claim
        self.cookies.update_from_headers(
            cookie, response.headers.get_list("set-cookie")
        )
        return self._json(response)

    async def _get_story(
        self, username: str, story_id: str
    ) -> ExtractResult | ExtractError:
        cookie = self.cookies.get("instagram")
        if cookie is None:
            return ExtractError(ErrorCode.LINK_UNSUPPORTED)

        profile = await self._story_request(
            "GET", PROFILE_URL, cookie, params={"username": username}
        )
        user_id = _dig(profile, "data", "user", "id")
        if not user_id:
            return ExtractError(ErrorCode.FETCH_EMPTY)

        dtsg = await self._find_dtsg(cookie)
        answer = await self._story_request(
            "POST",
            STORY_URL,
            cookie,
            data={
                "fb_dtsg": dtsg or "",
                "jazoest": "26438",
                "variables": json.dumps({"reel_ids_arr": [user_id]}),
                "server_timestamps": "true",
                "doc_id": "25317500907894419",
            },
        )
        reels = _dig(answer, "data", "xdt_api__v1__feed__reels_media", "reels_media")
        reel = next(
            (m for m in reels or [] if isinstance(m, dict) and m.get("id") == user_id),
            None,
        )
        item = next(
            (
                m
                for m in _dig(reel, "items") or []
                if isinstance(m, dict) and m.get("pk") == story_id
            ),
            None,
        )
        if item is None:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        result = extract_new_post(item, story_id)
        return (
            result if result is not None else ExtractError(ErrorCode.LINK_UNSUPPORTED)
        )

    # --- entry point -------------------------------------------------------------

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        if params.get("shareId"):
            # Instagram answers a browser user agent with HTML instead of a redirect.
            resolved = await resolve_redirecting_url(
                self.client,
                SHARE_URL.format(id=params["shareId"]),
                headers={"user-agent": "curl/7.88.1"},
            )
            if not resolved:
                return ExtractError(ErrorCode.FETCH_EMPTY)
            params = {k: v for k, v in resolved.items() if k != "shareId"}

        if params.get("postId"):
            return await self._get_post(params["postId"])
        if params.get("username") and params.get("storyId"):
            return await self._get_story(params["username"], params["storyId"])
        return ExtractError(ErrorCode.FETCH_EMPTY)
