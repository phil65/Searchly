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
    from collections.abc import Iterator


class Server(HTTPServer):
    status = 500
    body = b""

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"


class Handler(BaseHTTPRequestHandler):
    server: Server

    def _reply(self) -> None:
        self.rfile.read(int(self.headers.get("content-length") or 0))
        self.send_response(self.server.status)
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
