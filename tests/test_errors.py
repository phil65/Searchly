"""HTTP error replies become `searchly.exceptions` with the provider's explanation."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading
from typing import TYPE_CHECKING, Any

import anyenv
import pytest

import searchly
from searchly import (
    BadRequestError,
    InvalidAPIKeyError,
    ProviderResponseError,
    SearchProviderError,
    UsageLimitExceededError,
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping


class Server(HTTPServer):
    status = 500
    body = b""
    headers: Mapping[str, str] = {}
    requests = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"


class Handler(BaseHTTPRequestHandler):
    server: Server

    def _reply(self) -> None:
        self.server.requests += 1
        self.rfile.read(int(self.headers.get("content-length") or 0))
        self.send_response(self.server.status)
        for name, value in self.server.headers.items():
            self.send_header(name, value)
        self.send_header("content-length", str(len(self.server.body)))
        self.end_headers()
        self.wfile.write(self.server.body)

    do_GET = do_POST = _reply  # noqa: N815

    def log_message(self, *_: Any) -> None:
        pass


@pytest.fixture
def server() -> Iterator[Server]:
    server = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def _client(name: str, url: str) -> Any:
    if name == "AsyncSerpAPIClient":
        client = searchly.AsyncSerpAPIClient(api_key="k")
        client.BACKEND = url  # ty: ignore[invalid-assignment]
        return client
    if name == "AsyncDataForSEOClient":
        return searchly.AsyncDataForSEOClient(login="l", password="p", base_url=url)
    return getattr(searchly, name)(api_key="k", base_url=url)


@pytest.mark.parametrize(
    ("name", "status", "body", "error", "text"),
    [
        (
            "AsyncSerpAPIClient",
            429,
            {"error": "Your account has run out of searches."},
            UsageLimitExceededError,
            "Your account has run out of searches. (HTTP 429)",
        ),
        (
            "AsyncSearch1API",
            402,
            {"ok": False, "error": "Payment Required", "message": "Not enough credits"},
            UsageLimitExceededError,
            "Not enough credits (HTTP 402)",
        ),
        ("AsyncYouClient", 401, {"detail": "Bad key"}, InvalidAPIKeyError, "Bad key (HTTP 401)"),
        (
            "AsyncKagiClient",
            400,
            {"meta": {}, "error": [{"code": "a.b", "message": "No query"}, {"code": "c.d"}]},
            BadRequestError,
            "No query; c.d (HTTP 400)",
        ),
        (
            "AsyncLinkUpClient",
            400,
            {
                "statusCode": 400,
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Validation failed",
                    "details": [{"field": "depth", "message": "unknown depth"}],
                },
            },
            BadRequestError,
            "Validation failed: unknown depth (HTTP 400)",
        ),
        (
            "AsyncDataForSEOClient",
            401,
            {"status_code": 40100, "status_message": "Not authorized.", "tasks": None},
            InvalidAPIKeyError,
            "Not authorized. (HTTP 401)",
        ),
        (
            "AsyncSerperClient",
            403,
            {"message": "Unauthorized.", "statusCode": 403},
            BadRequestError,
            "Unauthorized. (HTTP 403)",
        ),
        (
            "AsyncJigsawStackClient",
            500,
            {"success": False, "message": "Try again"},
            ProviderResponseError,
            "Try again (HTTP 500)",
        ),
        ("AsyncTavilyClient", 502, "<html>Bad gateway", ProviderResponseError, "HTTP Error 502"),
        ("AsyncYouClient", 500, {}, ProviderResponseError, "HTTP Error 500"),
    ],
)
async def test_error_replies(
    server: Server, name: str, status: int, body: Any, error: type[Exception], text: str
):
    server.status = status
    server.body = (body if isinstance(body, str) else json.dumps(body)).encode()
    async with _client(name, server.url) as client:
        with pytest.raises(SearchProviderError) as info:
            await client.web_search("q")
    assert type(info.value) is error
    assert str(info.value) == text
    # Code written for anyenv's error keeps working.
    assert isinstance(info.value, anyenv.ResponseError)
    assert info.value.status_code == status
    assert info.value.response.text == server.body.decode()


def _brave_error(code: str, detail: str) -> bytes:
    return json.dumps({"type": "ErrorResponse", "error": {"code": code, "detail": detail}}).encode()


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The seconds Brave's client waited; it doesn't really wait."""
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("searchly.providers.brave_provider.client.asyncio.sleep", sleep)
    return waits


@pytest.mark.parametrize(
    ("status", "code", "error"),
    [
        (401, "UNAUTHORIZED", InvalidAPIKeyError),
        (422, "SUBSCRIPTION_TOKEN_INVALID", BadRequestError),
        (402, "CREDIT_EXHAUSTED", UsageLimitExceededError),
        (429, "QUOTA_LIMITED", UsageLimitExceededError),
    ],
)
async def test_brave_raises_lasting_errors_at_once(
    server: Server, waits: list[float], status: int, code: str, error: type[Exception]
):
    pytest.importorskip("brave_search_python_client")
    server.status, server.body = status, _brave_error(code, "What is wrong")
    client = searchly.AsyncBraveSearch(api_key="k", retries=3)
    client.client._base_url = f"{server.url}/"
    for search in (client.web_search, client.news_search):
        with pytest.raises(error, match=f"What is wrong .HTTP {status}."):
            await search("q")
    assert server.requests == 2  # noqa: PLR2004
    assert waits == []


@pytest.mark.parametrize(
    ("status", "headers", "wait_time", "expected"),
    [
        (429, {"X-RateLimit-Reset": "1, 1419704"}, 3, [3, 3, 4, 8]),
        (429, {"X-RateLimit-Reset": "2, 1419704"}, 0, [2, 4, 8, 16]),
        (429, {}, 0, [1, 2, 4, 8]),
        (503, {}, 3, [3, 3, 3, 3]),
    ],
)
async def test_brave_retries_errors_that_pass(
    server: Server,
    waits: list[float],
    status: int,
    headers: dict[str, str],
    wait_time: int,
    expected: list[int],
):
    pytest.importorskip("brave_search_python_client")
    server.status, server.headers = status, headers
    server.body = _brave_error("RATE_LIMITED", "Too fast") if status == 429 else b"<html>"  # noqa: PLR2004
    client = searchly.AsyncBraveSearch(api_key="k", retries=4, wait_time=wait_time)
    client.client._base_url = f"{server.url}/"
    with pytest.raises(ProviderResponseError):
        await client.web_search("q")
    assert server.requests == 5  # noqa: PLR2004
    assert waits == expected


async def test_brave_retries_connection_errors(waits: list[float]):
    pytest.importorskip("brave_search_python_client")
    from brave_search_python_client import BraveSearchAPIError

    client = searchly.AsyncBraveSearch(api_key="k", retries=2)
    client.client._base_url = "http://127.0.0.1:1/"
    with pytest.raises(BraveSearchAPIError):
        await client.web_search("q")
    assert waits == [2, 2]
