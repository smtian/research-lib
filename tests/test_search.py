from researchlib.config import Settings
from researchlib.models import DiscoveryPage, PaperRecord, SearchFilters
from researchlib.providers.base import Provider, ProviderRegistry
from researchlib.service import SearchService, build_registry


class FakeProvider(Provider):
    def __init__(self, name, records):
        self.name, self.records, self.per_page = name, records, 50
        self.seen_queries = []

    def discover(self, query, filters, cursor=None, *, per_page=None):
        self.seen_queries.append((query, per_page))
        return DiscoveryPage(records=[record.model_copy(deep=True) for record in self.records], done=True, actual_query=query)

    def enrich(self, identifiers):
        return []


class FailedProvider(FakeProvider):
    def discover(self, query, filters, cursor=None, *, per_page=None):
        raise RuntimeError("temporary")


def test_search_merges_doi_ranks_and_isolates_failure():
    registry = ProviderRegistry()
    registry.register(FakeProvider("a", [PaperRecord(title="Protein model", doi="10.1/X", source="a", abstract="A")]))
    registry.register(FakeProvider("b", [PaperRecord(title="Protein model", doi="10.1/x", source="b", pmid="1")]))
    registry.register(FailedProvider("failed", []))
    result = SearchService(registry, Settings()).search("protein model", result_limit=10, candidate_limit=30)
    assert result.status == "partial"
    assert result.raw_candidates == 2 and result.unique_candidates == 1
    assert result.results[0].sources == ["a", "b"]
    assert "failed:q1" in result.failures


def test_search_never_uses_citation_count_as_relevance():
    registry = ProviderRegistry()
    registry.register(FakeProvider("a", [
        PaperRecord(title="Unrelated", citation_count=100000, source="a"),
        PaperRecord(title="Exact microprotein match", citation_count=0, source="a"),
    ]))
    result = SearchService(registry, Settings()).search("microprotein", result_limit=2, candidate_limit=10)
    assert result.results[0].paper.title == "Exact microprotein match"


def test_search_explicit_sort_recent_and_citations():
    registry = ProviderRegistry()
    registry.register(FakeProvider("a", [
        PaperRecord(title="Older highly cited protein", year=2020, published_date="2020-05-01", citation_count=500, source="a"),
        PaperRecord(title="Newest protein study", year=2026, published_date="2026-11-01", citation_count=2, source="a"),
        PaperRecord(title="Uncited unknown date protein", year=2022, published_date="2022-01-01", citation_count=None, source="a"),
    ]))
    recent = SearchService(registry, Settings()).search("protein", sort="recent", result_limit=3, candidate_limit=10)
    assert recent.results[0].paper.title == "Newest protein study"
    cited = SearchService(registry, Settings()).search("protein", sort="citations", result_limit=3, candidate_limit=10)
    assert cited.results[0].paper.title == "Older highly cited protein"
    assert cited.results[-1].paper.citation_count is None


def test_search_runs_query_faithfully_without_implicit_expansion_or_mutation():
    provider = FakeProvider("pubmed", [PaperRecord(title="Sample efficiency in RL", year=2025, source="pubmed")])
    registry = ProviderRegistry()
    registry.register(provider)
    result = SearchService(registry, Settings()).search("sample efficiency", result_limit=5, candidate_limit=3)
    assert provider.seen_queries == [("sample efficiency", 3)]
    assert provider.per_page == 50  # never mutated
    assert result.query == "sample efficiency"


def test_search_exclude_preprints_and_source_validation(http_settings):
    from researchlib.http import HTTPClient
    http = HTTPClient(http_settings)
    try:
        reg = build_registry(Settings(), http, sources=["openalex", "arxiv"])
        assert [p.name for p in reg.enabled()] == ["openalex", "arxiv"]
        try:
            build_registry(Settings(), http, sources=["invalid_source"])
            assert False, "expected ValueError for invalid source"
        except ValueError as exc:
            assert "unsupported search source" in str(exc)
    finally:
        http.close()

    registry = ProviderRegistry()
    registry.register(FakeProvider("openalex", [
        PaperRecord(title="Published protein study", year=2025, publication_status="published", source="openalex"),
        PaperRecord(title="Preprint protein study", year=2025, publication_status="preprint", document_type="preprint", source="openalex"),
    ]))
    registry.register(FakeProvider("arxiv", [
        PaperRecord(title="Arxiv protein study", year=2025, publication_status="preprint", source="arxiv"),
    ]))
    result = SearchService(registry, Settings()).search(
        "protein", filters=SearchFilters(include_preprints=False), candidate_limit=10
    )
    assert result.sources == ["openalex"]
    assert [hit.paper.title for hit in result.results] == ["Published protein study"]


def test_multi_venue_filtering_across_providers(monkeypatch, http_settings):
    import httpx
    from researchlib import app as facade
    from researchlib.http import HTTPClient
    from researchlib.providers.crossref import CrossrefProvider
    from researchlib.providers.europe_pmc import EuropePMCProvider
    from researchlib.providers.openalex import OpenAlexProvider
    from researchlib.providers.pubmed import PubMedProvider

    seen = {}

    def handler(req):
        url = str(req.url)
        if "openalex.org" in url:
            seen["openalex"] = dict(req.url.params)
            return httpx.Response(200, json={"results": [], "meta": {"count": 0}}, request=req)
        if "crossref.org" in url:
            seen["crossref"] = dict(req.url.params)
            return httpx.Response(200, json={"message": {"items": [], "next-cursor": None}}, request=req)
        if "ebi.ac.uk" in url:
            seen["europe_pmc"] = dict(req.url.params)
            return httpx.Response(200, json={"resultList": {"result": []}}, request=req)
        if "esearch.fcgi" in url:
            seen["pubmed"] = dict(req.url.params)
            return httpx.Response(200, json={"esearchresult": {"idlist": [], "count": "0"}}, request=req)
        raise AssertionError(f"unexpected request: {url}")

    http = HTTPClient(http_settings, transport=httpx.MockTransport(handler), sleep=lambda _: None)
    monkeypatch.setattr(facade, "_shared_http", lambda: http)
    try:
        res = facade.search_papers("small ORF", venue=["bioinformatics", "nature-methods"])
        assert res["status"] == "ok"
        assert "arxiv" not in res["sources"]
        assert "1367-4811" in seen["openalex"]["filter"] and "1548-7105" in seen["openalex"]["filter"]
        assert "issn:1367-4811" in seen["crossref"]["filter"] and "issn:1548-7105" in seen["crossref"]["filter"]
        assert '"Bioinformatics"[Journal] OR "Nature Methods"[Journal]' in seen["pubmed"]["term"]
        assert 'JOURNAL:"Bioinformatics" OR JOURNAL:"Nature Methods"' in seen["europe_pmc"]["query"]
    finally:
        http.close()
