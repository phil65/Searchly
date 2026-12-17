"""You.com API client implementing search protocols."""

import os
from typing import Any, Literal

from searchly.base import (
    CountryCode,
    LanguageCode,
    WebSearchProvider,
    WebSearchResponse,
    WebSearchResult,
)
from searchly.http import HttpSessionMixin


SafeSearchLevel = Literal["off", "moderate", "strict"]
FreshnessFilter = Literal["day", "week", "month", "year"]

# You.com POST /v1/search accepts count in 1..100.
MAX_RESULTS = 100


def _you_language(language: LanguageCode, country: CountryCode | None) -> str:
    """Map ISO 639-1 language codes to You.com's uppercase BCP 47 enum."""
    if language == "zh":
        return "ZH-HANT" if country in {"TW", "HK"} else "ZH-HANS"
    if language == "pt":
        return "PT-BR" if country == "BR" else "PT-PT"
    return language.upper()


def _extract_snippet(item: dict[str, Any]) -> str:
    """Extract the best available snippet text from a You.com web result."""
    if description := item.get("description"):
        return str(description)
    if snippets := item.get("snippets"):
        return " ".join(str(s) for s in snippets if s)
    contents = item.get("contents")
    if isinstance(contents, dict) and (highlights := contents.get("highlights")):
        return " ".join(str(h) for h in highlights if h)
    return ""


class AsyncYouClient(HttpSessionMixin, WebSearchProvider):
    """Async client for You.com Web Search API (v1)."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str = "https://ydc-index.io/v1",
    ):
        """Initialize You.com client.

        Args:
            api_key: You.com API key. Defaults to YOU_API_KEY env var.
            base_url: Base URL for the API.
        """
        self.api_key = api_key or os.getenv("YOU_API_KEY")
        if not self.api_key:
            msg = "No API key provided. Set YOU_API_KEY env var or pass api_key"
            raise ValueError(msg)

        self.base_url = base_url.rstrip("/")
        self.headers = {"X-API-Key": self.api_key}

    async def web_search(
        self,
        query: str,
        *,
        max_results: int = 10,
        country: CountryCode | None = None,
        language: LanguageCode | None = None,
        safesearch: SafeSearchLevel = "moderate",
        freshness: FreshnessFilter | str | None = None,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Execute a web search query via ``POST /v1/search``.

        Args:
            query: Search query string.
            max_results: Maximum number of results to return (capped at 100).
            country: Country code for regional results (uppercase ISO 3166-1 alpha-2).
            language: Language code for results (mapped to You.com's BCP 47 enum).
            safesearch: Content moderation level.
            freshness: Filter by recency ("day", "week", "month", "year", or
                ``YYYY-MM-DDtoYYYY-MM-DD``).
            **kwargs: Additional You.com v1 options (e.g. ``extraction``,
                ``knowledge``, ``include_domains``, ``exclude_domains``,
                ``boost_domains``, ``offset``, ``strict_operators``).

        Returns:
            Unified web search response.
        """
        payload: dict[str, Any] = {
            "query": query,
            "count": min(max_results, MAX_RESULTS),
            "safesearch": safesearch,
            **kwargs,
        }

        if country:
            payload.setdefault("country", country)
        if language:
            payload.setdefault("language", _you_language(language, country))
        if freshness:
            payload.setdefault("freshness", freshness)

        url = f"{self.base_url}/search"
        session = await self._session()
        response = await session.post_json(
            url, json_data=payload, headers=self.headers, return_type=dict
        )

        results_obj = response.get("results")
        web_items = results_obj.get("web", []) if isinstance(results_obj, dict) else []
        results = [
            WebSearchResult(
                title=item.get("title") or "",
                url=item.get("url") or "",
                snippet=_extract_snippet(item),
            )
            for item in web_items
            if isinstance(item, dict)
        ]
        return WebSearchResponse(results=results[:max_results])


async def example() -> None:
    """Example usage of AsyncYouClient."""
    client = AsyncYouClient()

    web_results = await client.web_search(
        "Python programming",
        max_results=5,
        country="US",
        freshness="week",
    )
    print(f"Web results: {len(web_results.results)}")
    for result in web_results.results:
        print(f"  - {result.title}: {result.url}")


if __name__ == "__main__":
    import asyncio

    asyncio.run(example())
