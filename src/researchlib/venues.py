from __future__ import annotations

import re
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator


def normalize_issn(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip().upper()
    if not re.fullmatch(r"\d{4}-\d{3}[\dX]", normalized):
        return None
    compact = normalized.replace("-", "")
    total = sum(int(digit) * weight for digit, weight in zip(compact[:7], range(8, 1, -1)))
    check = (11 - total % 11) % 11
    expected = "X" if check == 10 else str(check)
    return normalized if compact[-1] == expected else None


class VenueFetch(BaseModel):
    rows: int = 50
    max_pages: int = 2


class Venue(BaseModel):
    slug: str
    name: str
    aliases: list[str] = Field(default_factory=list)
    issn_print: str | None = None
    issn_online: str | None = None
    tags: list[str] = Field(default_factory=list)
    enabled: bool = True
    fetch: VenueFetch = Field(default_factory=VenueFetch)
    verified_by: str | None = None

    @field_validator("issn_print", "issn_online")
    @classmethod
    def valid_issn_shape(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = normalize_issn(value)
        if not normalized:
            raise ValueError(f"invalid ISSN or checksum: {value}")
        return normalized

    @property
    def issns(self) -> list[str]:
        return list(dict.fromkeys(value for value in (self.issn_print, self.issn_online) if value))

    @property
    def accepted_names(self) -> set[str]:
        return {self.name.casefold(), *(alias.casefold() for alias in self.aliases)}


def load_venues(path: str | Path) -> dict[str, Venue]:
    target = Path(path)
    if not target.exists():
        return {}
    data = yaml.safe_load(target.read_text()) or {}
    return {
        slug: Venue(slug=slug, **values)
        for slug, values in (data.get("venues") or {}).items()
    }


def find_venue(venues: dict[str, Venue], value: str) -> Venue:
    raw = value.strip()
    key = raw.casefold()
    if key in venues:
        return venues[key]
    matches = [venue for venue in venues.values() if key in venue.accepted_names]
    if len(matches) == 1:
        return matches[0]
    issn = normalize_issn(raw)
    if issn:
        for venue in venues.values():
            if issn in venue.issns:
                return venue
        return Venue(slug=f"issn-{issn.lower()}", name=f"ISSN {issn}", issn_online=issn)
    raise ValueError(f"unknown or ambiguous venue: {value}")


def resolve_venues(
    catalog: dict[str, Venue],
    *,
    venues: list[str] | None = None,
    tags: list[str] | None = None,
) -> list[Venue]:
    selected: dict[str, Venue] = {}
    if venues:
        for item in venues:
            resolved = find_venue(catalog, item)
            selected[resolved.slug] = resolved
    if tags:
        wanted = {tag.strip().casefold() for tag in tags if tag.strip()}
        available_tags = sorted({t.casefold() for v in catalog.values() if v.enabled for t in v.tags})
        matched_any = False
        for venue in catalog.values():
            if not venue.enabled:
                continue
            venue_tags = {t.casefold() for t in venue.tags}
            if venue_tags & wanted:
                selected[venue.slug] = venue
                matched_any = True
        if not matched_any:
            raise ValueError(f"unknown venue tag(s): {', '.join(sorted(wanted))}; available: {', '.join(available_tags)}")
    if not venues and not tags:
        return [venue for venue in catalog.values() if venue.enabled]
    return list(selected.values())
