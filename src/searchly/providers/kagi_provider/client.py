"""Kagi API client implementing search protocols."""

import html
import os
from typing import Any, Literal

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
from searchly.exceptions import SearchProviderError
from searchly.http import HttpSessionMixin


SummaryType = Literal["summary", "takeaway"]
SummaryEngine = Literal["cecil", "agnes", "muriel"]

# Kagi Search API v1 accepts limit in 1..1024.
MAX_RESULTS = 1024


def _plain(text: str | None) -> str:
    """Kagi's titles and snippets are HTML-escaped."""
    return html.unescape(text or "")


class AsyncKagiClient(HttpSessionMixin, WebSearchProvider, NewsSearchProvider):
    """Async client for Kagi Search API (v1) and Universal Summarizer (v0).

    Note: Kagi Search API requires API billing to be set up at
    https://kagi.com/settings/billing_api
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str = "https://kagi.com/api/v1",
        summarizer_base_url: str = "https://kagi.com/api/v0",
    ):
        """Initialize Kagi client.

        Args:
            api_key: Kagi API key. Defaults to KAGI_API_KEY env var.
            base_url: Base URL for the Search API (v1).
            summarizer_base_url: Base URL for the legacy Universal Summarizer API (v0).
        """
        self.api_key = api_key or os.getenv("KAGI_API_KEY")
        if not self.api_key:
            msg = "No API key provided. Set KAGI_API_KEY env var or pass api_key"
            raise ValueError(msg)

        self.base_url = base_url.rstrip("/")
        self.summarizer_base_url = summarizer_base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {self.api_key}"}
        self._summarizer_headers = {"Authorization": f"Bot {self.api_key}"}

    async def _search(
        self,
        query: str,
        *,
        workflow: Literal["search", "news"],
        max_results: int,
        country: CountryCode | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "query": query,
            "workflow": workflow,
            "limit": min(max_results, MAX_RESULTS),
            **kwargs,
        }
        if country:
            existing_filters = payload.get("filters")
            merged_filters = dict(existing_filters) if isinstance(existing_filters, dict) else {}
            merged_filters.setdefault("region", country)
            payload["filters"] = merged_filters

        url = f"{self.base_url}/search"
        session = await self._session()
        return await session.post_json(
            url, json_data=payload, headers=self.headers, return_type=dict
        )

    async def web_search(
        self,
        query: str,
        *,
        max_results: int = 10,
        country: CountryCode | None = None,
        language: LanguageCode | None = None,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Execute a web search query via Kagi Search API v1.

        Args:
            query: Search query string.
            max_results: Maximum number of results to return (capped at 1024).
            country: Country code for regional filtering (sent as ``filters.region``).
            language: Ignored (Kagi Search API v1 has no language parameter).
            **kwargs: Additional Kagi v1 options (e.g. ``filters``, ``lens``,
                ``lens_id``, ``page``, ``timeout``, ``extract``, ``personalizations``).

        Returns:
            Unified web search response.
        """
        _ = language
        response = await self._search(
            query,
            workflow="search",
            max_results=max_results,
            country=country,
            **kwargs,
        )

        data = response.get("data")
        items = (data.get("search") or []) if isinstance(data, dict) else []
        # `extract` replaces snippets by the pages' Markdown, where `&lt;` has to stay.
        plain_snippet = str if kwargs.get("extract") else _plain
        results = [
            WebSearchResult(
                title=_plain(item.get("title")),
                url=item.get("url") or "",
                snippet=plain_snippet(item.get("snippet") or ""),
            )
            for item in items
            if isinstance(item, dict) and item.get("url")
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
        """Execute a news search query via Kagi Search API v1 (``workflow="news"``).

        Args:
            query: Search query string.
            max_results: Maximum number of results to return (capped at 1024).
            country: Country code for regional filtering (sent as ``filters.region``).
            language: Ignored (Kagi Search API v1 has no language parameter).
            **kwargs: Additional Kagi v1 options.

        Returns:
            Unified news search response.
        """
        _ = language
        response = await self._search(
            query,
            workflow="news",
            max_results=max_results,
            country=country,
            **kwargs,
        )

        data = response.get("data")
        items = (data.get("news") or []) if isinstance(data, dict) else []
        results: list[NewsSearchResult] = []
        for item in items:
            if not isinstance(item, dict) or not item.get("url"):
                continue
            props = item.get("props")
            source = None
            if isinstance(props, dict):
                raw_source = props.get("source") or props.get("group_id")
                source = str(raw_source) if raw_source else None
            results.append(
                NewsSearchResult(
                    title=_plain(item.get("title")),
                    url=item.get("url") or "",
                    snippet=_plain(item.get("snippet")),
                    source=source,
                    published=item.get("time"),
                )
            )
        return NewsSearchResponse(results=results[:max_results])

    async def summarize(
        self,
        url: str | None = None,
        text: str | None = None,
        *,
        engine: SummaryEngine = "cecil",
        summary_type: SummaryType = "summary",
        target_language: str | None = None,
        cache: bool = True,
    ) -> str:
        """Get an AI-generated summary using the Kagi Universal Summarizer (v0).

        Args:
            url: URL to summarize. Exclusive with text.
            text: Text to summarize. Exclusive with url.
            engine: Summarization engine (cecil, agnes, or muriel).
            summary_type: Type of summary (summary or takeaway).
            target_language: Target language code for translation (e.g., "EN", "DE").
            cache: Whether to allow cached requests/responses.

        Returns:
            Generated summary text.

        Raises:
            ValueError: If neither url nor text is provided, or both are provided.
            SearchProviderError: If the API response contains no summary data.
        """
        if url and text:
            msg = "Provide either url or text, not both"
            raise ValueError(msg)
        if not url and not text:
            msg = "Either url or text must be provided"
            raise ValueError(msg)

        payload: dict[str, Any] = {
            "engine": engine,
            "summary_type": summary_type,
            "cache": cache,
        }

        if url:
            payload["url"] = url
        if text:
            payload["text"] = text
        if target_language:
            payload["target_language"] = target_language

        endpoint = f"{self.summarizer_base_url}/summarize"
        session = await self._session()
        data = await session.post_json(
            endpoint,
            json_data=payload,
            headers=self._summarizer_headers,
            return_type=dict,
        )
        result_data = data.get("data")
        if not isinstance(result_data, dict):
            errors = data.get("error")
            if isinstance(errors, list) and errors:
                detail = "; ".join(
                    str(err.get("msg", err)) if isinstance(err, dict) else str(err)
                    for err in errors
                )
            elif errors:
                detail = str(errors)
            else:
                detail = "empty response data"
            msg = f"Kagi summarizer error: {detail}"
            raise SearchProviderError(msg)
        return result_data.get("output") or ""


async def example() -> None:
    """Example usage of AsyncKagiClient."""
    client = AsyncKagiClient()

    # Web search
    web_results = await client.web_search("Python programming", max_results=5)
    print(f"Web results: {len(web_results.results)}")
    for result in web_results.results:
        print(f"  - {result.title}: {result.url}")

    # News search
    news_results = await client.news_search("Python programming", max_results=5)
    print(f"News results: {len(news_results.results)}")

    # Summarization
    summary = await client.summarize(
        url="https://python.org",
        engine="cecil",
        summary_type="takeaway",
    )
    print(f"Summary: {summary}")


if __name__ == "__main__":
    import asyncio

    asyncio.run(example())
