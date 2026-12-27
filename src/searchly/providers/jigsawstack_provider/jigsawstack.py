"""JigsawStack API client implementing search protocols."""

import html
import os
import re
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


SafeSearchSetting = Literal["moderate", "strict", "off"]

_STRONG_TAG_RE = re.compile(r"</?strong>", re.IGNORECASE)


def _clean_snippet(text: str) -> str:
    """Strip highlight `<strong>` tags and decode HTML entities."""
    return html.unescape(_STRONG_TAG_RE.sub("", text))


class AsyncJigsawStackClient(HttpSessionMixin, WebSearchProvider):
    """Async client for JigsawStack API.

    Note: JigsawStack does not support country/language filtering.
    These parameters are accepted for protocol compatibility but are ignored.
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str = "https://api.jigsawstack.com/v1",
    ):
        """Initialize JigsawStack client.

        Args:
            api_key: JigsawStack API key. Defaults to JIGSAWSTACK_API_KEY env var.
            base_url: Base URL for the API.
        """
        self.api_key = api_key or os.getenv("JIGSAWSTACK_API_KEY")
        if not self.api_key:
            msg = "No API key provided. Set JIGSAWSTACK_API_KEY env var or pass api_key"
            raise ValueError(msg)

        self.base_url = base_url
        self.headers = {"Content-Type": "application/json", "x-api-key": self.api_key}

    async def web_search(
        self,
        query: str,
        *,
        max_results: int = 10,
        country: CountryCode | None = None,
        language: LanguageCode | None = None,
        ai_overview: bool = False,
        safe_search: SafeSearchSetting = "moderate",
        spell_check: bool = True,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Execute a web search query.

        Args:
            query: Search query string.
            max_results: Maximum number of results to return.
            country: Ignored (JigsawStack does not support country filtering).
            language: Ignored (JigsawStack does not support language filtering).
            ai_overview: Let JigsawStack generate an overview. It isn't part of the
                response, but costs time and tokens.
            safe_search: Safe search level.
            spell_check: Enable query spell checking.
            **kwargs: Additional JigsawStack-specific options.

        Returns:
            Unified web search response.
        """
        payload: dict[str, Any] = {
            "query": query,
            "ai_overview": ai_overview,
            "safe_search": safe_search,
            "spell_check": spell_check,
            "max_results": max_results,
            **kwargs,
        }

        session = await self._session()
        data = await session.post_json(
            f"{self.base_url}/web/search",
            payload,
            headers=self.headers,
            return_type=dict,
        )

        results = [
            WebSearchResult(
                title=item.get("title") or "",
                url=item.get("url") or "",
                snippet=_clean_snippet(item.get("description") or ""),
            )
            for item in data.get("results") or []
        ]
        return WebSearchResponse(results=results[:max_results])


async def example() -> None:
    """Example usage of AsyncJigsawStackClient."""
    client = AsyncJigsawStackClient()

    results = await client.web_search("What is the capital of France?", max_results=5)
    print(f"Found {len(results.results)} results")
    for result in results.results:
        print(f"  - {result.title}: {result.url}")


if __name__ == "__main__":
    anyenv.run_sync(example())
