"""SerpAPI client implementing search protocols."""

import logging
import os
import re
from typing import TYPE_CHECKING, Any, Literal

from searchly.base import (
    NewsSearchProvider,
    NewsSearchResponse,
    NewsSearchResult,
    WebSearchProvider,
    WebSearchResponse,
    WebSearchResult,
)
from searchly.http import HttpSessionMixin


if TYPE_CHECKING:
    from searchly.base import CountryCode, LanguageCode


TimePeriod = Literal["d", "w", "m", "y"]

_API_KEY_PARAM_RE = re.compile(r"([?&]api_key=)[^&\s\"']*")


class _RedactApiKeyFilter(logging.Filter):
    """Mask `api_key=...` query parameters in `httpx2` request logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str) and "api_key=" in record.msg:
            record.msg = _API_KEY_PARAM_RE.sub(r"\1***", record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(
                _API_KEY_PARAM_RE.sub(r"\1***", str(arg))
                if not isinstance(arg, int | float) and "api_key=" in str(arg)
                else arg
                for arg in record.args
            )
        elif isinstance(record.args, dict):
            record.args = {
                k: (
                    _API_KEY_PARAM_RE.sub(r"\1***", str(v))
                    if not isinstance(v, int | float) and "api_key=" in str(v)
                    else v
                )
                for k, v in record.args.items()
            }
        return True


def _install_httpx2_log_filter() -> None:
    """Attach `_RedactApiKeyFilter` to the `httpx2` logger once."""
    logger = logging.getLogger("httpx2")
    if not any(isinstance(f, _RedactApiKeyFilter) for f in logger.filters):
        logger.addFilter(_RedactApiKeyFilter())


def _serpapi_language(language: LanguageCode, country: CountryCode | None) -> str:
    """Map ISO 639-1 language codes to SerpAPI's supported Google `hl` values."""
    if language == "zh":
        if country == "TW":
            return "zh-tw"
        if country == "HK":
            return "zh-hk"
        return "zh-cn"
    return language.lower()


class AsyncSerpAPIClient(HttpSessionMixin, WebSearchProvider, NewsSearchProvider):
    """Async client for SerpAPI."""

    BACKEND = "https://serpapi.com"

    def __init__(self, *, api_key: str | None = None):
        """Initialize SerpAPI client.

        Args:
            api_key: SerpAPI key. Defaults to SERPAPI_KEY env var.
        """
        self.api_key = api_key or os.getenv("SERPAPI_KEY")
        if not self.api_key:
            msg = "No API key provided. Set SERPAPI_KEY env var or pass api_key"
            raise ValueError(msg)
        _install_httpx2_log_filter()

    async def web_search(
        self,
        query: str,
        *,
        max_results: int = 10,
        country: CountryCode | None = None,
        language: LanguageCode | None = None,
        location: str | None = None,
        safe: bool = True,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Execute a web search query.

        Args:
            query: Search query string.
            max_results: Maximum number of results to return. Google dropped the
                ``num`` parameter, so a single request returns at most ~10 results;
                pass ``start`` in ``**kwargs`` to request subsequent pages.
            country: Country code for regional results (converted to lowercase).
            language: Language code for results (converted to lowercase).
            location: Location string (e.g. "Austin, Texas").
            safe: Enable safe search (``"active"`` when True, ``"off"`` when False).
            **kwargs: Additional SerpAPI-specific options.

        Returns:
            Unified web search response.
        """
        params: dict[str, Any] = {
            "q": query,
            "engine": "google",
            "api_key": self.api_key,
            "output": "json",
            "source": "python",
            **kwargs,
        }

        if country:
            params["gl"] = country.lower()
        if language:
            params["hl"] = _serpapi_language(language, country)
        if location:
            params["location"] = location
        params["safe"] = "active" if safe else "off"

        session = await self._session()
        response = await session.get_json(f"{self.BACKEND}/search", params=params, return_type=dict)

        results = [
            WebSearchResult(
                title=item.get("title") or "",
                url=item.get("link") or "",
                snippet=item.get("snippet") or "",
            )
            for item in response.get("organic_results") or []
        ]
        return WebSearchResponse(results=results[:max_results])

    async def news_search(
        self,
        query: str,
        *,
        max_results: int = 10,
        country: CountryCode | None = None,
        language: LanguageCode | None = None,
        location: str | None = None,
        safe: bool = True,
        time_period: TimePeriod | None = None,
        **kwargs: Any,
    ) -> NewsSearchResponse:
        """Execute a news search query.

        Args:
            query: Search query string.
            max_results: Maximum number of results to return. Google dropped the
                ``num`` parameter, so a single request returns at most ~10 results;
                pass ``start`` in ``**kwargs`` to request subsequent pages.
            country: Country code for regional results (converted to lowercase).
            language: Language code for results (converted to lowercase).
            location: Location string (e.g. "Austin, Texas").
            safe: Enable safe search (``"active"`` when True, ``"off"`` when False).
            time_period: Time period filter ("d"=day, "w"=week, "m"=month, "y"=year).
            **kwargs: Additional SerpAPI-specific options.

        Returns:
            Unified news search response.
        """
        params: dict[str, Any] = {
            "q": query,
            "tbm": "nws",
            "engine": "google",
            "api_key": self.api_key,
            "output": "json",
            "source": "python",
            **kwargs,
        }

        if country:
            params["gl"] = country.lower()
        if language:
            params["hl"] = _serpapi_language(language, country)
        if location:
            params["location"] = location
        params["safe"] = "active" if safe else "off"
        if time_period:
            params["tbs"] = f"qdr:{time_period}"

        session = await self._session()
        response = await session.get_json(f"{self.BACKEND}/search", params=params, return_type=dict)

        # Google shows some articles in a "Top News" block above the others.
        items = response.get("top_news") or []
        links = {item.get("link") for item in items}
        items += [x for x in response.get("news_results") or [] if x.get("link") not in links]
        results = [
            NewsSearchResult(
                title=item.get("title") or "",
                url=item.get("link") or "",
                snippet=item.get("snippet") or "",
                source=item.get("source"),
                published=item.get("published_at") or item.get("date"),
            )
            for item in items
        ]
        return NewsSearchResponse(results=results[:max_results])


async def example() -> None:
    """Example usage of AsyncSerpAPIClient."""
    client = AsyncSerpAPIClient()

    web_results = await client.web_search("Python programming", max_results=5, language="en")
    print(f"Web results: {len(web_results.results)}")
    for result in web_results.results:
        print(f"  - {result.title}: {result.url}")

    news_results = await client.news_search("Python programming", max_results=5, time_period="d")
    print(f"News results: {len(news_results.results)}")


if __name__ == "__main__":
    import asyncio

    asyncio.run(example())
