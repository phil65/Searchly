# AGENTS.md

## Overview

Searchly is a small async library that wraps many web/news search APIs (Brave, DataForSEO,
Exa, JigsawStack, Kagi, LinkUp, Search1API, SerpAPI, Serper, Tavily, You.com) behind two
common protocols and one set of result models, so agents can swap search backends freely.
It ships two packages: `searchly` (the clients) and `searchly_config` (lightweight pydantic
configs that build clients lazily).

## Architecture

- `src/searchly/base.py`: the core contract.
  - `WebSearchProvider` / `NewsSearchProvider`: `runtime_checkable` Protocols with
    `async web_search(...)` / `async news_search(...)` taking `query`, `max_results`,
    `country: CountryCode | None`, `language: LanguageCode | None`, `**kwargs`.
  - Result models (`schemez.Schema`, i.e. pydantic): `WebSearchResult`, `WebSearchResponse`,
    `NewsSearchResult`, `NewsSearchResponse`.
  - `CountryCode` / `LanguageCode` Literals plus `DATAFORSEO_COUNTRY_MAP`.
- `src/searchly/providers/<name>_provider/`: one client per API. Each class subclasses the
  protocol(s) it implements, reads its API key from a constructor arg or an env var, and maps
  the API's response onto the unified models. HTTP-based clients inherit `HttpSessionMixin`
  (via `anyenv.HttpSession`); Brave and Exa wrap third-party SDKs (optional extras).
  Every client module ends with an `example()` coroutine runnable via `python -m`.
  - Web + news: `brave_provider/client.py`, `dataforseo_provider/dataforseo.py`,
    `kagi_provider/client.py` (also `summarize()` via v0), `serpapi_provider/client.py`,
    `serper_provider/client.py`, `tavily_provider/client.py`.
  - Web only: `exa_provider/exa.py`, `jigsawstack_provider/jigsawstack.py`,
    `linkup_provider/client.py`, `search1_provider/client.py`, `you_provider/you.py`.
- `src/searchly_config/configs.py`: one `*Config` per provider (subclass of
  `BaseSearchProviderConfig`, discriminated by a `type` literal). `is_configured()` checks
  field or env var; `get_provider()` imports and instantiates the client lazily. Exposes the
  discriminated unions `WebSearchProviderConfig` / `NewsSearchProviderConfig`, the name
  Literals `WebSearchProviderName` / `NewsSearchProviderName`, and `get_config_class()`.
  It must stay importable without importing provider modules (provider imports only under
  `TYPE_CHECKING` or inside methods).
- `src/searchly/__init__.py`: re-exports everything (protocols, models, configs, clients).
- `src/searchly/exceptions.py`: `SearchProviderError` and its subclasses. `HttpSessionMixin` turns HTTP
  error replies into them, with the provider's explanation. `src/searchly/log.py`: `get_logger`.

## Where to look

| Task | Location |
| --- | --- |
| Change the shared protocol / result models | `src/searchly/base.py` |
| Fix or extend one provider | `src/searchly/providers/<name>_provider/` |
| Add a provider | new `providers/<name>_provider/` + config in `src/searchly_config/configs.py` (add to unions and name Literals) + exports in both `__init__.py` + params in `tests/test_providers.py` |
| Provider config / env var handling | `src/searchly_config/configs.py` |
| Integration tests | `tests/test_providers.py` |
| CI | `.github/workflows/build.yml`, `.github/workflows/documentation.yml` |

## Commands

```bash
uv sync --all-extras                 # setup (extras: exa, brave_search_python_client, all)
uv run pytest -n auto               # unit tests (integration tests deselected)
uv run pytest -m integration         # live API tests; each skips without its API key
uv run ruff check . && uv run ruff format --check .   # pinned in the lint group
uv run ty check                      # type check (src only); warnings fail CI
uv run mknodes build                 # docs (or `duty build` / `duty serve`)
uv run deptry src                    # dependency hygiene
uv build
```

`duties.py` wraps these: `duty test`, `duty lint`, `duty lint_check`, `duty build`, `duty serve`,
`duty update`. Pre-commit (prek) runs ruff, tombi and ty on commit and pytest on push
(`prek install` sets up both hooks).

## Conventions

- Python >= 3.14, no `from __future__ import annotations` (PEP 649; banned via ruff TID251), full type hints, Google-style docstrings.
- Ruff with a large rule set (`pyproject.toml`), line length 100, preview formatting.
- All clients are async; constructor args are keyword-only; API key falls back to an env var
  and a missing key raises `ValueError` (Tavily: `MissingAPIKeyError`).
- Unsupported filters (e.g. language on Exa and JigsawStack, country on Search1API) are accepted
  and ignored, so every client satisfies the protocol signature. Where an API has its own name or
  format for a common option, the client maps it (Brave language codes, Exa `user_location`,
  JigsawStack `country_code`, Tavily country names, LinkUp `maxResults`) and caps `max_results` at
  the API's limit. Provider-specific options are extra keyword args.
