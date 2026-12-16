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


def test_search_scope_default_and_switching(monkeypatch, http_settings):
    import httpx
    from researchlib import app as facade
    from researchlib.http import HTTPClient

    seen = []

    def handler(req):
        url = str(req.url)
        seen.append((url, dict(req.url.params)))
        if "openalex.org" in url:
            return httpx.Response(200, json={"results": [], "meta": {"count": 0}}, request=req)
        if "crossref.org" in url:
            return httpx.Response(200, json={"message": {"items": [], "next-cursor": None}}, request=req)
        if "ebi.ac.uk" in url:
            return httpx.Response(200, json={"resultList": {"result": []}}, request=req)
        if "esearch.fcgi" in url:
            return httpx.Response(200, json={"esearchresult": {"idlist": [], "count": "0"}}, request=req)
        if "arxiv.org" in url:
            return httpx.Response(200, content=b'<feed xmlns="http://www.w3.org/2005/Atom"/>', request=req)
        raise AssertionError(f"unexpected: {url}")

    http = HTTPClient(http_settings, transport=httpx.MockTransport(handler), sleep=lambda _: None)
    monkeypatch.setattr(facade, "_shared_http", lambda: http)
    try:
        res_default = facade.search_papers('"small ORF"', sources=["openalex", "pubmed"])
        assert res_default["scope"] == "title_abstract"
        oa_default = next(p for u, p in seen if "openalex.org" in u)
        pm_default = next(p for u, p in seen if "esearch.fcgi" in u)
        assert oa_default["search.title_and_abstract"] == '"small ORF"'
        assert '"small ORF"[Title/Abstract]' in pm_default["term"]

        seen.clear()
        res_title = facade.search_papers('"small ORF"', sources=["openalex", "pubmed", "europe_pmc", "crossref", "arxiv"], scope="title")
        assert res_title["scope"] == "title"
        assert next(p for u, p in seen if "openalex.org" in u)["search.title"] == '"small ORF"'
        assert '"small ORF"[Title]' in next(p for u, p in seen if "esearch.fcgi" in u)["term"]
        assert 'TITLE:"small ORF"' in next(p for u, p in seen if "ebi.ac.uk" in u)["query"]
        assert next(p for u, p in seen if "crossref.org" in u)["query.title"] == "small ORF"
        assert 'ti:"small ORF"' in next(p for u, p in seen if "arxiv.org" in u)["search_query"]

        seen.clear()
        facade.search_papers("microprotein", sources=["openalex"], scope="semantic")
        assert next(p for u, p in seen if "openalex.org" in u)["search.semantic"] == "microprotein"
    finally:
        http.close()


def test_author_name_matching_tolerates_initials_accents_and_order():
    from researchlib.providers.utils import author_name_matches, parse_author_spec

    spec = parse_author_spec("Luis Pedro Coelho")
    assert spec.kind == "name" and spec.surname == "coelho" and spec.initials == "lp"
    assert author_name_matches("Luis Pedro Coelho", spec)
    assert author_name_matches("Luis P Coelho", spec)
    assert author_name_matches("Coelho LP", spec)
    assert author_name_matches("Coelho, Luis Pedro", spec)
    assert author_name_matches("L. Coelho", spec)
    assert not author_name_matches("Maria Coelho", spec)
    assert not author_name_matches("Luis M Coelho", spec)

    accented = parse_author_spec("César de la Fuente-Núñez")
    assert author_name_matches("Cesar de la Fuente-Nunez", accented)

    assert parse_author_spec("https://orcid.org/0000-0002-9280-7885").kind == "orcid"
    assert parse_author_spec("0000-0002-9280-7885").value == "0000-0002-9280-7885"
    assert parse_author_spec("openalex:A5023888391").kind == "openalex"
    assert parse_author_spec("A5023888391").value == "A5023888391"


