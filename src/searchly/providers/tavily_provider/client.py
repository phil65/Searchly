"""Tavily API client implementing search protocols."""

# httpx2 (~20 ms, the bulk of importing searchly's providers) is first needed by a
# search; PEP 810 (Python 3.15+) defers it until then, earlier versions ignore this.
__lazy_modules__ = ["httpx2"]

from collections.abc import Sequence  # noqa: TC003
import contextlib
import os
from typing import Any, Literal

import anyenv
import httpx2

from searchly.base import (
    CountryCode,
    LanguageCode,
    NewsSearchProvider,
    NewsSearchResponse,
    NewsSearchResult,
    WebSearchProvider,
    WebSearchResponse,
    WebSearchResult,
)
from searchly.exceptions import InvalidAPIKeyError, MissingAPIKeyError, UsageLimitExceededError


SearchDepth = Literal["basic", "advanced", "fast", "ultra-fast"]

# Tavily rejects `max_results` above 20.
MAX_RESULTS = 20

# Tavily's `country` values (lowercase English names) for our country codes; Hong Kong
# is not in its list. Tavily applies `country` to the general topic only.
TAVILY_COUNTRIES: dict[str, str] = {
    "AR": "argentina",
    "AU": "australia",
    "AT": "austria",
    "BE": "belgium",
    "BR": "brazil",
    "CA": "canada",
    "CL": "chile",
    "CN": "china",
    "DK": "denmark",
    "FI": "finland",
    "FR": "france",
    "DE": "germany",
    "IN": "india",
    "ID": "indonesia",
    "IT": "italy",
    "JP": "japan",
    "KR": "south korea",
    "MY": "malaysia",
    "MX": "mexico",
    "NL": "netherlands",
    "NZ": "new zealand",
    "NO": "norway",
    "PH": "philippines",
    "PL": "poland",
    "PT": "portugal",
    "RU": "russia",
    "SA": "saudi arabia",
    "ZA": "south africa",
    "ES": "spain",
    "SE": "sweden",
    "CH": "switzerland",
    "TW": "taiwan",
    "TR": "turkey",
    "GB": "united kingdom",
    "US": "united states",
}


class AsyncTavilyClient(WebSearchProvider, NewsSearchProvider):
    """Async client for Tavily API.

    Note: Tavily boosts (doesn't filter) results by country (web search only) and
    language. News search is implemented via the topic="news" parameter.
    """

    def __init__(self, *, api_key: str | None = None):
        """Initialize Tavily client.

        Args:
            api_key: Tavily API key. Defaults to TAVILY_API_KEY env var.
        """
        api_key = api_key or os.getenv("TAVILY_API_KEY")
        if not api_key:
            raise MissingAPIKeyError

        self.api_key = api_key
        self.headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
        self.base_url = "https://api.tavily.com"
        self.timeout = 180

    def _client_creator(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(
            headers=self.headers, base_url=self.base_url, timeout=self.timeout
        )

    async def _search(
        self,
        query: str,
        *,
        search_depth: SearchDepth = "basic",
        topic: str = "general",
        days: int = 3,
        max_results: int = 10,
        include_domains: Sequence[str] | None = None,
        exclude_domains: Sequence[str] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Internal search method to send the request to the API."""
        data: dict[str, Any] = {
            "query": query,
            "search_depth": search_depth,
            "topic": topic,
            "days": days,
            "max_results": min(max_results, MAX_RESULTS),
            "include_domains": include_domains,
            "exclude_domains": exclude_domains,
            "include_answer": False,
            "include_raw_content": False,
            "include_images": False,
            **kwargs,
        }
        # Like Tavily's SDK: unset options are left out, not sent as null.
        data = {key: value for key, value in data.items() if value is not None}

        async with self._client_creator() as client:
            response = await client.post("/search", content=anyenv.dump_json(data))

        if response.status_code == 200:  # noqa: PLR2004
            return response.json()
        if response.status_code == 429:  # noqa: PLR2004
            detail = "Too many requests."
            with contextlib.suppress(Exception):
                detail = response.json()["detail"]["error"]
            raise UsageLimitExceededError(detail)
        if response.status_code == 401:  # noqa: PLR2004
            raise InvalidAPIKeyError
        response.raise_for_status()
        return response.json()

    async def web_search(
        self,
        query: str,
        *,
        max_results: int = 10,
        country: CountryCode | None = None,
        language: LanguageCode | None = None,
        search_depth: SearchDepth = "basic",
        days: int = 3,
        include_domains: Sequence[str] | None = None,
        exclude_domains: Sequence[str] | None = None,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Execute a web search query.

        Args:
            query: Search query string.
            max_results: Maximum number of results to return (Tavily returns at most 20).
            country: Country whose results are boosted (Hong Kong is not supported).
            language: Language whose results are boosted.
            search_depth: Search depth ("basic", "advanced", "fast", "ultra-fast").
            days: Number of days back to search.
            include_domains: List of domains to include.
            exclude_domains: List of domains to exclude.
            **kwargs: Additional Tavily-specific options.

        Returns:
            Unified web search response.
        """
        response = await self._search(
            query,
            search_depth=search_depth,
            topic="general",
            days=days,
            max_results=max_results,
            include_domains=include_domains,
            exclude_domains=exclude_domains,
            country=TAVILY_COUNTRIES.get(country) if country else None,
            language=language,
            **kwargs,
        )

        results = [
            WebSearchResult(
                title=item.get("title", ""),
                url=item.get("url", ""),
                snippet=item.get("content", ""),
            )
            for item in response.get("results", [])
        ]
        return WebSearchResponse(results=results[:max_results])

    async def news_search(
        self,
        query: str,
        *,
        max_results: int = 10,
        country: CountryCode | None = None,
        language: LanguageCode | None = None,
        search_depth: SearchDepth = "basic",
        days: int = 3,
        include_domains: Sequence[str] | None = None,
        exclude_domains: Sequence[str] | None = None,
        **kwargs: Any,
    ) -> NewsSearchResponse:
        """Execute a news search query.

        Args:
            query: Search query string.
            max_results: Maximum number of results to return (Tavily returns at most 20).
            country: Ignored (Tavily applies its country boost to web search only).
            language: Language whose results are boosted.
            search_depth: Search depth ("basic", "advanced", "fast", "ultra-fast").
            days: Number of days back to search.
            include_domains: List of domains to include.
            exclude_domains: List of domains to exclude.
            **kwargs: Additional Tavily-specific options.

        Returns:
            Unified news search response.
        """
        response = await self._search(
            query,
            search_depth=search_depth,
            topic="news",
            days=days,
            max_results=max_results,
            include_domains=include_domains,
            exclude_domains=exclude_domains,
            language=language,
            **kwargs,
        )

        results = [
            NewsSearchResult(
                title=item.get("title", ""),
                url=item.get("url", ""),
                snippet=item.get("content", ""),
                published=item.get("published_date"),
            )
            for item in response.get("results", [])
        ]
        return NewsSearchResponse(results=results[:max_results])


async def example() -> None:
    """Example usage of AsyncTavilyClient."""
    client = AsyncTavilyClient()

    web_results = await client.web_search("Python programming", max_results=5)
    print(f"Web results: {len(web_results.results)}")
    for result in web_results.results:
        print(f"  - {result.title}: {result.url}")

    news_results = await client.news_search("Python programming", max_results=5)
    print(f"News results: {len(news_results.results)}")


if __name__ == "__main__":
    import asyncio

    asyncio.run(example())
