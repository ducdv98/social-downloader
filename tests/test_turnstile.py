"""Checking a Turnstile answer with Cloudflare (Phase 7, item 4b).

cobalt: security/turnstile.js (19 lines).

    const result = await fetch(
        "https://challenges.cloudflare.com/turnstile/v0/siteverify", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            secret: env.turnstileSecret,
            response: turnstileResponse,
            remoteip: ip,
        }),
    })
    .then(r => r.json())
    .catch(() => {});
    return !!result?.success;

Any failure (network, a body that is not JSON) is `false`, and the status code is
never read. Our differences (ADR 0021, 4b): the shared client's 10-second timeout
(cobalt's fetch has none), `success` must be exactly `true`, and `remoteip` is left
out when there is no client address (JSON.stringify drops `undefined` the same way).

respx replaces the network: an unmocked request fails the test. Async code runs
through asyncio.run, like the rest of the suite.
"""

import asyncio
import json
from collections.abc import Iterator

import httpx
import pytest
import respx

from social_downloader.infra.http import create_http_client
from social_downloader.infra.turnstile import TURNSTILE_VERIFY_URL, verify_turnstile

SECRET = "1x0000000000000000000000000000000AA"  # Cloudflare's always-pass test secret
ANSWER = "XXXX.DUMMY.TOKEN.XXXX"  # what Cloudflare's test sitekey gives the browser
IP = "203.0.113.7"

# The shapes Cloudflare documents for siteverify.
PASSED = {
    "success": True,
    "challenge_ts": "2026-12-10T10:00:00.000Z",
    "hostname": "example.com",
    "error-codes": [],
    "action": "",
    "cdata": "",
}
FAILED = {"success": False, "error-codes": ["invalid-input-response"]}


def _verify(remote_ip: str | None = IP, *, answer: str = ANSWER) -> bool:
    async def run() -> bool:
        async with create_http_client() as client:
            return await verify_turnstile(
                client, secret=SECRET, response=answer, remote_ip=remote_ip
            )

    return asyncio.run(run())


@pytest.fixture
def cloudflare() -> Iterator[respx.Route]:
    """The siteverify endpoint, answering PASSED unless a test changes it."""
    with respx.mock(assert_all_called=False) as router:
        route = router.post(TURNSTILE_VERIFY_URL)
        route.return_value = httpx.Response(200, json=PASSED)
        yield route


def _sent_body(route: respx.Route) -> object:
    return json.loads(route.calls.last.request.content)


# --- the request ---------------------------------------------------------------------


def test_url_matches_cobalt() -> None:
    assert (
        TURNSTILE_VERIFY_URL
        == "https://challenges.cloudflare.com/turnstile/v0/siteverify"
    )


def test_posts_once(cloudflare: respx.Route) -> None:
    _verify()
    assert cloudflare.call_count == 1
    assert cloudflare.calls.last.request.method == "POST"


def test_sends_json(cloudflare: respx.Route) -> None:
    _verify()
    content_type = cloudflare.calls.last.request.headers["content-type"]
    assert content_type == "application/json"


def test_body_has_secret_answer_and_ip(cloudflare: respx.Route) -> None:
    _verify()
    assert _sent_body(cloudflare) == {
        "secret": SECRET,
        "response": ANSWER,
        "remoteip": IP,
    }


def test_ipv6_is_sent_as_it_is(cloudflare: respx.Route) -> None:
    # The raw client address (cobalt's req.ip), not the /32 group the token uses.
    _verify("2001:db8:abcd:12ff::1")
    body = _sent_body(cloudflare)
    assert isinstance(body, dict)
    assert body["remoteip"] == "2001:db8:abcd:12ff::1"


def test_no_ip_leaves_remoteip_out(cloudflare: respx.Route) -> None:
    # Not "remoteip": null: Cloudflare's field is optional, and JSON.stringify drops
    # an undefined value the same way.
    _verify(None)
    assert _sent_body(cloudflare) == {"secret": SECRET, "response": ANSWER}


def test_the_answer_is_sent_unchanged(cloudflare: respx.Route) -> None:
    answer = "0.AbC-_+/=~ é"
    _verify(answer=answer)
    body = _sent_body(cloudflare)
    assert isinstance(body, dict)
    assert body["response"] == answer


def test_options_are_keyword_only() -> None:
    async def run() -> None:
        async with create_http_client() as client:
            await verify_turnstile(client, SECRET, ANSWER, IP)  # type: ignore[call-arg]

    with pytest.raises(TypeError):
        asyncio.run(run())


# --- the answer ----------------------------------------------------------------------


def test_success_true_passes(cloudflare: respx.Route) -> None:
    assert _verify() is True


def test_success_false_fails(cloudflare: respx.Route) -> None:
    cloudflare.return_value = httpx.Response(200, json=FAILED)
    assert _verify() is False


# (status, raw body) that must give False. cobalt's `!!result?.success` would let
# the truthy rows through; we accept the JSON value `true` only.
REJECTED_REPLIES = [
    pytest.param(200, '{"success": "true"}', id="success is a string"),
    pytest.param(200, '{"success": 1}', id="success is a number"),
    pytest.param(200, '{"success": [true]}', id="success is a list"),
    pytest.param(200, '{"success": null}', id="success is null"),
    pytest.param(200, "{}", id="no success field"),
    pytest.param(200, '{"Success": true}', id="field name is case-sensitive"),
    pytest.param(200, "true", id="bare true"),
    pytest.param(200, "[]", id="a list"),
    pytest.param(200, '[{"success": true}]', id="a list holding the object"),
    pytest.param(200, "null", id="null"),
    pytest.param(200, "", id="empty body"),
    pytest.param(200, "<html>bad gateway</html>", id="not json"),
    pytest.param(200, '{"success": tru', id="cut-off json"),
    pytest.param(400, json.dumps(FAILED), id="400 with success false"),
    pytest.param(502, "Bad Gateway", id="502 text"),
]


@pytest.mark.parametrize(("status", "body"), REJECTED_REPLIES)
def test_anything_else_fails(cloudflare: respx.Route, status: int, body: str) -> None:
    cloudflare.return_value = httpx.Response(status, text=body)
    assert _verify() is False


def test_the_status_code_is_not_read(cloudflare: respx.Route) -> None:
    # cobalt calls r.json() whatever the status, so a 500 that still says
    # success: true passes. No raise_for_status.
    cloudflare.return_value = httpx.Response(500, json=PASSED)
    assert _verify() is True


def test_extra_fields_are_ignored(cloudflare: respx.Route) -> None:
    cloudflare.return_value = httpx.Response(200, json={"success": True})
    assert _verify() is True


NETWORK_ERRORS = [
    pytest.param(httpx.ConnectError("refused"), id="connection refused"),
    pytest.param(httpx.ConnectTimeout("slow connect"), id="connect timeout"),
    pytest.param(httpx.ReadTimeout("slow answer"), id="read timeout"),
    pytest.param(httpx.RemoteProtocolError("broken"), id="broken connection"),
]


@pytest.mark.parametrize("error", NETWORK_ERRORS)
def test_network_errors_fail(cloudflare: respx.Route, error: Exception) -> None:
    cloudflare.side_effect = error
    assert _verify() is False


def test_other_exceptions_are_not_swallowed(cloudflare: respx.Route) -> None:
    # Only httpx.HTTPError and the JSON ValueError mean "not verified". A bug
    # elsewhere must still reach the generic handler, not look like a bad captcha.
    cloudflare.side_effect = RuntimeError("a bug, not a network problem")
    with pytest.raises(RuntimeError):
        _verify()
