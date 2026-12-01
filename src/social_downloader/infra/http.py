import httpx

HTTP_TIMEOUT = httpx.Timeout(10.0, connect=5.0)


def create_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=HTTP_TIMEOUT)