def test_author_only_orcid_openalex_id_and_role_filtering(monkeypatch, http_settings):
    import httpx
    from researchlib import app as facade
    from researchlib.http import HTTPClient
    from researchlib.models import Author

    seen = []

    def handler(req):
        url = str(req.url)
        seen.append((url, dict(req.url.params)))
        if "openalex.org" in url:
            return httpx.Response(200, json={
                "results": [
                    {
                        "id": "https://openalex.org/W1",
                        "title": "Microprotein atlas",
                        "publication_year": 2025,
                        "publication_date": "2025-10-01",
                        "authorships": [
                            {"author": {"display_name": "Alice Smith"}, "is_corresponding": False},
                            {"author": {"display_name": "Luis P Coelho", "orcid": "https://orcid.org/0000-0002-9280-7885"}, "is_corresponding": True},
                        ],
                    },
                    {
                        "id": "https://openalex.org/W2",
                        "title": "Middle author consortium paper",
                        "publication_year": 2025,
                        "publication_date": "2025-11-01",
                        "authorships": [
                            {"author": {"display_name": "First Person"}, "is_corresponding": False},
                            {"author": {"display_name": "Luis P Coelho", "orcid": "https://orcid.org/0000-0002-9280-7885"}, "is_corresponding": False},
                            {"author": {"display_name": "Last Person"}, "is_corresponding": True},
                        ],
                    },
                ],
                "meta": {"count": 2},
            }, request=req)
        if "crossref.org" in url:
            return httpx.Response(200, json={"message": {"items": [], "next-cursor": None}}, request=req)
        if "ebi.ac.uk" in url:
            return httpx.Response(200, json={"resultList": {"result": []}}, request=req)
        if "esearch.fcgi" in url:
            return httpx.Response(200, json={"esearchresult": {"idlist": [], "count": "0"}}, request=req)
        if "arxiv.org" in url:
            return httpx.Response(200, content=b'<feed xmlns="http://www.w3.org/2005/Atom"/>', request=req)
        raise AssertionError(f"unexpected: {url}")

    http = HTTPClient(http_settings, transport=httpx.MockTransport(handler), sleep=lambda _: None)
    monkeypatch.setattr(facade, "_shared_http", lambda: http)
    try:
        # 1. Author-only search defaults to sort="recent" and filters by last/corresponding author role
        res = facade.search_papers(author="Luis Pedro Coelho", author_role="last", sources=["openalex", "pubmed", "europe_pmc"])
        assert res["status"] == "ok" and res["sort"] == "recent"
        assert [r["title"] for r in res["results"]] == ["Microprotein atlas"]
        oa_params = next(p for u, p in seen if "openalex.org" in u)
        assert "search.title_and_abstract" not in oa_params
        assert "raw_author_name.search:Luis Pedro Coelho" in oa_params["filter"]
        pm_params = next(p for u, p in seen if "esearch.fcgi" in u)
        assert '"Luis Pedro Coelho"[LASTAU]' in pm_params["term"]

        # 2. ORCID routes cleanly across providers and skips arXiv
        seen.clear()
        res_orcid = facade.search_papers("microprotein", author="0000-0002-9280-7885")
        assert "arxiv" not in res_orcid["sources"]
        assert "authorships.author.orcid:0000-0002-9280-7885" in next(p for u, p in seen if "openalex.org" in u)["filter"]
        assert 'AUTHORID:"0000-0002-9280-7885"' in next(p for u, p in seen if "ebi.ac.uk" in u)["query"]
        assert "orcid:0000-0002-9280-7885" in next(p for u, p in seen if "crossref.org" in u)["filter"]
        assert '"0000-0002-9280-7885"[auid]' in next(p for u, p in seen if "esearch.fcgi" in u)["term"]

        # 3. OpenAlex Author ID restricts providers to openalex only
        seen.clear()
        res_oa = facade.search_papers(author="A5023888391")
        assert res_oa["sources"] == ["openalex"]
        assert "authorships.author.id:A5023888391" in seen[0][1]["filter"]

        # 4. Co-authored (author_match="all") keeps only papers with BOTH authors
        seen.clear()
        res_co = facade.search_papers(
            author=["Alice Smith", "Luis Pedro Coelho"], author_match="all", sources=["openalex"]
        )
        assert [r["title"] for r in res_co["results"]] == ["Microprotein atlas"]
    finally:
        http.close()
