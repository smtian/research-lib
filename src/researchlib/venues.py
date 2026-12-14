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


def normalize_venue_name(value: str) -> str:
    """Normalize a journal name for case/punctuation-insensitive matching."""
    text = value.replace("&", " and ").casefold()
    return " ".join(re.findall(r"[a-z0-9]+", text))


class VenueFetch(BaseModel):
    rows: int = 50
    max_pages: int = 2


class Venue(BaseModel):
    slug: str
    name: str
    aliases: list[str] = Field(default_factory=list)
    issn_print: str | None = None
    issn_online: str | None = None
    extra_issns: list[str] = Field(default_factory=list)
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
        return list(dict.fromkeys(
            value for value in (self.issn_print, self.issn_online, *self.extra_issns) if value
        ))

    @property
    def accepted_names(self) -> set[str]:
        return {normalize_venue_name(self.name), *(normalize_venue_name(alias) for alias in self.aliases)}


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
    norm = normalize_venue_name(raw)
    matches = [venue for venue in venues.values() if norm and norm in venue.accepted_names]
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
) -> list[Venue]:
    if not venues:
        return [venue for venue in catalog.values() if venue.enabled]
    selected: dict[str, Venue] = {}
    for item in venues:
        resolved = find_venue(catalog, item)
        selected[resolved.slug] = resolved
    return list(selected.values())
