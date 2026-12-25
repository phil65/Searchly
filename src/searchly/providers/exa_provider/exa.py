"""Exa API client implementing search protocols."""

import asyncio
import os
from typing import TYPE_CHECKING, Any, Literal, Self, cast

from searchly.base import (
    CountryCode,
    LanguageCode,
    WebSearchProvider,
    WebSearchResponse,
    WebSearchResult,
)


if TYPE_CHECKING:
    from exa_py.api import Category, ContentsOptions


# Exa's `/search` endpoint accepts at most 100 for `numResults`.
MAX_RESULTS = 100

# exa-py's `SearchType` values, plus "keyword" (accepted by earlier API versions).
ExaSearchType = Literal[
    "auto",
    "keyword",
    "neural",
    "deep",
    "deep-lite",
    "deep-reasoning",
    "fast",
    "instant",
    "lite",
]


class AsyncExaClient(WebSearchProvider):
    """Async client for Exa API.

    Note: Exa localizes results by country (sent as `user_location`) but has no
    language filter: `language` is accepted for protocol compatibility and ignored.
    """

    def __init__(self, *, api_key: str | None = None):
        """Initialize Exa client.

        Args:
            api_key: Exa API key. Defaults to EXA_API_KEY env var.
        """
        try:
            from exa_py import AsyncExa
        except ImportError as e:
            msg = 'Could not import exa_py. Install it with: pip install "searchly[exa]"'
            raise ImportError(msg) from e

        self.api_key = api_key or os.getenv("EXA_API_KEY")
        if not self.api_key:
            msg = "No API key provided. Set EXA_API_KEY env var or pass api_key"
            raise ValueError(msg)

        self._async_exa_cls = AsyncExa
        self.client = AsyncExa(api_key=self.api_key)
        self._loop: asyncio.AbstractEventLoop | None = None

    def _new_client(self) -> Any:
        return self._async_exa_cls(api_key=self.api_key, base_url=self.client.base_url)

    def _ensure_client(self) -> Any:
        """Return an `AsyncExa` bound to the running event loop.

        Keeps the initial `self.client` on first use (so callers/tests that customize
        it before the first search are preserved) and creates a new client when used
        from a different event loop.
        """
        loop = asyncio.get_running_loop()
        if self._loop is None:
            self._loop = loop
        elif self._loop is not loop:
            self.client = self._new_client()
            self._loop = loop
        return self.client

    async def aclose(self) -> None:
        """Close the underlying Exa HTTP client connections."""
        loop = self._loop
        self._loop = None
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if loop is None or loop is running:
            await self.client.aclose()
        else:  # its connections went with their loop; `_ensure_client` must not reuse it
            self.client = self._new_client()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def web_search(
        self,
        query: str,
        *,
        max_results: int = 10,
        country: CountryCode | None = None,
        language: LanguageCode | None = None,
        search_type: ExaSearchType = "auto",
        max_characters: int | None = None,
        include_domains: list[str] | None = None,
        exclude_domains: list[str] | None = None,
        start_published_date: str | None = None,
        end_published_date: str | None = None,
        category: str | None = None,
        summary: bool | dict[str, Any] | None = None,
        contents: dict[str, Any] | Literal[False] | None = None,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Execute a web search query.

        Args:
            query: Search query string.
            max_results: Maximum number of results to return (Exa returns at most 100).
            country: Country to localize results for (sent as Exa's `user_location`,
                unless that is passed itself).
            language: Ignored (Exa does not support language filtering).
            search_type: Type of search (Exa recommends "auto", "lite" and "deep";
                "keyword" is no longer in exa-py's list and may be rejected).
            max_characters: Use the page's text up to this length as snippet, instead
                of the highlights.
            include_domains: List of domains to include.
            exclude_domains: List of domains to exclude.
            start_published_date: Only include content after this date (ISO 8601).
            end_published_date: Only include content before this date (ISO 8601).
            category: Category to focus search on.
            summary: Use an AI summary as snippet.
            contents: Exa's own `contents` option instead of highlights, e.g.
                `{"text": True}` for the whole page. The snippet is the first of
                summary, highlights and text that is there; `False` leaves it empty.
            **kwargs: Additional Exa-specific options.

        Returns:
            Unified web search response.
        """
        if contents is not False:
            contents = dict(contents or {})
            if max_characters is not None:
                contents.setdefault("text", {"max_characters": max_characters})
            if summary:
                contents.setdefault("summary", summary)
            elif not contents:
                contents["highlights"] = True

        if country is not None:
            kwargs.setdefault("user_location", country)
        client = self._ensure_client()
        response = await client.search(
            query=query,
            contents=cast("ContentsOptions | Literal[False]", contents),
            num_results=min(max_results, MAX_RESULTS),
            include_domains=include_domains,
            exclude_domains=exclude_domains,
            start_published_date=start_published_date,
            end_published_date=end_published_date,
            type=search_type,
            category=cast("Category | None", category),
            **kwargs,
        )

        results = [
            WebSearchResult(
                title=result.title or "",
                url=result.url,
                snippet=result.summary or " ".join(result.highlights or []) or result.text or "",
            )
            for result in response.results
        ]
        return WebSearchResponse(results=results[:max_results])


async def example() -> None:
    """Example usage of AsyncExaClient."""
    client = AsyncExaClient()

    results = await client.web_search(
        "AI advancements in 2023",
        max_results=5,
        search_type="neural",
    )
    print(f"Found {len(results.results)} results")
    for result in results.results:
        print(f"  - {result.title}: {result.url}")


if __name__ == "__main__":
    import asyncio

    asyncio.run(example())
