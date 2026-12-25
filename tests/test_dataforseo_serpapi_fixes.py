"""Regression tests for DataForSEO and SerpAPI provider fixes."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import threading
import typing
from typing import Any

import anyenv
import pytest

from searchly import AsyncDataForSEOClient, AsyncSerpAPIClient, NewsSearchResult
from searchly.base import DATAFORSEO_COUNTRY_MAP
from searchly.providers.dataforseo_provider.dataforseo import DeviceType


@pytest.mark.parametrize("method", ["web_search", "news_search"])
async def test_dataforseo_40102_returns_empty_results(monkeypatch: pytest.MonkeyPatch, method: str):
    """DataForSEO task status 40102 (No Search Results) returns empty results (#14)."""

    async def fake_post_json(*_: Any, **__: Any) -> dict[str, Any]:
        return {
            "status_code": 20000,
            "tasks": [
                {"status_code": 40102, "status_message": "No Search Results.", "result": None}
            ],
        }

    monkeypatch.setattr(anyenv.HttpSession, "post_json", fake_post_json)
    client = AsyncDataForSEOClient(login="l", password="p")
    response = await getattr(client, method)("very rare query")
    assert response.results == []


@pytest.mark.parametrize(
    ("country", "expected_lang"),
    [
        (None, "zh-CN"),
        ("CN", "zh-CN"),
        ("US", "zh-CN"),
        ("TW", "zh-TW"),
        ("HK", "zh-TW"),
    ],
)
@pytest.mark.parametrize("method", ["web_search", "news_search"])
async def test_dataforseo_maps_chinese_language(
    monkeypatch: pytest.MonkeyPatch,
    country: str | None,
    expected_lang: str,
    method: str,
):
    """DataForSEO maps language='zh' to zh-CN or zh-TW by country (#16)."""
    sent: list[dict[str, Any]] = []

    async def fake_post_json(_: Any, _url: str, json_data: Any, **__: Any) -> dict[str, Any]:
        sent.append(json_data[0])
        return {"status_code": 20000, "tasks": []}

    monkeypatch.setattr(anyenv.HttpSession, "post_json", fake_post_json)
    client = AsyncDataForSEOClient(login="l", password="p")
    await getattr(client, method)("x", language="zh", country=country)
    assert sent[0]["language_code"] == expected_lang


@pytest.mark.parametrize("method", ["web_search", "news_search"])
async def test_dataforseo_rejects_russia(method: str):
    """DataForSEO raises ValueError for unsupported country RU (#16)."""
    assert "RU" not in DATAFORSEO_COUNTRY_MAP
    client = AsyncDataForSEOClient(login="l", password="p")
    with pytest.raises(ValueError, match="RU"):
        await getattr(client, method)("x", country="RU")


async def test_dataforseo_os_omitted_by_default_and_device_constraints(
    monkeypatch: pytest.MonkeyPatch,
):
    """DataForSEO omits os when None, drops tablet, and restricts news to desktop (#16)."""
    assert typing.get_args(DeviceType) == ("desktop", "mobile")

    sent: list[dict[str, Any]] = []

    async def fake_post_json(_: Any, _url: str, json_data: Any, **__: Any) -> dict[str, Any]:
        sent.append(json_data[0])
        return {"status_code": 20000, "tasks": []}

    monkeypatch.setattr(anyenv.HttpSession, "post_json", fake_post_json)
    client = AsyncDataForSEOClient(login="l", password="p")

    await client.web_search("x", device="mobile")
    await client.web_search("x", device="mobile", os="android")
    await client.news_search("x")
    await client.news_search("x", os="macos")

    assert "os" not in sent[0]
    assert sent[0]["device"] == "mobile"
    assert sent[1]["os"] == "android"
    assert "os" not in sent[2]
    assert sent[3]["os"] == "macos"

    with pytest.raises(ValueError, match="desktop"):
        await client.news_search("x", device="mobile")  # ty: ignore[invalid-argument-type]
    with pytest.raises(ValueError, match=r"windows|macos"):
        await client.news_search("x", os="android")  # ty: ignore[invalid-argument-type]


async def test_dataforseo_news_flattens_top_stories_and_prefers_source(
    monkeypatch: pytest.MonkeyPatch,
):
    """DataForSEO news expands top_stories nested items and prefers source (#18, #29)."""
    items = [
        {
            "type": "top_stories",
            "title": "Container heading",
            "items": [
                {
                    "type": "top_stories_element",
                    "source": "The Verge",
                    "domain": "www.theverge.com",
                    "title": "Article A",
                    "timestamp": "2022-01-12 18:07:51 +00:00",
                    "url": "https://www.theverge.com/1",
                },
                {
                    "type": "top_stories_element",
                    "source": None,
                    "domain": "gizmodo.com",
                    "title": "Article B",
                    "timestamp": "2022-01-12 19:00:00 +00:00",
                    "url": "https://gizmodo.com/2",
                },
            ],
        },
        {"type": "top_stories", "title": "Empty container", "items": None},
        {
            "type": "news_search",
            "domain": "www.eff.org",
            "source": "EFF",
            "title": "VICTORY",
            "url": "https://www.eff.org/x",
            "snippet": "summary",
            "timestamp": "2022-01-12 22:07:51 +00:00",
        },
    ]

    async def fake_post_json(*_: Any, **__: Any) -> dict[str, Any]:
        return {
            "status_code": 20000,
            "tasks": [{"status_code": 20000, "result": [{"items": items}]}],
        }

    monkeypatch.setattr(anyenv.HttpSession, "post_json", fake_post_json)
    client = AsyncDataForSEOClient(login="l", password="p")
    res = await client.news_search("nvidia shield")
    assert res.results == [
        NewsSearchResult(
            title="Article A",
            url="https://www.theverge.com/1",
            snippet="",
            source="The Verge",
            published="2022-01-12 18:07:51 +00:00",
        ),
        NewsSearchResult(
            title="Article B",
            url="https://gizmodo.com/2",
            snippet="",
            source="gizmodo.com",
            published="2022-01-12 19:00:00 +00:00",
        ),
        NewsSearchResult(
            title="VICTORY",
            url="https://www.eff.org/x",
            snippet="summary",
            source="EFF",
            published="2022-01-12 22:07:51 +00:00",
        ),
    ]


@pytest.mark.parametrize("method", ["web_search", "news_search"])
async def test_dataforseo_caps_max_results_at_200_and_forwards_timeout(
    monkeypatch: pytest.MonkeyPatch, method: str
):
    """DataForSEO allows depth up to 200 (#29) and forwards timeout (#33)."""
    calls: list[tuple[dict[str, Any], Any]] = []

    async def fake_post_json(_: Any, _url: str, json_data: Any, **options: Any) -> dict[str, Any]:
        calls.append((json_data[0], options.get("timeout")))
        return {"status_code": 20000, "tasks": []}

    monkeypatch.setattr(anyenv.HttpSession, "post_json", fake_post_json)
    client = AsyncDataForSEOClient(login="l", password="p", timeout=120)
    await getattr(client, method)("x", max_results=150)
    await getattr(client, method)("x", max_results=300)
    assert calls[0] == (calls[0][0], 120)
    assert calls[0][0]["depth"] == 150  # noqa: PLR2004
    assert calls[1][0]["depth"] == 200  # noqa: PLR2004


@pytest.mark.parametrize(
    ("country", "expected_hl"),
    [
        (None, "zh-cn"),
        ("CN", "zh-cn"),
        ("TW", "zh-tw"),
        ("HK", "zh-hk"),
    ],
)
@pytest.mark.parametrize("method", ["web_search", "news_search"])
async def test_serpapi_maps_chinese_language(
    monkeypatch: pytest.MonkeyPatch,
    country: str | None,
    expected_hl: str,
    method: str,
):
    """SerpAPI maps language='zh' to zh-cn / zh-tw / zh-hk (#16)."""
    seen: list[dict[str, Any]] = []

    async def fake_get_json(_: Any, _url: str, **options: Any) -> dict[str, Any]:
        seen.append(options["params"])
        return {}

    monkeypatch.setattr(anyenv.HttpSession, "get_json", fake_get_json)
    client = AsyncSerpAPIClient(api_key="k")
    await getattr(client, method)("x", language="zh", country=country)
    assert seen[0]["hl"] == expected_hl


@pytest.mark.parametrize("method", ["web_search", "news_search"])
async def test_serpapi_safe_false_sends_off(monkeypatch: pytest.MonkeyPatch, method: str):
    """SerpAPI sends safe='off' when safe=False (#30)."""
    seen: list[dict[str, Any]] = []

    async def fake_get_json(_: Any, _url: str, **options: Any) -> dict[str, Any]:
        seen.append(options["params"])
        return {}

    monkeypatch.setattr(anyenv.HttpSession, "get_json", fake_get_json)
    client = AsyncSerpAPIClient(api_key="k")
    await getattr(client, method)("x", safe=True)
    await getattr(client, method)("x", safe=False)
    assert seen[0]["safe"] == "active"
    assert seen[1]["safe"] == "off"


async def test_serpapi_news_prefers_published_at_over_date(monkeypatch: pytest.MonkeyPatch):
    """SerpAPI news_search prefers published_at over relative date (#27)."""

    async def fake_get_json(*_: Any, **__: Any) -> dict[str, Any]:
        return {
            "news_results": [
                {
                    "title": "with published_at",
                    "link": "https://a.example/1",
                    "snippet": "s",
                    "source": "The Verge",
                    "date": "3 days ago",
                    "published_at": "2025-08-15 08:45:22 UTC",
                },
                {
                    "title": "only date",
                    "link": "https://a.example/2",
                    "snippet": "s",
                    "source": "Reuters",
                    "date": "2 hours ago",
                },
            ]
        }

    monkeypatch.setattr(anyenv.HttpSession, "get_json", fake_get_json)
    client = AsyncSerpAPIClient(api_key="k")
    news = await client.news_search("x")
    assert news.results[0].published == "2025-08-15 08:45:22 UTC"
    assert news.results[1].published == "2 hours ago"


async def test_serpapi_redacts_api_key_in_httpx2_logs(caplog: pytest.LogCaptureFixture):
    """SerpAPI redacts api_key query param from httpx2 INFO logs (#19)."""

    class _Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:
            data = json.dumps({"organic_results": []}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        secret = "SUPERSECRET_SERP_KEY_999"
        base = f"http://127.0.0.1:{server.server_port}"
        with caplog.at_level(logging.INFO, logger="httpx2"):
            async with AsyncSerpAPIClient(api_key=secret) as client:
                client.BACKEND = base  # ty: ignore[invalid-assignment]
                await client.web_search("x")
            # Second instantiation must not duplicate the filter.
            AsyncSerpAPIClient(api_key=secret)
        httpx_logs = [r.getMessage() for r in caplog.records if r.name == "httpx2"]
        assert httpx_logs
        for msg in httpx_logs:
            assert secret not in msg
            assert "api_key=***" in msg
        redact_filters = [
            f
            for f in logging.getLogger("httpx2").filters
            if type(f).__name__ == "_RedactApiKeyFilter"
        ]
        assert len(redact_filters) == 1
    finally:
        server.shutdown()
        server.server_close()
