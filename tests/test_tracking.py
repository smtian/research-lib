from datetime import date

import httpx

from researchlib.config import load_settings
from researchlib.http import HTTPClient
from researchlib.models import DiscoveryPage, PaperRecord
from researchlib.providers.arxiv import ArxivProvider
from researchlib.providers.biorxiv import BioRxivProvider
from researchlib.providers.crossref import CrossrefProvider
from researchlib.providers.europe_pmc import EuropePMCProvider
from researchlib.providers.openalex import OpenAlexProvider
from researchlib.tracking import RealtimeTracker


def _offline_http(http_settings):
    return HTTPClient(
        http_settings,
        transport=httpx.MockTransport(lambda req: (_ for _ in ()).throw(AssertionError(f"unexpected {req.url}"))),
        sleep=lambda _: None,
    )


def test_venue_tracking_batches_openalex_and_supplements_crossref(monkeypatch, http_settings):
    oa_calls = []
    cr_calls = []

    def oa_track(self, issns, start_date, end_date, **kwargs):
        oa_calls.append((issns, start_date, end_date, kwargs))
        return [PaperRecord(title="Tracked OA", doi="10.1/x", published_date="2026-11-11", journal="Bioinformatics", source="openalex", citation_count=5)], 1

    def cr_track(self, issn, start_date, end_date, **kwargs):
        cr_calls.append((issn, kwargs))
        return DiscoveryPage(
            records=[PaperRecord(title="Tracked OA", doi="10.1/x", published_date="2026-11-11", journal="Bioinformatics", source="crossref")],
            done=True,
            actual_query=issn,
        )

    monkeypatch.setattr(OpenAlexProvider, "track_venues", oa_track)
    monkeypatch.setattr(CrossrefProvider, "track_venue", cr_track)
    http = _offline_http(http_settings)
    try:
        tracker = RealtimeTracker(http, load_settings())
        result = tracker.track_venues(
            days=7, venues=["bioinformatics"], query="protein", limit=10, today=date(2026, 11, 12)
        )
        assert result.status == "ok"
        assert result.window_start == "2026-11-06" and result.window_end == "2026-11-12"
        assert result.unique_candidates == 1
        assert result.results[0].citation_count == 5
        assert oa_calls[0][3]["query"] == "protein"
        assert len(cr_calls) == 2  # print + online ISSNs for focused single venue
    finally:
        http.close()


def test_venue_tracking_resolves_custom_journal_via_openalex_sources(monkeypatch, http_settings):
    """Any journal name not in venues.yml is resolved via OpenAlex /sources to its ISSNs."""
    seen_issns = []

    def handler(req):
        if req.url.path == "/sources":
            assert req.url.params["search"] == "Cell Genomics"
            return httpx.Response(200, json={
                "results": [{
                    "id": "https://openalex.org/S4210172589",
                    "display_name": "Cell Genomics",
                    "issn_l": "2666-979X",
                    "issn": ["2666-979X"],
                }]
            }, request=req)
        raise AssertionError(f"unexpected {req.url}")

    def oa_track(self, issns, start_date, end_date, **kwargs):
        seen_issns.extend(issns)
        return [PaperRecord(title="Custom journal hit", doi="10.1/cg", journal="Cell Genomics", published_date="2026-11-05", source="openalex")], 1

    monkeypatch.setattr(OpenAlexProvider, "track_venues", oa_track)
    monkeypatch.setattr(CrossrefProvider, "track_venue", lambda *a, **kw: DiscoveryPage(records=[], done=True, actual_query=""))
    http = HTTPClient(http_settings, transport=httpx.MockTransport(handler), sleep=lambda _: None)
    try:
        tracker = RealtimeTracker(http, load_settings())
        result = tracker.track_venues(
            venues=["Bioinformatics", "Cell Genomics"], from_date="2026-11-01", to_date="2026-11-10", limit=10
        )
        assert result.window_start == "2026-11-01" and result.window_end == "2026-11-10"
        assert "1367-4811" in seen_issns and "2666-979X" in seen_issns
        assert result.results[0].title == "Custom journal hit"
    finally:
        http.close()


