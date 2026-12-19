import json
from typing import Final

import httpx
from pydantic import BaseModel, ValidationError

from social_downloader.domain.duration import is_too_long
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractOptions, ExtractResult
from social_downloader.extractors.redirect import resolve_redirecting_url

VIDEO_URL = "https://bilibili.com/video/{id}"
SHORT_URL = "https://b23.tv/{short_link}"
TV_URL: Final = (
    "https://api.bilibili.tv/intl/gateway/web/playurl"
    "?s_locale=en_US&platform=web&qn=64&type=0&device=wap"
    "&tf=0&spm_id=bstar-web.ugc-video-detail.0.0&from_spm_id=&aid={id}"
)

_MAX_REDIRECTS: Final = 5
_PLAYINFO_START: Final = "<script>window.__playinfo__="
_PLAYINFO_END: Final = "</script>"
# Bilibili serves the page with its metadata only to link-preview bots.
_USER_AGENT: Final = (
    "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)"
)


class _Track(BaseModel):
    baseUrl: str | None = None  # noqa: N815
    base_url: str | None = None
    url: str | None = None
    bandwidth: int = 0
    width: int = 0
    height: int = 0
    codecs: str = ""
    duration: float = 0

    @property
    def link(self) -> str | None:
        return self.baseUrl or self.base_url or self.url


class _Dash(BaseModel):
    video: list[_Track] = []
    audio: list[_Track] = []


class _PlayInfo(BaseModel):
    class _Data(BaseModel):
        timelength: float = 0
        dash: _Dash

    data: _Data


def _best(tracks: list[_Track]) -> _Track | None:
    """The highest bandwidth wins; on a tie the later track does, like cobalt."""
    best: _Track | None = None
    for track in tracks:
        if track.link and (best is None or not best.bandwidth > track.bandwidth):
            best = track
    return best


class BilibiliExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        com_id = params.get("comId")
        if "comShortLink" in params:
            resolved = await resolve_redirecting_url(
                self.client, SHORT_URL.format(short_link=params["comShortLink"])
            )
            com_id = resolved.get("comId") if resolved else None
            part_id = resolved.get("partId") if resolved else None
        else:
            part_id = params.get("partId")

        if com_id:
            return await self._com(com_id, part_id, options)
        if "tvId" in params:
            return await self._tv(params["tvId"], options)
        return ExtractError(ErrorCode.FETCH_FAIL)

    async def _com(
        self, video_id: str, part_id: str | None, options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        url = VIDEO_URL.format(id=video_id)
        try:
            response = await self._get_with_redirect_cookies(
                url, {"p": part_id} if part_id else None
            )
        except httpx.HTTPError:
            return ExtractError(ErrorCode.FETCH_FAIL)
        html = response.text
        if not html:
            return ExtractError(ErrorCode.FETCH_FAIL)
        if _PLAYINFO_START not in html or '"video_codecid"' not in html:
            return ExtractError(ErrorCode.FETCH_EMPTY)

        raw = html.split(_PLAYINFO_START)[1].split(_PLAYINFO_END)[0]
        try:
            info = _PlayInfo.model_validate(json.loads(raw))
        except (ValueError, ValidationError):
            return ExtractError(ErrorCode.FETCH_EMPTY)

        # Bilibili reports milliseconds, the limit is in seconds.
        if is_too_long(
            info.data.timelength, options.duration_limit, unit="milliseconds"
        ):
            return ExtractError(ErrorCode.CONTENT_TOO_LONG)

        video, audio = _best(info.data.dash.video), _best(info.data.dash.audio)
        if video is None or audio is None or not video.link or not audio.link:
            return ExtractError(ErrorCode.FETCH_EMPTY)

        base = f"bilibili_{video_id}" + (f"_{part_id}" if part_id else "")
        return ExtractResult(
            url=video.link,
            audio_url=audio.link,
            filename=f"{base}_{video.width}x{video.height}.mp4",
            audio_filename=f"{base}_audio",
        )

    async def _get_with_redirect_cookies(
        self, url: str, params: dict[str, str] | None
    ) -> httpx.Response:
        """GET that follows redirects and sends the cookies they set to the next hop.

        bilibili.com redirects to www.bilibili.com and sets a cookie on the way; without
        it the page has no play info. Our client never stores cookies (ADR 0007), so the
        cookies live only inside this one request.
        """
        cookies: dict[str, str] = {}
        response = await self.client.get(
            url, params=params, headers={"user-agent": _USER_AGENT}
        )
        for _ in range(_MAX_REDIRECTS):
            if not response.is_redirect or response.next_request is None:
                break
            for header in response.headers.get_list("set-cookie"):
                name, _, rest = header.partition("=")
                cookies[name.strip()] = rest.partition(";")[0]
            headers = {"user-agent": _USER_AGENT}
            if cookies:
                headers["cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
            response = await self.client.get(response.next_request.url, headers=headers)
        return response

    async def _tv(
        self, video_id: str, options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        try:
            response = await self.client.get(TV_URL.format(id=video_id))
            data = response.json()["data"]
            playurl = data["playurl"]
            videos = [
                _Track.model_validate(item["video_resource"])
                for item in playurl["video"]
            ]
            audios = [_Track.model_validate(a) for a in playurl["audio_resource"]]
        except (httpx.HTTPError, ValueError, KeyError, TypeError, ValidationError):
            return ExtractError(ErrorCode.FETCH_EMPTY)

        video = _best([v for v in videos if "avc1" in v.codecs])
        audio = _best(audios)
        if video is None or audio is None or not video.link or not audio.link:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        if is_too_long(video.duration, options.duration_limit, unit="milliseconds"):
            return ExtractError(ErrorCode.CONTENT_TOO_LONG)
        return ExtractResult(
            url=video.link,
            audio_url=audio.link,
            filename=f"bilibili_tv_{video_id}.mp4",
            audio_filename=f"bilibili_tv_{video_id}_audio",
        )
