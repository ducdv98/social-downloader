"""Destination checks for media fetches, including redirects and length probes."""

import socket
from collections.abc import Iterable

import anyio
import httpcore
import httpx

from social_downloader.domain.address import is_blocked_address
from social_downloader.infra.http import create_http_client, outbound_proxy_routes

_CONNECTION_ATTEMPT_DELAY = 0.25


async def _public_addresses(
    host: str, port: int, *, allow_loopback: bool
) -> tuple[str, ...]:
    entries = await anyio.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = tuple(dict.fromkeys(sockaddr[0] for *_, sockaddr in entries))
    if not addresses or any(
        is_blocked_address(address, allow_loopback=allow_loopback)
        for address in addresses
    ):
        raise OSError("Media destination is blocked")
    return addresses


class _MediaBackend(httpcore.AnyIOBackend):
    def __init__(self, *, allow_loopback: bool) -> None:
        self._allow_loopback = allow_loopback

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        try:
            with anyio.fail_after(timeout):
                addresses = await _public_addresses(
                    host, port, allow_loopback=self._allow_loopback
                )
                return await self._connect_addresses(
                    addresses, port, local_address, socket_options
                )
        except TimeoutError as exc:
            raise httpcore.ConnectTimeout("Media connection timed out") from exc
        except OSError as exc:
            raise httpcore.ConnectError("Media destination is unavailable") from exc

    async def _connect_addresses(
        self,
        addresses: tuple[str, ...],
        port: int,
        local_address: str | None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None,
    ) -> httpcore.AsyncNetworkStream:
        connect = super().connect_tcp
        options = tuple(socket_options) if socket_options is not None else None
        winner: httpcore.AsyncNetworkStream | None = None
        last_error: httpcore.ConnectError | None = None
        try:
            async with anyio.create_task_group() as attempts:

                async def attempt(address: str, finished: anyio.Event) -> None:
                    nonlocal winner, last_error
                    try:
                        # The pool keeps the original hostname for TLS and HTTP.
                        stream = await connect(
                            address,
                            port,
                            local_address=local_address,
                            socket_options=options,
                        )
                        if winner is None:
                            winner = stream
                            attempts.cancel_scope.cancel()
                        else:
                            with anyio.CancelScope(shield=True):
                                await stream.aclose()
                    except httpcore.ConnectError as exc:
                        last_error = exc
                    finally:
                        finished.set()

                for address in addresses:
                    finished = anyio.Event()
                    attempts.start_soon(attempt, address, finished)
                    with anyio.move_on_after(_CONNECTION_ATTEMPT_DELAY):
                        await finished.wait()
        except BaseException:
            if winner is not None:
                with anyio.CancelScope(shield=True):
                    await winner.aclose()
            raise

        if winner is not None:
            return winner
        assert last_error is not None
        raise last_error


class _DirectMediaTransport(httpx.AsyncHTTPTransport):
    def __init__(self, *, allow_loopback: bool) -> None:
        # Keep HTTPX's default limits in the pool that controls outbound sockets.
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=httpx.create_ssl_context(),
            max_connections=100,
            max_keepalive_connections=20,
            keepalive_expiry=5.0,
            network_backend=_MediaBackend(allow_loopback=allow_loopback),
        )


class _ProxiedMediaTransport(httpx.AsyncHTTPTransport):
    def __init__(self, proxy: str, *, allow_loopback: bool) -> None:
        super().__init__(proxy=proxy)
        self._allow_loopback = allow_loopback

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        # An operator-configured proxy resolves the origin on its own network.
        # Check locally first and keep the original proxy request and routing.
        timeout = request.extensions.get("timeout", {}).get("connect")
        port = request.url.port
        if port is None:
            port = 443 if request.url.scheme == "https" else 80
        try:
            with anyio.fail_after(timeout):
                await _public_addresses(
                    request.url.raw_host.decode("ascii"),
                    port,
                    allow_loopback=self._allow_loopback,
                )
        except TimeoutError as exc:
            raise httpx.ConnectTimeout("Media DNS lookup timed out") from exc
        except OSError as exc:
            raise httpx.ConnectError("Media destination is unavailable") from exc
        return await super().handle_async_request(request)


def create_media_client(*, allow_loopback: bool) -> httpx.AsyncClient:
    # Use HTTPX's environment parser so proxy routing and NO_PROXY work as before.
    mounts: dict[str, httpx.AsyncBaseTransport | None] = {
        pattern: None
        if proxy is None
        else _ProxiedMediaTransport(proxy, allow_loopback=allow_loopback)
        for pattern, proxy in outbound_proxy_routes().items()
    }
    return create_http_client(
        transport=_DirectMediaTransport(allow_loopback=allow_loopback), mounts=mounts
    )
