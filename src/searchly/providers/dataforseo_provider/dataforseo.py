"""DataForSEO API client implementing search protocols."""

import base64
import os
from typing import Any, Literal

import anyenv

from searchly.base import (
    DATAFORSEO_COUNTRY_MAP,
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


OSType = Literal["windows", "macos", "android", "ios"]
NewsOSType = Literal["windows", "macos"]
DeviceType = Literal["desktop", "mobile"]

OK_STATUS = 20000
NO_RESULTS_STATUS = 40102
MAX_RESULTS = 200


def _dataforseo_language(language: LanguageCode | None, country: CountryCode | None) -> str:
    """Map ISO 639-1 language codes to DataForSEO's supported `language_code` values."""
    if language == "zh":
        return "zh-TW" if country in {"TW", "HK"} else "zh-CN"
    return language or "en"


def _dataforseo_location(country: CountryCode | None) -> int:
    """Resolve an ISO 3166-1 alpha-2 country code to a DataForSEO `location_code`."""
    if country is None:
        return 2840
    if country not in DATAFORSEO_COUNTRY_MAP:
        msg = f"DataForSEO does not support country {country!r}"
        raise ValueError(msg)
    return DATAFORSEO_COUNTRY_MAP[country]


def _check_status(obj: dict[str, Any]) -> None:
    """Raise if a DataForSEO response or task reports an error.

    DataForSEO answers most errors (no credits, invalid field, no access) with HTTP 200 and
    an error `status_code` in the body, with `result: null`.
    """
    code = obj.get("status_code")
    if code is not None and code != OK_STATUS:
        msg = f"DataForSEO error {code}: {obj.get('status_message', '')}"
        raise SearchProviderError(msg)


def _task_items(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the first task's result items, raising on a failed request or task."""
    _check_status(data)
    if not (tasks := data.get("tasks")):
        return []
    if tasks[0].get("status_code") == NO_RESULTS_STATUS:
        return []
    _check_status(tasks[0])
    if not (task_result := tasks[0].get("result")):
        return []
    return task_result[0].get("items") or []


def _news_item_to_result(item: dict[str, Any]) -> NewsSearchResult:
    """Map a DataForSEO news item or `top_stories_element` to a `NewsSearchResult`."""
    return NewsSearchResult(
        title=item.get("title") or "",
        url=item.get("url") or "",
        snippet=item.get("snippet") or "",
        source=item.get("source") or item.get("domain"),
        published=item.get("timestamp"),
    )


class AsyncDataForSEOClient(HttpSessionMixin, WebSearchProvider, NewsSearchProvider):
    """Async client for DataForSEO API."""

    def __init__(
        self,
        *,
        login: str | None = None,
        password: str | None = None,
        base_url: str = "https://api.dataforseo.com/v3",
        timeout: float = 90,
    ):
        """Initialize DataForSEO client.

        Args:
            login: DataForSEO login. Defaults to DATAFORSEO_LOGIN env var.
            password: DataForSEO password. Defaults to DATAFORSEO_PASSWORD env var.
            base_url: Base URL for the API.
            timeout: Request timeout in seconds.
        """
        self.login = login or os.getenv("DATAFORSEO_LOGIN")
        self.password = password or os.getenv("DATAFORSEO_PASSWORD")

        if not self.login or not self.password:
            msg = (
                "No credentials provided. Set DATAFORSEO_LOGIN and "
                "DATAFORSEO_PASSWORD env vars or pass login/password"
            )
            raise ValueError(msg)

        self.base_url = base_url
        self.timeout = timeout
        auth = base64.b64encode(f"{self.login}:{self.password}".encode()).decode()
        self.headers = {"Authorization": f"Basic {auth}", "Content-Type": "application/json"}

    async def web_search(
        self,
        query: str,
        *,
        max_results: int = 10,
        country: CountryCode | None = None,
        language: LanguageCode | None = None,
        device: DeviceType = "desktop",
        os: OSType | None = None,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Execute a web search query.

        Args:
            query: Search query string.
            max_results: Maximum number of results to return (max 200; DataForSEO bills
                per 10 results, so larger values cost more).
            country: Country code for regional results (ISO 3166-1 alpha-2).
            language: Language code for results (ISO 639-1).
            device: Device type for results ("desktop" or "mobile").
            os: Operating system for results. Omitted by default so DataForSEO picks
                an OS matching ``device``.
            **kwargs: Additional DataForSEO-specific options.

        Returns:
            Unified web search response.
        """
        location_code = _dataforseo_location(country)

        endpoint = "/serp/google/organic/live/advanced"
        task: dict[str, Any] = {
            "keyword": query,
            "location_code": location_code,
            "language_code": _dataforseo_language(language, country),
            "device": device,
            "depth": min(max_results, MAX_RESULTS),
            **kwargs,
        }
        if os is not None:
            task["os"] = os

        url = f"{self.base_url}{endpoint}"
        session = await self._session()
        data = await session.post_json(
            url, [task], headers=self.headers, timeout=self.timeout, return_type=dict
        )

        items = _task_items(data)

        results = [
            WebSearchResult(
                title=item.get("title") or "",
                url=item.get("url") or "",
                snippet=item.get("description") or "",
            )
            for item in items
            if item.get("type") in {"organic", "featured_snippet"}
        ]
        return WebSearchResponse(results=results[:max_results])

    async def news_search(
        self,
        query: str,
        *,
        max_results: int = 10,
        country: CountryCode | None = None,
        language: LanguageCode | None = None,
        device: Literal["desktop"] = "desktop",
        os: NewsOSType | None = None,
        **kwargs: Any,
    ) -> NewsSearchResponse:
        """Execute a news search query.

        Args:
            query: Search query string.
            max_results: Maximum number of results to return (max 200; DataForSEO bills
                per 10 results, so larger values cost more).
            country: Country code for regional results (ISO 3166-1 alpha-2).
            language: Language code for results (ISO 639-1).
            device: Device type for results (DataForSEO news supports ``"desktop"`` only).
            os: Operating system for results (``"windows"`` or ``"macos"``). Omitted by
                default so DataForSEO uses its default desktop OS.
            **kwargs: Additional DataForSEO-specific options.

        Returns:
            Unified news search response.
        """
        if device != "desktop":
            msg = f"DataForSEO news search supports only 'desktop' device, got {device!r}"
            raise ValueError(msg)
        if os is not None and os not in {"windows", "macos"}:
            msg = f"DataForSEO news search supports only 'windows' or 'macos' os, got {os!r}"
            raise ValueError(msg)

        location_code = _dataforseo_location(country)

        endpoint = "/serp/google/news/live/advanced"
        task: dict[str, Any] = {
            "keyword": query,
            "location_code": location_code,
            "language_code": _dataforseo_language(language, country),
            "device": device,
            "depth": min(max_results, MAX_RESULTS),
            **kwargs,
        }
        if os is not None:
            task["os"] = os

        url = f"{self.base_url}{endpoint}"
        session = await self._session()
        data = await session.post_json(
            url, [task], headers=self.headers, timeout=self.timeout, return_type=dict
        )

        items = _task_items(data)

        results: list[NewsSearchResult] = []
        for item in items:
            item_type = item.get("type")
            if item_type == "news_search":
                results.append(_news_item_to_result(item))
            elif item_type == "top_stories":
                results.extend(
                    _news_item_to_result(nested)
                    for nested in (item.get("items") or [])
                    if isinstance(nested, dict)
                )
        return NewsSearchResponse(results=results[:max_results])


async def example() -> None:
    """Example usage of AsyncDataForSEOClient."""
    client = AsyncDataForSEOClient()

    web_results = await client.web_search("Python programming", max_results=5)
    print(f"Web results: {len(web_results.results)}")
    for r in web_results.results:
        print(f"  - {r.title}: {r.url}")

    news_results = await client.news_search("Python programming", max_results=5)
    print(f"News results: {len(news_results.results)}")
    for news_result in news_results.results:
        print(f"  - {news_result.title}: {news_result.url}")


if __name__ == "__main__":
    anyenv.run_sync(example())
