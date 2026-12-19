import httpx

from social_downloader.domain.errors import ExtractError
from social_downloader.domain.url import extract, get_host_if_valid, normalize_url


async def resolve_redirecting_url(
    client: httpx.AsyncClient, url: str, *, headers: dict[str, str] | None = None
) -> dict[str, str] | None:
    """Follow one redirect of a short link and return the pattern params of its target.

    cobalt's `resolveRedirectingURL`: the target must belong to the same service
    as the short link, otherwise nothing is returned.
    """
    original_service = get_host_if_valid(normalize_url(url))
    if original_service is None:
        return None
    try:
        response = await client.get(url, headers=headers, follow_redirects=False)
    except httpx.HTTPError:
        return None
    location = response.headers.get("location")
    if not location:
        return None
    found = extract(normalize_url(location))
    if isinstance(found, ExtractError) or found.service != original_service:
        return None
    return found.params
