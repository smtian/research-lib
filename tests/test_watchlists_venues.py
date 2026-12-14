from pathlib import Path

import pytest

from researchlib.config import load_settings
from researchlib.query import openalex_query
from researchlib.venues import find_venue, load_venues, normalize_issn, resolve_venues
from researchlib.watchlists import load_watchlists

ROOT = Path(__file__).parents[1]


def test_watchlists_catalog_queries_and_venues_are_valid():
    watchlists = load_watchlists(ROOT / "config/watchlists.yml")
    venues = load_venues(ROOT / "config/venues.yml")
    assert len(watchlists) >= 1
    for slug, wl in watchlists.items():
        assert wl.name, slug
        assert wl.days >= 1, slug
        assert wl.tracks_venues or wl.tracks_preprints or wl.query, slug
        for venue_name in wl.venues:
            assert find_venue(venues, venue_name).issns, (slug, venue_name)
        if wl.query:
            assert wl.query.count("(") == wl.query.count(")"), f"unbalanced parens in {slug}"
            assert wl.query.count('"') % 2 == 0, f"unclosed quote in {slug}"
            compiled = openalex_query(wl.query)
            if " OR " in wl.query:
                assert " OR " in compiled, f"OR lost in OpenAlex compilation for {slug}"


def test_verified_venue_catalog_names_aliases_and_adhoc_issn():
    venues = load_venues(ROOT / "config/venues.yml")
    assert len(venues) == 22
    assert venues["bioinformatics"].issns == ["1367-4803", "1367-4811"]
    assert find_venue(venues, "Nature Methods").slug == "nature-methods"
    assert find_venue(venues, "NAR").slug == "nucleic-acids-research"
    assert normalize_issn("1367-4811") == "1367-4811"
    assert normalize_issn("1367-4812") is None

    selected = resolve_venues(venues, venues=["Nature", "Bioinformatics"])
    assert [v.slug for v in selected] == ["nature", "bioinformatics"]

    # Ad-hoc valid ISSN not in catalog
    adhoc = find_venue(venues, "0378-5955")
    assert adhoc.issns == ["0378-5955"]

    with pytest.raises(ValueError, match="unknown or ambiguous venue"):
        find_venue(venues, "not-a-journal")


def test_config_discovery_works_outside_repo_cwd(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("RESEARCHLIB_CONFIG", raising=False)
    monkeypatch.setenv("RESEARCHLIB_CONFIG_DIR", str(tmp_path / "empty-home-cfg"))
    settings = load_settings()
    assert settings.tracking.venues_file.exists()
    assert settings.tracking.watchlists_file.exists()
    assert "arxiv" in settings.enabled_providers()
    assert set(settings.enabled_providers()) == {"openalex", "europe_pmc", "pubmed", "crossref", "arxiv"}
