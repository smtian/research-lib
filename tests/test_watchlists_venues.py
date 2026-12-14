from pathlib import Path

import pytest

from researchlib.config import load_settings
from researchlib.venues import find_venue, load_venues, normalize_issn, resolve_venues
from researchlib.watchlists import load_watchlists

ROOT = Path(__file__).parents[1]


def test_watchlists_catalog_uses_explicit_venue_lists():
    watchlists = load_watchlists(ROOT / "config/watchlists.yml")
    assert len(watchlists) >= 6
    assert "small-orfs" in watchlists
    assert "bioinfo-journals" in watchlists
    assert watchlists["small-orfs"].tracks_venues
    assert "Bioinformatics" in watchlists["small-orfs"].venues
    assert watchlists["small-orfs"].tracks_preprints
    assert watchlists["bioinfo-journals"].tracks_venues
    assert not watchlists["bioinfo-journals"].tracks_preprints
    assert watchlists["ai-ml-preprints"].categories == ["cs.LG", "cs.AI", "cs.CL"]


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
