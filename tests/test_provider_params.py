"""The request parameters providers send, checked against fakes (no network, no API keys).

The fakes follow the real SDK / REST signatures: they record what a provider sends.
"""

from typing import Any

import anyenv
import pytest


@pytest.fixture
def posted(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Payloads sent through `anyenv.HttpSession.post_json` (the reply is an empty result)."""
    payloads: list[Any] = []

    async def fake_post_json(self: Any, url: str, json_data: Any, **_: Any) -> dict[str, Any]:
        payloads.append(json_data)
        return {"results": [], "data": {}}

    monkeypatch.setattr(anyenv.HttpSession, "post_json", fake_post_json)
    return payloads


@pytest.mark.parametrize(
    ("language", "country", "expected"),
    [
        ("ja", None, "jp"),
        ("zh", None, "zh-hans"),
        ("zh", "TW", "zh-hant"),
        ("zh", "HK", "zh-hant"),
        ("pt", None, "pt-pt"),
        ("pt", "BR", "pt-br"),
        ("de", "DE", "de"),
    ],
)
async def test_brave_sends_its_own_language_codes(
    monkeypatch: pytest.MonkeyPatch, language: str, country: str | None, expected: str
):
    """Brave names some languages differently from ISO 639-1 (`jp`, `zh-hans`, `pt-br`)."""
    pytest.importorskip("brave_search_python_client")
    from searchly.providers.brave_provider.client import AsyncBraveSearch

    client = AsyncBraveSearch(api_key="test")
    seen: list[str] = []

    class _Web:
        web = None

    class _News:
        results = ()

    async def fake_web(req: Any, **_: Any) -> _Web:
        seen.append(req.search_lang)
        return _Web()

    async def fake_news(req: Any, **_: Any) -> _News:
        seen.append(req.search_lang)
        return _News()

    monkeypatch.setattr(client.client, "web", fake_web)
    monkeypatch.setattr(client.client, "news", fake_news)
    await client.web_search("x", language=language, country=country)  # ty: ignore[invalid-argument-type]
    await client.news_search("x", language=language, country=country)  # ty: ignore[invalid-argument-type]
    assert seen == [expected, expected]


async def test_exa_maps_country_to_user_location(monkeypatch: pytest.MonkeyPatch):
    """Exa localizes results by `user_location` (an ISO 3166-1 alpha-2 code)."""
    pytest.importorskip("exa_py")
    from searchly.providers.exa_provider.exa import AsyncExaClient

    client = AsyncExaClient(api_key="test")
    calls: list[dict[str, Any]] = []

    class _Response:
        results = ()

    async def fake_search(query: str, **kwargs: Any) -> _Response:
        calls.append(kwargs)
        return _Response()

    monkeypatch.setattr(client.client, "search", fake_search)
    await client.web_search("x", country="DE")
    await client.web_search("x")
    await client.web_search("x", country="DE", user_location={"country": "FR"})
    assert calls[0]["user_location"] == "DE"
    assert "user_location" not in calls[1]
    assert calls[2]["user_location"] == {"country": "FR"}


async def test_tavily_request_body(posted: list[Any]):
    """Tavily caps max_results at 20, maps country/language/dates, omits days and nulls."""
    from searchly.providers.tavily_provider.client import AsyncTavilyClient

    client = AsyncTavilyClient(api_key="test")
    await client.web_search("x", max_results=30, country="GB", language="de", time_range="week")
    await client.news_search(
        "x",
        max_results=5,
        country="GB",
        language="de",
        start_date="2026-12-01",
        end_date="2026-12-10",
    )
    await client.web_search("x", country="HK")  # not in Tavily's country list
    web, news, hk = posted
    assert web["max_results"] == 20  # noqa: PLR2004
    assert web["country"] == "united kingdom"
    assert web["language"] == "de"
    assert web["time_range"] == "week"
    assert "days" not in web
    assert news["topic"] == "news"
    assert news["max_results"] == 5  # noqa: PLR2004
    assert "country" not in news
    assert news["language"] == "de"
    assert news["start_date"] == "2026-12-01"
    assert news["end_date"] == "2026-12-10"
    assert "days" not in news
    assert "country" not in hk
    assert None not in web.values()
    assert None not in hk.values()


async def test_kagi_v1_request_body(posted: list[Any]):
    """Kagi v1 posts JSON with workflow, capped limit, and filters.region."""
    from searchly.providers.kagi_provider.client import AsyncKagiClient

    client = AsyncKagiClient(api_key="test")
    await client.web_search("x", max_results=2000, country="DE")
    await client.news_search("x", max_results=5, country="US", filters={"safe_search": False})
    await client.web_search("x", country="DE", filters={"region": "FR"})
    web, news, override = posted
    assert web == {
        "query": "x",
        "workflow": "search",
        "limit": 1024,
        "filters": {"region": "DE"},
    }
    assert news == {
        "query": "x",
        "workflow": "news",
        "limit": 5,
        "filters": {"safe_search": False, "region": "US"},
    }
    assert override["filters"] == {"region": "FR"}


@pytest.mark.parametrize(
    ("language", "country", "expected"),
    [
        ("zh", None, "ZH-HANS"),
        ("zh", "TW", "ZH-HANT"),
        ("zh", "HK", "ZH-HANT"),
        ("pt", None, "PT-PT"),
        ("pt", "BR", "PT-BR"),
        ("de", "DE", "DE"),
    ],
)
async def test_you_v1_request_body_and_language(
    posted: list[Any], language: str, country: str | None, expected: str
):
    """You.com v1 posts JSON, caps count at 100, and maps BCP 47 language codes."""
    from searchly.providers.you_provider.you import AsyncYouClient

    client = AsyncYouClient(api_key="test")
    await client.web_search("x", max_results=150, language=language, country=country)  # ty: ignore[invalid-argument-type]
    assert posted[0]["count"] == 100  # noqa: PLR2004
    assert posted[0]["language"] == expected


async def test_linkup_sends_max_results(posted: list[Any]):
    """LinkUp takes `maxResults` (1-20)."""
    from searchly.providers.linkup_provider.client import AsyncLinkUpClient

    client = AsyncLinkUpClient(api_key="test")
    await client.web_search("x", max_results=5)
    await client.web_search("x", max_results=50)
    await client.web_search("x", maxResults=3)
    assert [p["maxResults"] for p in posted] == [5, 20, 3]


async def test_search1_caps_max_results(posted: list[Any]):
    """Search1API rejects `max_results` above 50."""
    from searchly.providers.search1_provider.client import AsyncSearch1API

    client = AsyncSearch1API(api_key="test")
    await client.web_search("x", max_results=5)
    await client.web_search("x", max_results=80)
    assert [p["max_results"] for p in posted] == [5, 50]


async def test_jigsawstack_sends_max_results(posted: list[Any]):
    """JigsawStack's web search takes `max_results`."""
    from searchly.providers.jigsawstack_provider.jigsawstack import AsyncJigsawStackClient

    client = AsyncJigsawStackClient(api_key="test")
    await client.web_search("x", max_results=7)
    assert posted[0]["max_results"] == 7  # noqa: PLR2004


async def test_jigsawstack_maps_country_to_country_code(posted: list[Any]):
    """JigsawStack maps `country` to ISO 3166-1 alpha-3 `country_code` (#28)."""
    import typing

    from searchly.base import CountryCode
    from searchly.providers.jigsawstack_provider.jigsawstack import (
        JIGSAWSTACK_COUNTRIES,
        AsyncJigsawStackClient,
    )

    assert set(JIGSAWSTACK_COUNTRIES) == set(typing.get_args(CountryCode))

    client = AsyncJigsawStackClient(api_key="test")
    await client.web_search("x", country="FR")
    await client.web_search("x")
    await client.web_search("x", country="FR", country_code="BEN")
    assert posted[0]["country_code"] == "FRA"
    assert "country_code" not in posted[1]
    assert posted[2]["country_code"] == "BEN"
