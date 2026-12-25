"""LinkUp API client implementing search protocols."""

import os
from typing import Any, Literal

import anyenv

from searchly.base import (
    CountryCode,
    LanguageCode,
    WebSearchProvider,
    WebSearchResponse,
    WebSearchResult,
)
from searchly.http import HttpSessionMixin


OutputType = Literal["sourcedAnswer", "searchResults", "structured"]
SearchDepth = Literal["flash", "fast", "standard", "deep"]

# LinkUp takes `maxResults` from 1 to 20.
MAX_RESULTS = 20


class AsyncLinkUpClient(HttpSessionMixin, WebSearchProvider):
    """Async client for LinkUp API.

    Note: LinkUp does not support country/language filtering.
    These parameters are accepted for protocol compatibility but are ignored.
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str = "https://api.linkup.so/v1",
        timeout: float = 60,
    ):
        """Initialize LinkUp client.

        Args:
            api_key: LinkUp API key. Defaults to LINKUP_API_KEY env var.
            base_url: Base URL for the API.
            timeout: Request timeout in seconds.
        """
        self.api_key = api_key or os.getenv("LINKUP_API_KEY")
        if not self.api_key:
            msg = "No API key provided. Set LINKUP_API_KEY env var or pass api_key"
            raise ValueError(msg)

        self.base_url = base_url
        self.timeout = timeout
        self.headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    async def web_search(
        self,
        query: str,
        *,
        max_results: int = 10,
        country: CountryCode | None = None,
        language: LanguageCode | None = None,
        depth: SearchDepth = "standard",
        output_type: OutputType = "searchResults",
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Execute a web search query.

        Args:
            query: Search query string.
            max_results: Maximum number of results to return (LinkUp returns at most 20).
            country: Ignored (LinkUp does not support country filtering).
            language: Ignored (LinkUp does not support language filtering).
            depth: Search depth, from "flash" (fastest) over "fast" and "standard" to "deep"
                (most thorough).
            output_type: Type of output format.
            **kwargs: Additional LinkUp-specific options.

        Returns:
            Unified web search response.
        """
        payload: dict[str, Any] = {
            "q": query,
            "depth": depth,
            "outputType": output_type,
            "maxResults": min(max_results, MAX_RESULTS),
            **kwargs,
        }
        session = await self._session()
        data = await session.post_json(
            f"{self.base_url}/search",
            json_data=payload,
            headers=self.headers,
            timeout=self.timeout,
            return_type=dict,
        )
        results = [
            WebSearchResult(
                title=item.get("name", ""),
                url=item.get("url", ""),
                snippet=item.get("content", "") if item.get("content") else "",
            )
            for item in data.get("results", [])
            if item.get("url")
        ]
        return WebSearchResponse(results=results[:max_results])


async def example() -> None:
    """Example usage of AsyncLinkUpClient."""
    client = AsyncLinkUpClient()

    results = await client.web_search(
        "What is Microsoft's 2024 revenue?",
        depth="deep",
    )
    print(f"Found {len(results.results)} results")
    for result in results.results:
        print(f"  - {result.title}: {result.url}")


if __name__ == "__main__":
    anyenv.run_sync(example())
