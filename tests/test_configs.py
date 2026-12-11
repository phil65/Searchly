"""`searchly_config`: config classes build their providers, look-up by name."""

import typing

from pydantic import TypeAdapter
import pytest

from searchly import (
    NewsSearchProvider,
    NewsSearchProviderConfig,
    WebSearchProvider,
    WebSearchProviderConfig,
    WebSearchProviderName,
    get_config_class,
)


OPTIONAL_SDKS = {"brave": "brave_search_python_client", "exa": "exa_py"}
NEWS = set(typing.get_args(NewsSearchProviderConfig.__origin__))  # ty: ignore[unresolved-attribute]


@pytest.mark.parametrize("name", typing.get_args(WebSearchProviderName))
def test_config_builds_its_provider(name: str):
    if sdk := OPTIONAL_SDKS.get(name):
        pytest.importorskip(sdk)
    cls = get_config_class(name)  # ty: ignore[invalid-argument-type]
    secrets = {"login": "l", "password": "p"} if name == "dataforseo" else {"api_key": "k"}
    config = TypeAdapter(WebSearchProviderConfig).validate_python({"type": name, **secrets})
    assert type(config) is cls
    assert config.is_configured()
    provider = config.get_provider()
    assert isinstance(provider, WebSearchProvider)
    assert isinstance(provider, NewsSearchProvider) == (cls in NEWS)


def test_unknown_provider_name():
    with pytest.raises(ValueError, match="Unknown provider"):
        get_config_class("nope")  # ty: ignore[invalid-argument-type]


def test_not_configured_without_key(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    config = get_config_class("tavily")()
    assert not config.is_configured()
