"""Regression tests for Exa, Brave, and JigsawStack provider fixes."""

import asyncio
import builtins
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
import threading
from typing import TYPE_CHECKING, Any

import anyenv
import pytest

from searchly import (
    AsyncBraveSearch,
    AsyncExaClient,
    AsyncJigsawStackClient,
    ProviderResponseError,
)


if TYPE_CHECKING:
    from collections.abc import Callable


def _start_server(
    reply: dict[str, Any] | Callable[[str, Any], dict[str, Any]],
    *,
    status: int = 200,
) -> tuple[ThreadingHTTPServer, str, list[tuple[str, str, Any]]]:
    seen: list[tuple[str, str, Any]] = []

    class _Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _handle(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length)) if length else None
            seen.append((self.command, self.path, body))
            payload = reply(self.path, body) if callable(reply) else reply
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = _handle  # noqa: N815

        def log_message(self, *_: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}", seen


def test_exa_works_across_multiple_event_loops():
    """AsyncExaClient recreates its SDK client when called from a different event loop (#20)."""
    pytest.importorskip("exa_py")
    server, base_url, _ = _start_server({"requestId": "1", "results": []})
    try:
        client = AsyncExaClient(api_key="k")
        client.client.base_url = base_url
        for _ in range(4):
            res = asyncio.run(client.web_search("x"))
            assert res.results == []
    finally:
        server.shutdown()
        server.server_close()


def test_exa_works_after_aclose_on_another_event_loop():
    """aclose() from another loop doesn't leave a client that belongs to the closed one."""
    pytest.importorskip("exa_py")
    server, base_url, seen = _start_server({"requestId": "1", "results": []})
    try:
        client = AsyncExaClient(api_key="k")
        client.client.base_url = base_url
        for _ in range(3):
            asyncio.run(client.web_search("x"))
            asyncio.run(client.aclose())
        assert len(seen) == 3  # noqa: PLR2004
    finally:
        server.shutdown()
        server.server_close()


async def test_exa_async_context_manager_and_aclose():
    """AsyncExaClient supports async with and aclose() (#20)."""
    pytest.importorskip("exa_py")
    server, base_url, _ = _start_server({"requestId": "1", "results": []})
    try:
        async with AsyncExaClient(api_key="k") as client:
            client.client.base_url = base_url
            res = await client.web_search("x")
            assert res.results == []
        assert client.client._client is None
    finally:
        server.shutdown()
        server.server_close()


async def test_exa_prefers_summary_and_caps_max_results():
    """Exa prefers result.summary over text when present and caps numResults at 100 (#23)."""
    pytest.importorskip("exa_py")
    server, base_url, seen = _start_server({
        "requestId": "1",
        "results": [
            {
                "id": "1",
                "url": "https://a.example",
                "title": "t",
                "text": "FULL PAGE TEXT",
                "summary": "SHORT SUMMARY",
            }
        ],
    })
    try:
        async with AsyncExaClient(api_key="k") as client:
            client.client.base_url = base_url
            res = await client.web_search("x", summary=True, max_results=150)
        assert res.results[0].snippet == "SHORT SUMMARY"
        assert seen[0][2]["numResults"] == 100  # noqa: PLR2004
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    ("options", "contents", "snippet"),
    [
        ({}, {"highlights": True}, "one two"),
        ({"max_characters": 9}, {"text": {"maxCharacters": 9}}, "page text"),
        ({"summary": True}, {"summary": True}, "short"),
        ({"contents": {"text": True}}, {"text": True}, "page text"),
        (
            {"contents": {"highlights": {"max_characters": 9}}, "summary": {"query": "q"}},
            {"highlights": {"maxCharacters": 9}, "summary": {"query": "q"}},
            "short",
        ),
        ({"contents": False, "summary": True}, None, ""),
    ],
)
async def test_exa_contents(options: dict[str, Any], contents: dict[str, Any], snippet: str):
    """The snippet is a short excerpt by default, and `contents` can be set."""
    pytest.importorskip("exa_py")
    texts = {"highlights": ["one", "two"], "text": "page text", "summary": "short"}

    def reply(_: str, body: Any) -> dict[str, Any]:
        found = {name: texts[name] for name in body.get("contents") or {}}
        return {"requestId": "1", "results": [{"id": "1", "url": "https://a.example", **found}]}

    server, base_url, seen = _start_server(reply)
    try:
        async with AsyncExaClient(api_key="k") as client:
            client.client.base_url = base_url
            res = await client.web_search("x", **options)
        assert seen[0][2].get("contents") == contents
        assert res.results[0].snippet == snippet
    finally:
        server.shutdown()
        server.server_close()