def test_preprint_tracking_uses_europe_pmc_for_rxiv_keyword_search(monkeypatch, http_settings):
    epmc_calls = []
    arxiv_calls = []

    def epmc_track(self, server, start_date, end_date, **kwargs):
        epmc_calls.append((server, kwargs))
        return DiscoveryPage(
            records=[PaperRecord(title="BioRxiv match", doi="10.1101/2026.11.10.1", published_date="2026-11-10", source=server)],
            done=True,
            actual_query="q",
        )

    def arxiv_discover(self, query, filters, cursor=None, *, per_page=None):
        arxiv_calls.append((query, filters.category, filters.start_date, filters.end_date))
        return DiscoveryPage(
            records=[PaperRecord(title="ArXiv match", arxiv_id="2611.00001", published_date="2026-11-11", source="arxiv")],
            done=True,
            actual_query=query,
        )

    monkeypatch.setattr(EuropePMCProvider, "track_preprints", epmc_track)
    monkeypatch.setattr(ArxivProvider, "discover", arxiv_discover)
    http = _offline_http(http_settings)
    try:
        tracker = RealtimeTracker(http, load_settings())
        result = tracker.track_preprints(
            days=7, query="microprotein", sources=["arxiv", "biorxiv"], today=date(2026, 11, 12)
        )
        assert result.status == "ok"
        assert [p.title for p in result.results] == ["ArXiv match", "BioRxiv match"]
        assert epmc_calls[0][0] == "biorxiv" and epmc_calls[0][1]["query"] == "microprotein"
        assert arxiv_calls[0][0] == "microprotein"
    finally:
        http.close()


def test_watchlist_merges_venues_and_preprints(monkeypatch, http_settings):
    from researchlib.watchlists import Watchlist

    def oa_track(self, issns, start_date, end_date, **kwargs):
        return [PaperRecord(title="Published microprotein", doi="10.1038/mp1", published_date="2026-11-12", publication_status="published", source="openalex")], 1

    def epmc_track(self, server, start_date, end_date, **kwargs):
        return DiscoveryPage(
            records=[PaperRecord(title="Published microprotein", doi="10.1101/mp1", published_doi="10.1038/mp1", published_date="2026-11-10", publication_status="preprint", source=server)],
            done=True,
            actual_query="q",
        )

    def arxiv_discover(self, query, filters, cursor=None, *, per_page=None):
        return DiscoveryPage(
            records=[PaperRecord(title="ArXiv sORF", arxiv_id="2611.00002", published_date="2026-11-11", source="arxiv")],
            done=True,
            actual_query=query,
        )

    monkeypatch.setattr(OpenAlexProvider, "track_venues", oa_track)
    monkeypatch.setattr(EuropePMCProvider, "track_preprints", epmc_track)
    monkeypatch.setattr(ArxivProvider, "discover", arxiv_discover)
    monkeypatch.setattr(BioRxivProvider, "discover", lambda *a, **kw: DiscoveryPage(records=[], done=True, actual_query=""))
    http = _offline_http(http_settings)
    try:
        tracker = RealtimeTracker(http, load_settings())
        tracker.watchlists["fixture-wl"] = Watchlist(
            slug="fixture-wl",
            name="Fixture Watchlist",
            query='"small ORF" OR microprotein',
            venues=["Nature", "Bioinformatics", "Science", "Cell", "Genome Biology", "Genome Research"],
            preprint_sources=["biorxiv", "arxiv"],
            days=7,
        )
        result = tracker.track_watchlist("fixture-wl", days=7, today=date(2026, 11, 12))
        assert result.source_type == "watchlist"
        assert result.watchlist == "fixture-wl"
        # Published paper and its bioRxiv preprint share published_doi -> deduplicated!
        assert result.unique_candidates == 2
        assert [p.title for p in result.results] == ["Published microprotein", "ArXiv sORF"]
    finally:
        http.close()


def test_openalex_track_venues_preserves_boolean_or_query(http_settings):
    """Regression: track_venues defaults to search.title_and_abstract and supports switching scope."""
    seen = []

    def handler(req):
        seen.append(dict(req.url.params))
        return httpx.Response(200, json={"meta": {"count": 1}, "results": [
            {"id": "https://openalex.org/W1", "title": "MGnify update", "publication_date": "2026-11-10"},
        ]}, request=req)

    http = HTTPClient(http_settings, transport=httpx.MockTransport(handler), sleep=lambda _: None)
    try:
        q = '(("gene catalog" or "gene catalogue") and microbial) or (GMGC or MGnify)'
        expected = '(("gene catalog" OR "gene catalogue") AND microbial) OR (GMGC OR MGnify)'
        records, total = OpenAlexProvider(http).track_venues(["0305-1048"], "2026-11-01", "2026-11-30", query=q)
        assert total == 1 and len(records) == 1
        assert seen[0]["search.title_and_abstract"] == expected

        OpenAlexProvider(http).track_venues(["0305-1048"], "2026-11-01", "2026-11-30", query=q, scope="title_abstract_keywords")
        assert seen[1]["search.title_abstract_keywords"] == expected

        OpenAlexProvider(http).track_venues(["0305-1048"], "2026-11-01", "2026-11-30", query=q, scope="title")
        assert seen[2]["search.title"] == expected

        OpenAlexProvider(http).track_venues(["0305-1048"], "2026-11-01", "2026-11-30", query=q, scope="all")
        assert seen[3]["search"] == expected
    finally:
        http.close()
