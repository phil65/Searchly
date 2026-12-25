"""Providers map each API's response onto the unified result models (fake responses)."""

from typing import Any

import anyenv
import pytest

from searchly import (
    AsyncKagiClient,
    AsyncSerpAPIClient,
    AsyncSerperClient,
    AsyncTavilyClient,
    AsyncYouClient,
    NewsSearchProvider,
    NewsSearchResult,
    WebSearchResult,
)
from searchly.exceptions import (
    BadRequestError,
    InvalidAPIKeyError,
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


async def test_kagi_summarize_uses_v0_bot_auth(monkeypatch: pytest.MonkeyPatch):
    http = FakeHttp(monkeypatch, {"data": {"output": "Summary."}})
    client = AsyncKagiClient(api_key="k")
    assert await client.summarize(url="https://a.example", target_language="DE") == "Summary."
    assert http.calls[0]["url"] == "https://kagi.com/api/v0/summarize"
    assert http.calls[0]["headers"] == {"Authorization": "Bot k"}
    params = http.calls[0]["params"]
    assert params["url"] == "https://a.example"
    assert params["target_language"] == "DE"
    assert params["cache"] == "true"
    with pytest.raises(ValueError, match="not both"):
        await client.summarize(url="https://a.example", text="t")
    with pytest.raises(ValueError, match="must be provided"):
        await client.summarize()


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
    async def fail_post_json(*_: Any, **__: Any) -> dict[str, Any]:
        resp = FakeErrorResponse(status, body)
        raise anyenv.ResponseError(f"HTTP {status}", resp)  # ty: ignore[invalid-argument-type]

    monkeypatch.setattr(anyenv.HttpSession, "post_json", fail_post_json)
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