async def test_brave_disables_text_decorations_by_default(monkeypatch: pytest.MonkeyPatch):
    """Brave web_search defaults text_decorations=False and allows overriding (#21)."""
    pytest.importorskip("brave_search_python_client")
    client = AsyncBraveSearch(api_key="k")
    seen: list[bool] = []

    class _Web:
        web = None

    async def fake_web(req: Any, **_: Any) -> _Web:
        seen.append(req.text_decorations)
        return _Web()

    monkeypatch.setattr(client.client, "web", fake_web)
    await client.web_search("python")
    await client.web_search("python", text_decorations=True)
    assert seen == [False, True]


@pytest.mark.parametrize(("retries", "expected_requests"), [(0, 1), (1, 2), (2, 3), (3, 4)])
async def test_brave_retries_makes_expected_attempts(retries: int, expected_requests: int):
    """Brave retries=N makes 1 initial request plus N retries (#24)."""
    pytest.importorskip("brave_search_python_client")
    server, base_url, seen = _start_server({}, status=500)
    try:
        client = AsyncBraveSearch(api_key="k", retries=retries, wait_time=0)
        client.client._base_url = f"{base_url}/"
        with pytest.raises(ProviderResponseError):
            await client.web_search("x")
        assert len(seen) == expected_requests
    finally:
        server.shutdown()
        server.server_close()


async def test_brave_news_prefers_page_age_over_age():
    """Brave news_search prefers page_age over relative age (#27)."""
    pytest.importorskip("brave_search_python_client")
    meta = {
        "scheme": "https",
        "netloc": "a.example",
        "hostname": "a.example",
        "favicon": "https://a.example/i.png",
        "path": "/",
    }
    reply = {
        "type": "news",
        "query": {"original": "x", "spellcheck_off": False, "show_strict_warning": False},
        "results": [
            {
                "type": "news_result",
                "title": "with page_age",
                "url": "https://a.example/1",
                "description": "d",
                "age": "48 minutes ago",
                "page_age": "2024-12-31T17:09:03",
                "meta_url": meta,
            },
            {
                "type": "news_result",
                "title": "without page_age",
                "url": "https://a.example/2",
                "description": "d",
                "age": "2 hours ago",
                "meta_url": meta,
            },
        ],
    }
    server, base_url, _ = _start_server(reply)
    try:
        client = AsyncBraveSearch(api_key="k")
        client.client._base_url = f"{base_url}/"
        news = await client.news_search("x")
        assert news.results[0].published == "2024-12-31T17:09:03"
        assert news.results[1].published == "2 hours ago"
    finally:
        server.shutdown()
        server.server_close()


async def test_jigsawstack_strips_strong_tags_and_unescapes_html(monkeypatch: pytest.MonkeyPatch):
    """JigsawStack strips <strong> tags before unescaping HTML entities (#21)."""

    async def fake_post_json(*_: Any, **__: Any) -> dict[str, Any]:
        return {
            "success": True,
            "results": [
                {
                    "title": "Paris",
                    "url": "https://a.example",
                    "description": (
                        "Paris is the <strong>capital</strong>; the country&#x27;s "
                        "&lt;strong&gt; &amp; &lt;div&gt; city"
                    ),
                }
            ],
        }

    monkeypatch.setattr(anyenv.HttpSession, "post_json", fake_post_json)
    client = AsyncJigsawStackClient(api_key="k")
    res = await client.web_search("paris")
    assert res.results[0].snippet == "Paris is the capital; the country's <strong> & <div> city"


async def test_jigsawstack_requests_no_overview_by_default(monkeypatch: pytest.MonkeyPatch):
    """The overview isn't returned, so it's only generated on request."""
    seen: list[bool] = []

    async def fake_post_json(_: Any, _url: str, json_data: Any, **__: Any) -> dict[str, Any]:
        seen.append(json_data["ai_overview"])
        return {"success": True, "results": []}

    monkeypatch.setattr(anyenv.HttpSession, "post_json", fake_post_json)
    client = AsyncJigsawStackClient(api_key="k")
    await client.web_search("paris")
    await client.web_search("paris", ai_overview=True)
    assert seen == [False, True]


@pytest.mark.parametrize(
    ("cls", "blocked_module", "expected_extra"),
    [
        (AsyncExaClient, "exa_py", 'pip install "searchly[exa]"'),
        (
            AsyncBraveSearch,
            "brave_search_python_client",
            'pip install "searchly[brave_search_python_client]"',
        ),
    ],
)
def test_missing_optional_dependency_mentions_extra(
    monkeypatch: pytest.MonkeyPatch,
    cls: type[Any],
    blocked_module: str,
    expected_extra: str,
):
    """Missing optional SDK error tells the user which extra to install (#32)."""
    real_import = builtins.__import__

    def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == blocked_module or name.startswith(f"{blocked_module}."):
            raise ModuleNotFoundError(name=blocked_module)
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, blocked_module, raising=False)
    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(ImportError) as exc_info:
        cls(api_key="k")
    assert expected_extra in str(exc_info.value)
