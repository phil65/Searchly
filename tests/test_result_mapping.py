"""Providers map each API's response onto the unified result models (fake responses)."""

from typing import Any

import anyenv
import httpx2
import pytest

from searchly import (
    AsyncKagiClient,
    AsyncSerpAPIClient,
    AsyncSerperClient,
    AsyncTavilyClient,
    AsyncYouClient,
    NewsSearchResult,
    WebSearchResult,
)
from searchly.exceptions import InvalidAPIKeyError, UsageLimitExceededError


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
            "organic_results": [{"title": "T", "link": "https://a.example", "snippet": "S"}],
            "news_results": [
                {"title": "N", "link": "https://n.example", "source": "Src", "date": "today"}
            ],
        },
    )
    client = AsyncSerpAPIClient(api_key="k")
    web = await client.web_search("q", country="GB", language="en")
    assert web.results == [WebSearchResult(title="T", url="https://a.example", snippet="S")]
    params = http.calls[0]["params"]
    assert (params["gl"], params["hl"], params["safe"]) == ("gb", "en", "active")
    news = await client.news_search("q", time_period="d", safe=False)
    assert news.results[0].source == "Src"
    assert news.results[0].snippet == ""
    params = http.calls[1]["params"]
    assert (params["tbm"], params["tbs"]) == ("nws", "qdr:d")
    assert "safe" not in params


async def test_you_web_and_news(monkeypatch: pytest.MonkeyPatch):
    http = FakeHttp(
        monkeypatch,
        {
            "hits": [{"title": "T", "url": "https://a.example", "description": "D"}],
            "news": {
                "results": [
                    {
                        "title": "N",
                        "url": "https://n.example",
                        "description": "ND",
                        "source_name": "Src",
                        "page_age": "2026-12-01",
                    }
                ]
            },
        },
    )
    client = AsyncYouClient(api_key="k")
    web = await client.web_search("q", country="US", language="en", freshness="week")
    assert web.results == [WebSearchResult(title="T", url="https://a.example", snippet="D")]
    params = http.calls[0]["params"]
    assert (params["country"], params["language"], params["freshness"]) == ("US", "EN", "week")
    news = await client.news_search("q", max_results=3)
    assert news.results[0].published == "2026-12-01"
    assert http.calls[1]["params"] == {"q": "q", "count": 3}


async def test_kagi_skips_related_searches(monkeypatch: pytest.MonkeyPatch):
    FakeHttp(
        monkeypatch,
        {
            "data": [
                {"t": 0, "title": "T", "url": "https://a.example", "snippet": None},
                {"t": 1, "list": ["related query"]},
                {"t": 0, "title": "No URL"},
            ]
        },
    )
    client = AsyncKagiClient(api_key="k")
    response = await client.web_search("q")
    assert response.results == [WebSearchResult(title="T", url="https://a.example", snippet="")]


async def test_kagi_summarize(monkeypatch: pytest.MonkeyPatch):
    http = FakeHttp(monkeypatch, {"data": {"output": "Summary."}})
    client = AsyncKagiClient(api_key="k")
    assert await client.summarize(url="https://a.example", target_language="DE") == "Summary."
    params = http.calls[0]["params"]
    assert params["url"] == "https://a.example"
    assert params["target_language"] == "DE"
    assert params["cache"] == "true"
    with pytest.raises(ValueError, match="not both"):
        await client.summarize(url="https://a.example", text="t")
    with pytest.raises(ValueError, match="must be provided"):
        await client.summarize()


@pytest.mark.parametrize(
    ("status", "error"),
    [(429, UsageLimitExceededError), (401, InvalidAPIKeyError), (500, httpx2.HTTPStatusError)],
)
async def test_tavily_errors(status: int, error: type[Exception]):
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(status, json={"detail": {"error": "limit"}})

    client = AsyncTavilyClient(api_key="k")
    client._client_creator = lambda: httpx2.AsyncClient(  # ty: ignore[invalid-assignment]
        transport=httpx2.MockTransport(handler), base_url=client.base_url
    )
    with pytest.raises(error):
        await client.web_search("q")


async def test_tavily_news_results():
    def handler(request: httpx2.Request) -> httpx2.Response:
        item = {"title": "N", "url": "https://n.example", "content": "C"}
        return httpx2.Response(200, json={"results": [{**item, "published_date": "d"}]})

    client = AsyncTavilyClient(api_key="k")
    client._client_creator = lambda: httpx2.AsyncClient(  # ty: ignore[invalid-assignment]
        transport=httpx2.MockTransport(handler), base_url=client.base_url
    )
    news = await client.news_search("q")
    assert news.results == [
        NewsSearchResult(title="N", url="https://n.example", snippet="C", published="d")
    ]
