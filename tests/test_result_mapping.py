"""Providers map each API's response onto the unified result models (fake responses)."""

from typing import Any

import anyenv
import pytest

from searchly import (
    AsyncJigsawStackClient,
    AsyncKagiClient,
    AsyncLinkUpClient,
    AsyncSearch1API,
    AsyncSerpAPIClient,
    AsyncSerperClient,
    AsyncTavilyClient,
    AsyncYouClient,
    NewsSearchProvider,
    NewsSearchResult,
    WebSearchResult,
    YouConfig,
)
from searchly.exceptions import (
    BadRequestError,
    InvalidAPIKeyError,
    SearchProviderError,
    UsageLimitExceededError,
)


class FakeHttp:
    """Replaces `anyenv.HttpSession.get_json` / `post_json`: records requests, returns `reply`."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, reply: dict[str, Any]) -> None:
        self.reply = reply
        self.calls: list[dict[str, Any]] = []

        async def get_json(_: Any, url: str, **options: Any) -> dict[str, Any]:
            self.calls.append({"url": url, **options})
            return self.reply

        async def post_json(_: Any, url: str, json_data: Any, **options: Any) -> dict[str, Any]:
            self.calls.append({"url": url, "json": json_data, **options})
            return self.reply

        monkeypatch.setattr(anyenv.HttpSession, "get_json", get_json)
        monkeypatch.setattr(anyenv.HttpSession, "post_json", post_json)


class FakeErrorResponse:
    """Minimal stand-in for `anyenv.HttpResponse` inside `anyenv.ResponseError`."""

    def __init__(self, status_code: int, body: dict[str, Any]) -> None:
        self.status_code = status_code
        self._body = body

    def json(self) -> dict[str, Any]:
        return self._body


@pytest.mark.parametrize(
    ("mode", "reply", "options", "answer", "structured_data", "snippet"),
    [
        (
            "searchResults",
            {
                "results": [
                    {"name": "Example", "url": "https://example.com", "content": "Page text"}
                ]
            },
            {},
            None,
            None,
            "Page text",
        ),
        (
            "sourcedAnswer",
            {
                "answer": "Example answer",
                "sources": [
                    {"name": "Example", "url": "https://example.com", "snippet": "Answer source"}
                ],
            },
            {},
            "Example answer",
            None,
            "Answer source",
        ),
        ("structured", {"value": 42}, {}, None, {"value": 42}, None),
        (
            "structured",
            {
                "data": {"value": 42},
                "sources": [
                    {"name": "Example", "url": "https://example.com", "content": "Object source"}
                ],
            },
            {"includeSources": True},
            None,
            {"value": 42},
            "Object source",
        ),
    ],
)
async def test_linkup_output_formats(
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    reply: dict[str, Any],
    options: dict[str, Any],
    answer: str | None,
    structured_data: dict[str, Any] | None,
    snippet: str | None,
):
    http = FakeHttp(monkeypatch, reply)
    async with AsyncLinkUpClient(api_key="test") as client:
        response = await client.web_search("test", outputType=mode, **options)
    assert http.calls[0]["json"]["outputType"] == mode
    assert response.results == (
        []
        if snippet is None
        else [WebSearchResult(title="Example", url="https://example.com", snippet=snippet)]
    )
    dumped = response.model_dump()
    if answer is None:
        assert "answer" not in dumped
    else:
        assert dumped["answer"] == answer
    if structured_data is None:
        assert "structured_data" not in dumped
    else:
        assert dumped["structured_data"] == structured_data


async def test_serper_web_and_news(monkeypatch: pytest.MonkeyPatch):
    http = FakeHttp(
        monkeypatch,
        {
            "organic": [{"title": "T", "link": "https://a.example", "snippet": "S"}] * 3,
            "news": [
                {
                    "title": "N",
                    "link": "https://n.example",
                    "snippet": "NS",
                    "source": "Src",
                    "date": "1 hour ago",
                }
            ],
        },
    )
    client = AsyncSerperClient(api_key="k")
    web = await client.web_search("q", max_results=2, country="DE", language="de", date_range="w")
    assert web.results == [WebSearchResult(title="T", url="https://a.example", snippet="S")] * 2
    assert http.calls[0]["json"] == {"q": "q", "num": 2, "gl": "de", "hl": "de", "tbs": "qdr:w"}
    assert http.calls[0]["headers"]["X-API-KEY"] == "k"
    news = await client.news_search("q")
    assert news.results == [
        NewsSearchResult(
            title="N",
            url="https://n.example",
            snippet="NS",
            source="Src",
            published="1 hour ago",
        )
    ]
    assert http.calls[1]["url"].endswith("/news")


async def test_serpapi_web_and_news(monkeypatch: pytest.MonkeyPatch):
    http = FakeHttp(
        monkeypatch,
        {
            "organic_results": [{"title": "T", "link": "https://a.example", "snippet": "S"}] * 3,
            "news_results": [
                {"title": "N", "link": "https://n.example", "source": "Src", "date": "today"}
            ],
        },
    )
    client = AsyncSerpAPIClient(api_key="k")
    web = await client.web_search("q", max_results=2, country="GB", language="en")
    assert web.results == [WebSearchResult(title="T", url="https://a.example", snippet="S")] * 2
    params = http.calls[0]["params"]
    assert (params["gl"], params["hl"], params["safe"]) == ("gb", "en", "active")
    assert "num" not in params
    news = await client.news_search("q", time_period="d", safe=False)
    assert news.results[0].source == "Src"
    assert news.results[0].snippet == ""
    params = http.calls[1]["params"]
    assert (params["tbm"], params["tbs"]) == ("nws", "qdr:d")
    assert params["safe"] == "off"
    assert "num" not in params


async def test_serpapi_top_news(monkeypatch: pytest.MonkeyPatch):
    def item(name: str, **extra: str) -> dict[str, str]:
        return {"title": name, "link": f"https://{name}.example", "source": "Src", **extra}

    FakeHttp(
        monkeypatch,
        {
            "top_news": [item("a", published_at="2026-09-22 14:47:00 UTC"), item("b")],
            "news_results": [item("b", snippet="S"), item("c")],
        },
    )
    news = await AsyncSerpAPIClient(api_key="k").news_search("q")
    assert [result.title for result in news.results] == ["a", "b", "c"]
    assert news.results[0].published == "2026-09-22 14:47:00 UTC"
    news = await AsyncSerpAPIClient(api_key="k").news_search("q", max_results=1)
    assert [result.title for result in news.results] == ["a"]


async def test_you_v1_web_search(monkeypatch: pytest.MonkeyPatch):
    http = FakeHttp(
        monkeypatch,
        {
            "results": {
                "web": [
                    {"title": "T", "url": "https://a.example", "description": "D"},
                    {
                        "title": "H",
                        "url": "https://h.example",
                        "description": "",
                        "contents": {"highlights": ["p1", "p2"]},
                    },
                    {
                        "title": "S",
                        "url": "https://s.example",
                        "snippets": ["s1", "s2"],
                    },
                ]
            }
        },
    )
    client = AsyncYouClient(api_key="k")
    assert not isinstance(client, NewsSearchProvider)
    web = await client.web_search("q", country="US", language="en", freshness="week")
    assert web.results == [
        WebSearchResult(title="T", url="https://a.example", snippet="D"),
        WebSearchResult(title="H", url="https://h.example", snippet="p1 p2"),
        WebSearchResult(title="S", url="https://s.example", snippet="s1 s2"),
    ]
    assert http.calls[0]["url"] == "https://ydc-index.io/v1/search"
    assert http.calls[0]["headers"] == {"X-API-Key": "k"}
    body = http.calls[0]["json"]
    assert (body["country"], body["language"], body["freshness"]) == ("US", "EN", "week")


@pytest.mark.parametrize(
    ("mode", "contents", "count", "snippet"),
    [
        ("highlights", {"highlights": ["p1", "p2"]}, 50, "p1 p2"),
        ("full_page", {"markdown": "# Page", "html": "<h1>Page</h1>"}, 100, "# Page"),
        ("full_page", {"html": "<h1>Page</h1>"}, 100, "<h1>Page</h1>"),
        ("full_page", None, 100, "D"),  # not in the cache
    ],
)
async def test_you_extraction(
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    contents: dict[str, Any] | None,
    count: int,
    snippet: str,
):
    item = {"title": "T", "url": "https://a.example", "description": "D", "snippets": ["s"]}
    http = FakeHttp(monkeypatch, {"results": {"web": [{**item, "contents": contents}]}})
    client = YouConfig(api_key="k", timeout=120).get_provider()  # type: ignore[arg-type]
    extraction = {"extraction_mode": mode}
    web = await client.web_search("q", max_results=100, extraction=extraction)
    assert [result.snippet for result in web.results] == [snippet]
    assert http.calls[0]["json"]["count"] == count
    assert http.calls[0]["json"]["extraction"] == extraction
    assert http.calls[0]["timeout"] == 120  # noqa: PLR2004


async def test_kagi_v1_web_and_news(monkeypatch: pytest.MonkeyPatch):
    http = FakeHttp(
        monkeypatch,
        {
            "data": {
                "search": [
                    {"title": "T", "url": "https://a.example", "snippet": None},
                    {"title": "No URL"},
                ],
                "news": [
                    {
                        "title": "N",
                        "url": "https://n.example",
                        "snippet": "NS",
                        "time": "2026-12-01T10:00:00Z",
                        "props": {"group_id": "example.com"},
                    }
                ],
                "related_search": [{"title": "related query"}],
            }
        },
    )
    client = AsyncKagiClient(api_key="k")
    assert isinstance(client, NewsSearchProvider)
    web = await client.web_search("q", country="DE")
    assert web.results == [WebSearchResult(title="T", url="https://a.example", snippet="")]
    assert http.calls[0]["url"] == "https://kagi.com/api/v1/search"
    assert http.calls[0]["headers"] == {"Authorization": "Bearer k"}
    assert http.calls[0]["json"]["workflow"] == "search"
    assert http.calls[0]["json"]["filters"] == {"region": "DE"}

    news = await client.news_search("q")
    assert news.results == [
        NewsSearchResult(
            title="N",
            url="https://n.example",
            snippet="NS",
            source="example.com",
            published="2026-12-01T10:00:00Z",
        )
    ]
    assert http.calls[1]["json"]["workflow"] == "news"


async def test_kagi_html_entities(monkeypatch: pytest.MonkeyPatch):
    item = {"title": "Q&amp;A", "url": "https://a.example", "snippet": "&quot;I&#39;m&quot; &lt;b>"}
    FakeHttp(monkeypatch, {"data": {"search": [item], "news": [item]}})
    client = AsyncKagiClient(api_key="k")
    for search in (client.web_search, client.news_search):
        (result,) = (await search("q")).results
        assert (result.title, result.snippet) == ("Q&A", '"I\'m" <b>')
    # The snippet is a page's Markdown then.
    (result,) = (await client.web_search("q", extract={"count": 1})).results
    assert (result.title, result.snippet) == ("Q&A", item["snippet"])


async def test_kagi_summarize_uses_v0_bot_auth(monkeypatch: pytest.MonkeyPatch):
    http = FakeHttp(monkeypatch, {"data": {"output": "Summary."}})
    client = AsyncKagiClient(api_key="k")
    assert await client.summarize(url="https://a.example", target_language="DE") == "Summary."
    assert http.calls[0]["url"] == "https://kagi.com/api/v0/summarize"
    assert http.calls[0]["headers"] == {"Authorization": "Bot k"}
    body = http.calls[0]["json"]
    assert body["url"] == "https://a.example"
    assert body["target_language"] == "DE"
    assert body["cache"] is True
    with pytest.raises(ValueError, match="not both"):
        await client.summarize(url="https://a.example", text="t")
    with pytest.raises(ValueError, match="must be provided"):
        await client.summarize()


async def test_kagi_summarize_long_text_uses_post():
    """Long text is sent in a POST JSON body so it does not hit URL length limits."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import json
    import threading

    seen: list[tuple[str, str, dict[str, Any] | None]] = []

    class _Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n)) if n else None
            seen.append((self.command, self.path, body))
            payload = json.dumps({"data": {"output": "long summary"}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST  # noqa: N815

        def log_message(self, *_: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        long_text = "a" * 80_000
        async with AsyncKagiClient(api_key="k", summarizer_base_url=base) as client:
            summary = await client.summarize(text=long_text, cache=False)
        assert summary == "long summary"
        assert seen[0][0] == "POST"
        assert seen[0][1] == "/summarize"
        assert seen[0][2] == {
            "engine": "cecil",
            "summary_type": "summary",
            "cache": False,
            "text": long_text,
        }
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    ("reply", "match"),
    [
        ({"meta": {}, "data": None, "error": [{"code": 1, "msg": "quota exceeded"}]}, "quota"),
        ({"meta": {}, "data": None}, "Kagi summarizer"),
        ({}, "Kagi summarizer"),
    ],
)
async def test_kagi_summarize_null_data_raises_provider_error(
    monkeypatch: pytest.MonkeyPatch, reply: dict[str, Any], match: str
):
    FakeHttp(monkeypatch, reply)
    client = AsyncKagiClient(api_key="k")
    with pytest.raises(SearchProviderError, match=match):
        await client.summarize(text="hello")


@pytest.mark.parametrize(
    ("status", "body", "error", "match"),
    [
        (400, {"detail": {"error": "bad topic"}}, BadRequestError, "bad topic"),
        (403, {"detail": {"error": "forbidden"}}, BadRequestError, "forbidden"),
        (422, {"detail": [{"msg": "invalid query"}]}, BadRequestError, "invalid query"),
        (401, {"detail": {"error": "invalid key"}}, InvalidAPIKeyError, "invalid"),
        (429, {"detail": {"error": "rate limit"}}, UsageLimitExceededError, "rate limit"),
        (432, {"detail": {"error": "plan limit"}}, UsageLimitExceededError, "plan limit"),
        (433, {"detail": {"error": "paygo limit"}}, UsageLimitExceededError, "paygo limit"),
        (500, {"detail": {"error": "server error"}}, anyenv.ResponseError, "HTTP 500"),
    ],
)
async def test_tavily_errors(
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    body: dict[str, Any],
    error: type[Exception],
    match: str,
):
    async def fail_request(*_: Any, **__: Any) -> anyenv.HttpResponse:
        resp = FakeErrorResponse(status, body)
        raise anyenv.ResponseError(f"HTTP {status}", resp)  # ty: ignore[invalid-argument-type]

    monkeypatch.setattr(anyenv.HttpSession, "request", fail_request)
    client = AsyncTavilyClient(api_key="k")
    with pytest.raises(error, match=match):
        await client.web_search("q")


async def test_tavily_news_results(monkeypatch: pytest.MonkeyPatch):
    FakeHttp(
        monkeypatch,
        {
            "results": [
                {"title": "N", "url": "https://n.example", "content": "C", "published_date": "d"}
            ]
        },
    )
    client = AsyncTavilyClient(api_key="k")
    news = await client.news_search("q")
    assert news.results == [
        NewsSearchResult(title="N", url="https://n.example", snippet="C", published="d")
    ]


@pytest.mark.parametrize(
    ("client_cls", "method", "kwargs", "null_list_reply", "null_fields_reply", "expected_result"),
    [
        (
            AsyncTavilyClient,
            "web_search",
            {},
            {"results": None},
            {"results": [{"title": None, "url": None, "content": None}]},
            WebSearchResult(title="", url="", snippet=""),
        ),
        (
            AsyncTavilyClient,
            "news_search",
            {},
            {"results": None},
            {"results": [{"title": None, "url": None, "content": None, "published_date": None}]},
            NewsSearchResult(title="", url="", snippet="", published=None),
        ),
        (
            AsyncSerperClient,
            "web_search",
            {},
            {"organic": None},
            {"organic": [{"title": None, "link": None, "snippet": None}]},
            WebSearchResult(title="", url="", snippet=""),
        ),
        (
            AsyncSerperClient,
            "news_search",
            {},
            {"news": None},
            {
                "news": [
                    {"title": None, "link": None, "snippet": None, "source": None, "date": None}
                ]
            },
            NewsSearchResult(title="", url="", snippet="", source=None, published=None),
        ),
        (
            AsyncSerpAPIClient,
            "web_search",
            {},
            {"organic_results": None},
            {"organic_results": [{"title": None, "link": None, "snippet": None}]},
            WebSearchResult(title="", url="", snippet=""),
        ),
        (
            AsyncSerpAPIClient,
            "news_search",
            {},
            {"top_news": None, "news_results": None},
            {
                "news_results": [
                    {"title": None, "link": None, "snippet": None, "source": None, "date": None}
                ]
            },
            NewsSearchResult(title="", url="", snippet="", source=None, published=None),
        ),
        (
            AsyncSearch1API,
            "web_search",
            {},
            {"results": None},
            {"results": [{"title": None, "link": None, "snippet": None}]},
            WebSearchResult(title="", url="", snippet=""),
        ),
        (
            AsyncJigsawStackClient,
            "web_search",
            {},
            {"results": None},
            {"results": [{"title": None, "url": None, "description": None}]},
            WebSearchResult(title="", url="", snippet=""),
        ),
        (
            AsyncLinkUpClient,
            "web_search",
            {},
            {"results": None},
            {"results": [{"name": None, "url": "https://a.example", "content": None}]},
            WebSearchResult(title="", url="https://a.example", snippet=""),
        ),
        (
            AsyncLinkUpClient,
            "web_search",
            {"output_type": "sourcedAnswer"},
            {"answer": "ok", "sources": None},
            {
                "answer": "ok",
                "sources": [{"name": None, "url": "https://a.example", "snippet": None}],
            },
            WebSearchResult(title="", url="https://a.example", snippet=""),
        ),
        (
            AsyncKagiClient,
            "web_search",
            {},
            {"data": {"search": None}},
            {"data": {"search": [{"title": None, "url": "https://a.example", "snippet": None}]}},
            WebSearchResult(title="", url="https://a.example", snippet=""),
        ),
        (
            AsyncKagiClient,
            "news_search",
            {},
            {"data": {"news": None}},
            {
                "data": {
                    "news": [
                        {
                            "title": None,
                            "url": "https://a.example",
                            "snippet": None,
                            "time": None,
                        }
                    ]
                }
            },
            NewsSearchResult(
                title="", url="https://a.example", snippet="", source=None, published=None
            ),
        ),
        (
            AsyncYouClient,
            "web_search",
            {},
            {"results": {"web": None}},
            {"results": {"web": [{"title": None, "url": None, "description": None}]}},
            WebSearchResult(title="", url="", snippet=""),
        ),
    ],
)
async def test_http_providers_handle_null_lists_and_fields(
    monkeypatch: pytest.MonkeyPatch,
    client_cls: type[Any],
    method: str,
    kwargs: dict[str, Any],
    null_list_reply: dict[str, Any],
    null_fields_reply: dict[str, Any],
    expected_result: WebSearchResult | NewsSearchResult,
):
    """HTTP providers coerce explicit JSON null lists and string fields (#38)."""
    client = client_cls(api_key="k")
    FakeHttp(monkeypatch, null_list_reply)
    empty = await getattr(client, method)("q", **kwargs)
    assert empty.results == []

    FakeHttp(monkeypatch, null_fields_reply)
    response = await getattr(client, method)("q", **kwargs)
    assert response.results == [expected_result]


async def test_search1_prefers_crawled_content_over_snippet(monkeypatch: pytest.MonkeyPatch):
    """Search1API prefers crawled `content` over `snippet` when present (#39)."""
    http = FakeHttp(
        monkeypatch,
        {
            "results": [
                {
                    "title": "Crawled",
                    "link": "https://a.example",
                    "snippet": "short snippet",
                    "content": "FULL CRAWLED PAGE MARKDOWN",
                },
                {
                    "title": "Uncrawled",
                    "link": "https://b.example",
                    "snippet": "fallback snippet",
                    "content": None,
                },
                {
                    "title": "Empty content",
                    "link": "https://c.example",
                    "snippet": "still fallback",
                    "content": "",
                },
            ]
        },
    )
    client = AsyncSearch1API(api_key="k")
    response = await client.web_search("x", crawl_results=1)
    assert http.calls[0]["json"]["crawl_results"] == 1
    assert response.results == [
        WebSearchResult(
            title="Crawled", url="https://a.example", snippet="FULL CRAWLED PAGE MARKDOWN"
        ),
        WebSearchResult(title="Uncrawled", url="https://b.example", snippet="fallback snippet"),
        WebSearchResult(title="Empty content", url="https://c.example", snippet="still fallback"),
    ]
