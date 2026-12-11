from typing import Final

import httpx

# cobalt: security/turnstile.js. Cloudflare checks the answer the browser got from
# the Turnstile challenge and replies with a JSON object holding a boolean "success".
TURNSTILE_VERIFY_URL: Final = (
    "https://challenges.cloudflare.com/turnstile/v0/siteverify"
)


async def verify_turnstile(
    client: httpx.AsyncClient, *, secret: str, response: str, remote_ip: str | None
) -> bool:
    body = {"secret": secret, "response": response}
    if remote_ip is not None:
        body["remoteip"] = remote_ip

    # The status code is not read: cobalt parses the body whatever the status.
    try:
        reply = await client.post(TURNSTILE_VERIFY_URL, json=body)
    except httpx.HTTPError:
        return False

    try:
        data = reply.json()
    except ValueError:
        return False

    return isinstance(data, dict) and data.get("success") is True
