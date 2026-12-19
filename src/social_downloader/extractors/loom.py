import json
import uuid
from typing import Any, Final

import httpx

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractOptions, ExtractResult
from social_downloader.infra.http import GENERIC_USER_AGENT

API: Final = "https://www.loom.com/api/campaigns/sessions/{id}"
TRANSCODED_URL: Final = API + "/transcoded-url"
RAW_URL: Final = API + "/raw-url"
GRAPHQL_URL: Final = "https://www.loom.com/graphql"

_TRANSCRIPT_QUERY: Final = """
query FetchVideoTranscriptForFetchTranscript($videoId: ID!, $password: String) {
    fetchVideoTranscript(videoId: $videoId, password: $password) {
        ... on VideoTranscriptDetails {
        captions_source_url
        language
        __typename
        }
        ... on GenericError {
        message
        __typename
        }
        __typename
    }
}"""


def _headers(video_id: str) -> dict[str, str]:
    return {
        "user-agent": GENERIC_USER_AGENT,
        "content-type": "application/json",
        "origin": "https://www.loom.com",
        "referer": f"https://www.loom.com/share/{video_id}",
        "cookie": f"loom_referral_video={video_id};",
        "x-loom-request-source": "loom_web_be851af",
    }


def _field(data: object, *path: str) -> object | None:
    for key in path:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


class LoomExtractor:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def _post(self, url: str, video_id: str, body: Any) -> object | None:
        try:
            response = await self.client.post(
                url, headers=_headers(video_id), content=json.dumps(body)
            )
            if response.status_code != 200:
                return None
            answer: object = response.json()
            return answer
        except (httpx.HTTPError, ValueError):
            return None

    async def _video_url(self, video_id: str) -> str | None:
        transcoded = await self._post(
            TRANSCODED_URL.format(id=video_id),
            video_id,
            {
                "force_original": False,
                "password": None,
                "anonID": None,
                "deviceID": None,
            },
        )
        url = _field(transcoded, "url")
        if isinstance(url, str) and ".mp4?" in url:
            return url
        raw = await self._post(
            RAW_URL.format(id=video_id),
            video_id,
            {
                "anonID": str(uuid.uuid4()),
                "client_name": "web",
                "client_version": "be851af",
                "deviceID": None,
                "force_original": False,
                "password": None,
                "supported_mime_types": ["video/mp4"],
            },
        )
        url = _field(raw, "url")
        if isinstance(url, str) and ".mp4?" in url:
            return url
        return None

    async def _transcript(self, video_id: str) -> str | None:
        answer = await self._post(
            GRAPHQL_URL,
            video_id,
            {
                "operationName": "FetchVideoTranscriptForFetchTranscript",
                "variables": {"videoId": video_id, "password": None},
                "query": _TRANSCRIPT_QUERY,
            },
        )
        url = _field(answer, "data", "fetchVideoTranscript", "captions_source_url")
        if isinstance(url, str) and ".vtt?" in url:
            return url
        return None

    async def extract(
        self, params: dict[str, str], options: ExtractOptions
    ) -> ExtractResult | ExtractError:
        video_id = params["id"]
        url = await self._video_url(video_id)
        if url is None:
            return ExtractError(ErrorCode.FETCH_EMPTY)
        if options.is_audio_only:
            return ExtractError(ErrorCode.AUDIO_NOT_SUPPORTED)
        subtitles = await self._transcript(video_id) if options.subtitle_lang else None
        return ExtractResult(
            url=url,
            subtitles_url=subtitles,
            filename=f"loom_{video_id}.mp4",
            audio_filename=f"loom_{video_id}_audio",
        )
