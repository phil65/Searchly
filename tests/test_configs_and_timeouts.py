"""Regression tests for config validation/options and client timeouts (#26, #31, #33)."""

import typing
from typing import Any

import anyenv
import pytest

from searchly import (
    AsyncLinkUpClient,
    AsyncSearch1API,
    DataForSEOConfig,
    KagiConfig,
    LinkUpConfig,
    Search1Config,
    TavilyConfig,
    WebSearchProviderName,
    get_config_class,
)


_ALL_CREDENTIAL_ENV_VARS = (
    "BRAVE_API_KEY",
    "DATAFORSEO_LOGIN",
    "DATAFORSEO_PASSWORD",
    "EXA_API_KEY",
    "JIGSAWSTACK_API_KEY",
    "KAGI_API_KEY",
    "LINKUP_API_KEY",
    "SEARCH1API_KEY",
    "SERPAPI_KEY",
    "SERPER_API_KEY",
    "TAVILY_API_KEY",
    "YOU_API_KEY",
)


@pytest.mark.parametrize("name", typing.get_args(WebSearchProviderName))
def test_empty_secret_field_is_not_configured(monkeypatch: pytest.MonkeyPatch, name: str):
    """Configs with empty api_key/login/password report is_configured() == False (#26)."""
    for var in _ALL_CREDENTIAL_ENV_VARS:
        monkeypatch.delenv(var, raising=False)

    cls = get_config_class(name)  # ty: ignore[invalid-argument-type]
    secrets = {"login": "", "password": ""} if name == "dataforseo" else {"api_key": ""}
    config = cls(**secrets)
    assert not config.is_configured()


def test_dataforseo_partial_empty_credentials_not_configured(monkeypatch: pytest.MonkeyPatch):
    """DataForSEO requires both login and password to be non-empty (#26)."""
    monkeypatch.delenv("DATAFORSEO_LOGIN", raising=False)
    monkeypatch.delenv("DATAFORSEO_PASSWORD", raising=False)
    assert not DataForSEOConfig(login="user", password="").is_configured()  # type: ignore[arg-type]
    assert not DataForSEOConfig(login="", password="pw").is_configured()  # type: ignore[arg-type]


def test_tavily_config_base_url_and_timeout():
    """TavilyConfig supports base_url and timeout and forwards them (#31)."""
    default_cfg = TavilyConfig(api_key="k")  # type: ignore[arg-type]
    default_client = default_cfg.get_provider()
    assert default_client.base_url == "https://api.tavily.com"
    assert default_client.timeout == 180  # noqa: PLR2004

    custom_cfg = TavilyConfig(
        api_key="k",  # type: ignore[arg-type]
        base_url="https://proxy.example/tavily",
        timeout=45,
    )
    custom_client = custom_cfg.get_provider()
    assert custom_client.base_url == "https://proxy.example/tavily"
    assert custom_client.timeout == 45  # noqa: PLR2004


def test_kagi_config_summarizer_base_url():
    """KagiConfig supports summarizer_base_url and forwards it (#31)."""
    default_cfg = KagiConfig(api_key="k")  # type: ignore[arg-type]
    assert default_cfg.get_provider().summarizer_base_url == "https://kagi.com/api/v0"

    custom_cfg = KagiConfig(
        api_key="k",  # type: ignore[arg-type]
        base_url="https://proxy.example/v1",
        summarizer_base_url="https://proxy.example/v0",
    )
    client = custom_cfg.get_provider()
    assert client.base_url == "https://proxy.example/v1"
    assert client.summarizer_base_url == "https://proxy.example/v0"


@pytest.mark.parametrize(
    ("client_cls", "config_cls"),
    [
        (AsyncLinkUpClient, LinkUpConfig),
        (AsyncSearch1API, Search1Config),
    ],
)
async def test_linkup_and_search1_timeout_option(
    monkeypatch: pytest.MonkeyPatch,
    client_cls: type[Any],
    config_cls: type[Any],
):
    """LinkUp and Search1API default timeout to 60s and forward custom timeout (#33)."""
    seen_timeouts: list[Any] = []
    seen_payloads: list[dict[str, Any]] = []

    async def fake_post_json(
        _: Any, _url: str, json_data: Any = None, **options: Any
    ) -> dict[str, Any]:
        seen_timeouts.append(options.get("timeout"))
        seen_payloads.append(json_data)
        return {"results": []}

    monkeypatch.setattr(anyenv.HttpSession, "post_json", fake_post_json)

    default_client = config_cls(api_key="k").get_provider()
    assert isinstance(default_client, client_cls)
    assert default_client.timeout == 60  # noqa: PLR2004
    await default_client.web_search("x")

    custom_client = config_cls(api_key="k", timeout=90).get_provider()
    assert custom_client.timeout == 90  # noqa: PLR2004
    await custom_client.web_search("x")

    assert seen_timeouts == [60, 90]
    assert all("timeout" not in payload for payload in seen_payloads)
