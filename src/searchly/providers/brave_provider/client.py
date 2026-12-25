"""Brave Search API client implementing search protocols."""

import asyncio
import os
from typing import TYPE_CHECKING, Any, cast

import anyenv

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
from searchly.exceptions import response_error


if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


# Upper bounds of Brave's `count` per request (its request models reject more).
MAX_WEB_COUNT = 20
MAX_NEWS_COUNT = 50

# ISO 639-1 codes Brave names differently (its `search_lang` values).
_BRAVE_LANGUAGES = {"ja": "jp"}


def _brave_language(language: LanguageCode | None, country: CountryCode | None) -> str | None:
    """Brave's `search_lang` for an ISO 639-1 code (Chinese and Portuguese by country)."""
    match language:
        case "zh":
            return "zh-hant" if country in {"TW", "HK"} else "zh-hans"
        case "pt":
            return "pt-br" if country == "BR" else "pt-pt"
        case None:
            return None
        case _:
            return _BRAVE_LANGUAGES.get(language, language)


def _is_rate_limited(response: anyenv.HttpResponse) -> bool:
    """Whether this is the per-second limit, not the monthly quota (also a 429)."""
    try:
        body = response.json()
    except anyenv.JsonLoadError:
        return False
    error = body.get("error") if isinstance(body, dict) else None
    return isinstance(error, dict) and error.get("code") == "RATE_LIMITED"


def _rate_limit_reset(response: anyenv.HttpResponse) -> int:
    """Seconds until the per-second limit resets: the first number of the header."""
    seconds = response.headers.get("x-ratelimit-reset", "").partition(",")[0].strip()
    return int(seconds) if seconds.isdecimal() else 1


class AsyncBraveSearch(WebSearchProvider, NewsSearchProvider):
    """Async client for Brave Search API."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        retries: int = 0,
        wait_time: int = 2,
    ):
        """Initialize Brave Search client.

        Args:
            api_key: Brave Search API key. Defaults to BRAVE_API_KEY env var.
            retries: Number of retries after connection errors, server errors (5xx) and
                Brave's per-second rate limit. Other errors are raised at once.
            wait_time: Time to wait between retries in seconds. If the rate limit is
                still exceeded after that, the waits get longer.
        """
        try:
            import brave_search_python_client as brave
        except ImportError as e:
            msg = (
                "Could not import brave_search_python_client. "
                'Install it with: pip install "searchly[brave_search_python_client]"'
            )
            raise ImportError(msg) from e

        self.api_key = api_key or os.getenv("BRAVE_API_KEY")
        if not self.api_key:
            msg = "No API key provided. Set BRAVE_API_KEY env var or pass api_key"
            raise ValueError(msg)

        self.client = brave.BraveSearch(api_key=self.api_key)
        self.retries = retries
        self.wait_time = wait_time

    async def _with_retries[T](self, search: Callable[[], Awaitable[T]]) -> T:
        """Await `search()`, again after errors that can go away by themselves.

        The SDK's own `retries` would repeat every error.
        """
        import brave_search_python_client as brave
        import httpx

        attempt = 0
        while True:
            wait = self.wait_time
            try:
                return await search()
            except brave.BraveSearchAPIError as exc:
                if isinstance(exc.__cause__, httpx.HTTPStatusError):
                    cause = exc.__cause__.response
                    response = anyenv.HttpResponse(cause)  # ty: ignore[invalid-argument-type]
                    rate_limited = _is_rate_limited(response)
                    if rate_limited:
                        wait = max(wait, _rate_limit_reset(response) * 2**attempt)
                    server_error = response.status_code >= 500  # noqa: PLR2004
                    if attempt >= self.retries or not (rate_limited or server_error):
                        raise response_error(response) from exc
                elif attempt >= self.retries:
                    raise
            await asyncio.sleep(wait)
            attempt += 1

    async def web_search(
        self,
        query: str,
        *,
        max_results: int = 10,
        country: CountryCode | None = None,
        language: LanguageCode | None = None,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Execute a web search query.

        Args:
            query: Search query string.
            max_results: Maximum number of results to return (Brave returns at most 20).
            country: Country code for regional results (ISO 3166-1 alpha-2).
            language: Language code for results (ISO 639-1).
            **kwargs: Additional Brave-specific options.

        Returns:
            Unified web search response.
        """
        import brave_search_python_client as brave

        kwargs.setdefault("text_decorations", False)
        req = brave.WebSearchRequest(
            q=query,
            count=min(max_results, MAX_WEB_COUNT),
            country=cast("brave.CountryCode | None", country),
            search_lang=_brave_language(language, country),
            **kwargs,
        )
        response = await self._with_retries(lambda: self.client.web(req))

        results = [
            WebSearchResult(
                title=item.title,
                url=str(item.url),
                snippet=item.description or "",
            )
            for item in (response.web.results if response.web else [])
        ]
        return WebSearchResponse(results=results[:max_results])

    async def news_search(
        self,
        query: str,
        *,
        max_results: int = 10,
        country: CountryCode | None = None,
        language: LanguageCode | None = None,
        **kwargs: Any,
    ) -> NewsSearchResponse:
        """Execute a news search query.

        Args:
            query: Search query string.
            max_results: Maximum number of results to return (Brave returns at most 50).
            country: Country code for regional results (ISO 3166-1 alpha-2).
            language: Language code for results (ISO 639-1).
            **kwargs: Additional Brave-specific options.

        Returns:
            Unified news search response.
        """
        import brave_search_python_client as brave

        req = brave.NewsSearchRequest(
            q=query,
            count=min(max_results, MAX_NEWS_COUNT),
            country=cast("brave.CountryCode | None", country),
            search_lang=_brave_language(language, country),
            **kwargs,
        )
        response = await self._with_retries(lambda: self.client.news(req))

        results = [
            NewsSearchResult(
                title=item.title,
                url=str(item.url),
                snippet=item.description,
                source=item.meta_url.hostname if item.meta_url else None,
                published=item.page_age or item.age,
            )
            for item in response.results
        ]
        return NewsSearchResponse(results=results[:max_results])


async def example() -> None:
    """Example usage of AsyncBraveSearch."""
    client = AsyncBraveSearch()

    web_results = await client.web_search("Python programming", max_results=5)
    print(f"Web results: {len(web_results.results)}")

    news_results = await client.news_search("Python programming", max_results=5)
    print(f"News results: {len(news_results.results)}")


if __name__ == "__main__":
    import asyncio

    asyncio.run(example())
