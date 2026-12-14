from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

DEFAULT_PROVIDERS = ("openalex", "europe_pmc", "pubmed", "crossref", "arxiv")
DEFAULT_PREPRINT_SOURCES = ("arxiv", "biorxiv", "medrxiv")
VALID_SEARCH_SCOPES = ("title_abstract", "title_abstract_keywords", "title", "all", "semantic")
DEFAULT_SEARCH_SCOPE = "title_abstract"


class HTTPSettings(BaseModel):
    timeout_seconds: float = 20
    max_retries: int = 3
    backoff_seconds: float = 0.5
    max_backoff_seconds: float = 30
    cooldown_seconds: float = 60
    consecutive_429_threshold: int = 3
    memory_cache_ttl_seconds: int = 300
    request_budget_per_source: int = 100
    request_budget_window_seconds: float = 60
    max_cache_entries: int = 2048


class ProviderSettings(BaseModel):
    enabled: bool = True
    per_page: int = 50
    semantic_search: bool = False


class SearchSettings(BaseModel):
    quick_candidate_limit: int = 300
    deep_candidate_limit: int = 1500
    max_pages_per_query: int = 5
    default_limit: int = 10
    default_scope: str = DEFAULT_SEARCH_SCOPE


class TrackingSettings(BaseModel):
    watchlists_file: Path = Path("config/watchlists.yml")
    venues_file: Path = Path("config/venues.yml")
    default_preprint_sources: list[str] = Field(default_factory=lambda: list(DEFAULT_PREPRINT_SOURCES))
    arxiv_page_size: int = 50
    arxiv_min_interval: float = 3.0
    preprint_page_size: int = 100
    max_pages_per_source: int = 3


class Settings(BaseModel):
    http: HTTPSettings = Field(default_factory=HTTPSettings)
    providers: dict[str, ProviderSettings] = Field(
        default_factory=lambda: {name: ProviderSettings(enabled=True) for name in DEFAULT_PROVIDERS}
    )
    search: SearchSettings = Field(default_factory=SearchSettings)
    tracking: TrackingSettings = Field(default_factory=TrackingSettings)
    config_path: Path | None = Field(default=None, exclude=True)

    def enabled_providers(self) -> list[str]:
        return [
            name for name in DEFAULT_PROVIDERS
            if self.providers.get(name, ProviderSettings(enabled=True)).enabled
        ]


def user_config_dir() -> Path:
    return Path(os.getenv("RESEARCHLIB_CONFIG_DIR", "~/.config/researchlib")).expanduser()


def repo_config_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "config"


def load_dotenv(path: Path | None = None) -> None:
    candidates = [path] if path is not None else [Path(".env"), user_config_dir() / ".env"]
    for candidate in candidates:
        if not candidate.exists():
            continue
        for raw_line in candidate.read_text().splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if key and key.replace("_", "").isalnum():
                os.environ.setdefault(key, value.strip().strip("\"'"))


def resolve_config_file(path: str | Path, *, base_dir: Path | None = None) -> Path:
    target = Path(path).expanduser()
    if target.is_absolute() or target.exists():
        return target
    candidates: list[Path] = []
    if base_dir is not None:
        candidates.extend([base_dir / target, base_dir / target.name])
    user_dir = user_config_dir()
    repo_dir = repo_config_dir()
    candidates.extend([user_dir / target.name, repo_dir / target.name])
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return target


def _discover_main_config(path: Path | None = None) -> Path | None:
    if path is not None:
        return Path(path).expanduser()
    env_path = os.getenv("RESEARCHLIB_CONFIG")
    if env_path:
        return Path(env_path).expanduser()
    user_dir = user_config_dir()
    candidates = [
        Path("config/default.yaml"),
        user_dir / "config.yaml",
        user_dir / "default.yaml",
        repo_config_dir() / "default.yaml",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def load_settings(path: Path | None = None) -> Settings:
    load_dotenv()
    config_path = _discover_main_config(path)
    data: dict[str, Any] = yaml.safe_load(config_path.read_text()) if config_path and config_path.exists() else {}
    raw = data or {}
    # Ensure all known providers have explicit defaults when a partial providers dict is supplied.
    providers_data = dict(raw.get("providers") or {})
    for name in DEFAULT_PROVIDERS:
        providers_data.setdefault(name, {"enabled": True})
    raw = {**raw, "providers": providers_data}
    settings = Settings.model_validate(raw)
    base_dir = config_path.parent if config_path else None
    settings.tracking.venues_file = resolve_config_file(settings.tracking.venues_file, base_dir=base_dir)
    settings.tracking.watchlists_file = resolve_config_file(settings.tracking.watchlists_file, base_dir=base_dir)
    settings.config_path = config_path
    return settings
