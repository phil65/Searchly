"""One HTTP session per provider instance, so its searches reuse a connection."""

from typing import TYPE_CHECKING, Any, Self

import anyenv

from searchly.exceptions import response_error


if TYPE_CHECKING:
    from anyenv.http.base import Method


class _ProviderSession(anyenv.HttpSession):
    """A session that raises error replies as `searchly.exceptions`."""

    async def request(self, method: Method, url: str, **options: Any) -> anyenv.HttpResponse:
        try:
            return await super().request(method, url, **options)
        except anyenv.ResponseError as exc:
            if exc.response is None:
                raise
            raise response_error(exc.response) from exc


class HttpSessionMixin:
    """Gives a provider one `anyenv.HttpSession`, opened on first use.

    A session's client belongs to the event loop it was opened on: on another loop
    (e.g. each `anyenv.run_sync` call) a new one is opened. Close it with `aclose()`
    or use the provider as `async with provider: ...` (else garbage collection
    drops its connections).
    """

    _http_session: anyenv.HttpSession | None = None

    async def _session(self) -> anyenv.HttpSession:
        session = self._http_session
        if session is None or not session.usable_here():
            session = _ProviderSession()
            # Binds it to this loop; doesn't suspend, so concurrent first calls share it.
            await session.__aenter__()
            self._http_session = session
        return session

    async def aclose(self) -> None:
        """Close the HTTP session (its connections)."""
        session, self._http_session = self._http_session, None
        if session is not None and session.usable_here():
            await session.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()
