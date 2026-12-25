"""Exceptions raised by search providers."""

import anyenv


class SearchProviderError(Exception):
    """Raised when a provider reports an error, also in an otherwise successful response."""


class ProviderResponseError(SearchProviderError, anyenv.ResponseError):
    """Raised when a provider answers with an HTTP error status.

    The text has the explanation the provider sent. `status_code` and `response`
    (headers, body) hold the rest.
    """


class UsageLimitExceededError(ProviderResponseError):
    """Raised when the usage limit is exceeded or the credits are used up."""


class BadRequestError(ProviderResponseError):
    """Raised when the request is invalid."""


class InvalidAPIKeyError(ProviderResponseError):
    """Raised when the provider doesn't accept the API key."""


class MissingAPIKeyError(Exception):
    def __init__(self) -> None:
        super().__init__(
            "No API key provided."
            " Please provide the api_key attribute or set the TAVILY_API_KEY env var."
        )


def _error_text(body: object) -> str | None:
    """The human-readable part of an error body (every API has its own layout)."""
    match body:
        case str():
            return body or None
        case list():
            return "; ".join(text for item in body if (text := _error_text(item))) or None
        case dict():
            keys = ("message", "msg", "detail", "status_message", "error", "code")
            text = next((text for key in keys if (text := _error_text(body.get(key)))), None)
            if text and (details := _error_text(body.get("details"))):
                return f"{text}: {details}"
            return text
    return None


def response_error(response: anyenv.HttpResponse) -> ProviderResponseError:
    """The exception for an error reply, with the explanation in its body."""
    status = response.status_code
    match status:
        case 401:
            cls: type[ProviderResponseError] = InvalidAPIKeyError
        case 402 | 429 | 432 | 433:  # the last two are Tavily's plan limits
            cls = UsageLimitExceededError
        case 400 | 403 | 422:
            cls = BadRequestError
        case _:
            cls = ProviderResponseError
    try:
        text = _error_text(response.json())
    except anyenv.JsonLoadError:  # e.g. the HTML page of a proxy
        text = None
    return cls(f"{text} (HTTP {status})" if text else f"HTTP Error {status}", response)