- Optional SDKs (`brave_search_python_client`, `exa_py`) are imported inside `__init__`, so
  `import searchly` works without the extras; instantiating the client then raises `ImportError`.

## Specs

Per-provider REST APIs. None is pinned to an API version beyond the path prefix in the base URL; all track latest.

| Spec | URL | Targets | Code | Update check |
|---|---|---|---|---|
| Brave Search API (via `brave-search-python-client`) | https://api-dashboard.search.brave.com/app/documentation/web-search/get-started | unpinned (tracks latest SDK; checked 2026-12 against 0.4.27) | `src/searchly/providers/brave_provider/` | same URL, SDK releases on PyPI |
| DataForSEO SERP API (Google organic / news live advanced) | https://docs.dataforseo.com/v3/serp/google/organic/live/advanced/ | API v3 (`https://api.dataforseo.com/v3`) | `src/searchly/providers/dataforseo_provider/` | same URL |
| Exa search (via `exa-py>=2.30.0`) | https://docs.exa.ai/reference/search | unpinned (tracks latest SDK; checked 2026-12 against exa-py 2.30) | `src/searchly/providers/exa_provider/` | same URL, `exa-py` releases on PyPI |
| JigsawStack AI web search | https://jigsawstack.com/docs/api-reference/web/ai-search | API v1 (`https://api.jigsawstack.com/v1`) | `src/searchly/providers/jigsawstack_provider/` | same URL |
| Kagi Search + Summarizer API | https://help.kagi.com/kagi/api/search.html | Search API v1 (`POST https://kagi.com/api/v1/search`, Bearer auth; checked 2026-12); Summarizer still on legacy v0 (`https://kagi.com/api/v0/summarize`, Bot auth) | `src/searchly/providers/kagi_provider/` | same URL, https://kagi.com/api/docs, https://help.kagi.com/kagi/api/summarizer.html |
| Linkup search | https://docs.linkup.so/pages/documentation/api-reference/endpoint/post-search | API v1 (`https://api.linkup.so/v1`; checked 2026-12) | `src/searchly/providers/linkup_provider/` | same URL |
| Search1API | https://s1.dev/docs/basic/search | unpinned (tracks latest; checked 2026-12 against `https://api.search1api.com/openapi.json`) | `src/searchly/providers/search1_provider/` | same URL |
| SerpApi Google Search | https://serpapi.com/search-api | unpinned (tracks latest; checked 2026-12; `num` omitted since Google dropped it) | `src/searchly/providers/serpapi_provider/` | same URL |
| Serper (Google search / news) | https://serper.dev | unpinned (tracks latest; no public reference beyond the playground) | `src/searchly/providers/serper_provider/` | same URL |
| Tavily search | https://docs.tavily.com/documentation/api-reference/endpoint/search | unpinned (tracks latest; checked 2026-12) | `src/searchly/providers/tavily_provider/` | same URL |
| You.com search | https://you.com/docs/api-reference/search/v1-search | API v1 (`POST https://ydc-index.io/v1/search`; checked 2026-12; web search only) | `src/searchly/providers/you_provider/` | same URL |

## Pitfalls

- Copier-managed project (`.copier-answers.yml`, template `copier-phil65`): workflows,
  `duties.py`, `.pre-commit-config.yaml`, `mkdocs.yml` and most of `pyproject.toml` come from the
  template. Don't hand-edit template-owned parts; add dependencies below the
  `# Only add below (Copier)` markers. `uv.lock` is gitignored; `mknodes.lock` (pinned
  external docs inputs, written by `mknodes build`) is tracked.
- `tests/test_providers.py` is marked `integration` and deselected by default
  (`addopts = ["-m", "not integration"]`); they hit real, paid APIs. Env vars:
  `BRAVE_API_KEY`, `DATAFORSEO_LOGIN`/`DATAFORSEO_PASSWORD`, `EXA_API_KEY`,
  `JIGSAWSTACK_API_KEY`, `KAGI_API_KEY`, `LINKUP_API_KEY`, `SEARCH1API_KEY`, `SERPAPI_KEY`,
  `SERPER_API_KEY`, `TAVILY_API_KEY`, `YOU_API_KEY`. `tests/test_searchly.py` is a placeholder so
  pytest doesn't exit with "no tests".
- Brave needs the `brave_search_python_client` extra (also pulls `click`, `httpx` and `psutil`,
  which that SDK imports without declaring them; deptry ignores them for DEP002 in
  `pyproject.toml`). Exa needs the `exa` extra
  (`exa-py>=2.30`, uses `AsyncExa.search(contents=...)`).
- `ty` checks with all extras installed; keep `# ty: ignore[...]` targeted. Mypy is no longer used.
- Docs are the mknodes default site: `README.md` is the index page, API pages are
  generated from docstrings. `docs/` is empty on purpose.
