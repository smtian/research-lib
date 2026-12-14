from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field


class Watchlist(BaseModel):
    slug: str
    name: str
    description: str | None = None
    query: str | None = None
    venues: list[str] = Field(default_factory=list)
    venue_tags: list[str] = Field(default_factory=list)
    preprint_sources: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    days: int = 7
    limit: int | None = None

    @property
    def tracks_venues(self) -> bool:
        return bool(self.venues or self.venue_tags)

    @property
    def tracks_preprints(self) -> bool:
        return bool(self.preprint_sources or self.categories)


def load_watchlists(path: str | Path) -> dict[str, Watchlist]:
    target = Path(path)
    if not target.exists():
        return {}
    data = yaml.safe_load(target.read_text()) or {}
    return {
        slug: Watchlist(slug=slug, **values)
        for slug, values in (data.get("watchlists") or {}).items()
    }
