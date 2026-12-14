import httpx

from researchlib.config import HTTPSettings, Settings
from researchlib.details import DetailsService, compact_paper
from researchlib.http import HTTPClient, RequestBudgetExceeded
from researchlib.merge import merge_records
from researchlib.models import DiscoveryPage, PaperRecord, SearchFilters
from researchlib.providers.arxiv import ArxivProvider
from researchlib.providers.base import Provider, ProviderRegistry
from researchlib.providers.crossref import CrossrefProvider
from researchlib.providers.openalex import OpenAlexProvider
from researchlib.providers.pubmed import PubMedProvider
from researchlib.query import arxiv_query, europe_pmc_query, plain_query
from researchlib.ranking import query_terms, rank_records
from researchlib.service import SearchService


def test_transitive_merge_join_doi_pmid():
    records = [
        PaperRecord(title="Model A", doi="10.1000/x", source="a"),
        PaperRecord(title="Model A", pmid="1234", source="b"),
        PaperRecord(title="Model A", doi="10.1000/x", pmid="1234", source="c"),
    ]
    groups = merge_records(records)
    assert len(groups) == 1
    assert groups[0].sources == ["a", "b", "c"]


def test_conflicting_identifiers_do_not_merge():
    records = [
        PaperRecord(title="Same title", doi="10.1000/a", pmid="1234", source="a"),
        PaperRecord(title="Same title", doi="10.1000/b", pmid="1234", source="b"),
    ]
    assert len(merge_records(records)) == 2


def test_merge_preserves_citation_count_and_links_preprint_published_doi():
    # PubMed arrives before OpenAlex: citation_count must still be preserved!
    records = [
        PaperRecord(title="Preprint study", arxiv_id="2501.00001", published_doi="10.1038/pub1", publication_status="preprint", source="arxiv"),
        PaperRecord(title="Preprint study", doi="10.1038/pub1", journal="Nature", publication_status="published", source="pubmed"),
        PaperRecord(title="Preprint study", doi="10.1038/pub1", openalex_id="W99", citation_count=88, publication_status="published", source="openalex"),
    ]
    groups = merge_records(records)
    assert len(groups) == 1
    merged = groups[0].paper
    assert merged.doi == "10.1038/pub1"
    assert merged.arxiv_id == "2501.00001"
    assert merged.citation_count == 88
    assert merged.publication_status == "published"
    assert merged.journal == "Nature"


def test_merge_normalizes_openalex_bare_pmcid_and_merges_with_pubmed():
    """Regression: OpenAlex bare PMCID ('3106190') must not conflict with PubMed ('PMC3106190')."""
    from researchlib.models import Author

    records = [
        PaperRecord(
            title="Identification of prokaryotic small proteins using a comparative genomic approach.",
            authors=[Author(name="Josue Samayoa"), Author(name="Fitnat H Yildiz"), Author(name="Kevin Karplus")],
            year=2011,
            journal="Bioinformatics (Oxford, England)",
            doi="10.1093/bioinformatics/btr275",
            pmid="21551138",
            pmcid="PMC3106190",
            url="https://pubmed.ncbi.nlm.nih.gov/21551138/",
            source="pubmed",
        ),
        PaperRecord(
            title="Identification of prokaryotic small proteins using a comparative genomic approach",
            authors=[Author(name="Josue A. Samayoa"), Author(name="Fitnat H. Yildiz"), Author(name="Kevin J. Karplus")],
            year=2011,
            journal="Bioinformatics",
            doi="10.1093/bioinformatics/btr275",
            pmid="https://pubmed.ncbi.nlm.nih.gov/21551138",
            pmcid="https://www.ncbi.nlm.nih.gov/pmc/articles/3106190",
            openalex_id="W2123456789",
            citation_count=120,
            url="https://doi.org/10.1093/bioinformatics/btr275",
            source="openalex",
        ),
    ]
    groups = merge_records(records)
    assert len(groups) == 1
    merged = groups[0].paper
    assert merged.pmcid == "PMC3106190"
    assert merged.pmid == "21551138"
    assert merged.title == "Identification of prokaryotic small proteins using a comparative genomic approach"
    assert merged.journal == "Bioinformatics"
    assert merged.authors[0].name == "Josue A. Samayoa"
    assert merged.citation_count == 120


def test_merge_links_arxiv_and_openalex_datacite_doi_and_disjoint_fallback():
    from researchlib.models import Author

    # arXiv + OpenAlex DataCite DOI (10.48550/arxiv.*) + published journal DOI all merge into 1!
    records = [
        PaperRecord(
            title="Protein language models for small ORF discovery",
            authors=[Author(name="Alice Smith")],
            year=2025,
            arxiv_id="2501.12345v2",
            published_doi="10.1093/bioinformatics/btae999",
            publication_status="preprint",
            source="arxiv",
        ),
        PaperRecord(
            title="Protein language models for small ORF discovery",
            authors=[Author(name="Alice Smith")],
            year=2025,
            doi="10.48550/arxiv.2501.12345",
            openalex_id="W777",
            citation_count=14,
            publication_status="preprint",
            source="openalex",
        ),
        PaperRecord(
            title="Protein language models for small ORF discovery",
            authors=[Author(name="Alice Smith")],
            year=2025,
            doi="10.1093/bioinformatics/btae999",
            journal="Bioinformatics",
            publication_status="published",
            source="crossref",
        ),
    ]
    groups = merge_records(records)
    assert len(groups) == 1
    merged = groups[0].paper
    assert merged.doi == "10.1093/bioinformatics/btae999"
    assert merged.arxiv_id == "2501.12345"
    assert merged.openalex_id == "W777"
    assert merged.citation_count == 14
    assert merged.publication_status == "published"

    # Disjoint ID schemes (openalex_id only vs arxiv_id only) merge via normalized title + surname + year
    disjoint = [
        PaperRecord(
            title="Comparative genomic analysis of microproteins in bacteria",
            authors=[Author(name="Samayoa JA")],
            year=2024,
            openalex_id="W888",
            source="openalex",
        ),
        PaperRecord(
            title="Comparative genomic analysis of microproteins in bacteria.",
            authors=[Author(name="Josue A. Samayoa")],
            year=2024,
            arxiv_id="2405.00001",
            source="arxiv",
        ),
    ]
    merged_disjoint = merge_records(disjoint)
    assert len(merged_disjoint) == 1
    assert merged_disjoint[0].paper.authors[0].name == "Josue A. Samayoa"


def test_bibtex_citekey_uses_first_author_surname_and_clean_formatting():
    from researchlib.formatting import format_bibtex
    from researchlib.providers.utils import author_surname

    assert author_surname("Josue A. Samayoa") == "samayoa"
    assert author_surname("Samayoa, Josue") == "samayoa"
    assert author_surname("Samayoa JA") == "samayoa"
    assert author_surname("Hans Müller") == "muller"

    bib = format_bibtex([
        {
            "title": "Identification of prokaryotic small proteins using a comparative genomic approach.",
            "authors": [{"name": "Josue A. Samayoa"}, {"name": "Fitnat H. Yildiz"}, {"name": "Kevin J. Karplus"}],
            "journal": "Nature Ecology & Evolution",
            "year": 2011,
            "doi": "10.1093/bioinformatics/btr275",
            "url": "https://doi.org/10.1093/bioinformatics/btr275",
        }
    ])
    assert "@article{samayoa2011identification," in bib
    assert "title = {{Identification of prokaryotic small proteins using a comparative genomic approach}}" in bib
    assert "journal = {Nature Ecology \\& Evolution}" in bib


def test_rank_does_not_reward_excluded_terms():
    terms = query_terms(['microprotein NOT ("small cell lung cancer")'])
    assert terms == ["microprotein"]
    papers = merge_records([
        PaperRecord(title="microprotein study", source="a"),
        PaperRecord(title="lung cancer", source="b"),
    ])
    ranked = rank_records(papers, ['microprotein NOT ("small cell lung cancer")'])
    assert ranked[0].paper.title == "microprotein study"
    assert ranked[1].keyword_score == 0


def test_cross_provider_query_adapters():
    from researchlib.query import matches_boolean_query, openalex_query

    query = '(microprotein OR "small ORF") AND (coding potential) NOT ("lung cancer")'
    assert "lung" not in plain_query(query)
    assert openalex_query(query) == '(microprotein OR "small ORF") AND (coding potential) NOT ("lung cancer")'
    assert "ANDNOT" in arxiv_query(query)
    assert 'all:"small ORF"' in arxiv_query(query)
    assert "AND NOT" in europe_pmc_query(query)
    assert matches_boolean_query("A small ORF with coding potential in bacteria", query) is True
    assert matches_boolean_query("A small ORF in lung cancer with coding potential", query) is False
    assert matches_boolean_query("MGnify update 2026", '(("gene catalog") AND microbial) OR (GMGC OR MGnify)') is True
    assert matches_boolean_query("Unrelated plant gene catalog", '(("gene catalog") AND microbial) OR (GMGC OR MGnify)') is False


def test_normalize_doi_rejects_random_text():
    from researchlib.providers.utils import normalize_doi
    assert normalize_doi("hello world") is None
    assert normalize_doi("https://doi.org/10.1234/ABC.") == "10.1234/abc"


def test_pubmed_year_filters_and_relevance_sort():
    seen = []

    def handler(req):
        seen.append(dict(req.url.params))
        return httpx.Response(200, json={"esearchresult": {"idlist": [], "count": "0"}}, request=req)

    http = HTTPClient(HTTPSettings(), transport=httpx.MockTransport(handler))
    PubMedProvider(http).discover("microprotein", SearchFilters(from_year=2020, to_year=2025))
    assert seen[0]["mindate"] == "2020-01-01"
    assert seen[0]["maxdate"] == "2025-12-31"
    assert seen[0]["sort"] == "relevance"
    http.close()


def test_openalex_paging_without_api_key(monkeypatch):
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    seen = []

    def handler(req):
        seen.append(dict(req.url.params))
        return httpx.Response(200, json={
            "results": [{"title": "A", "id": "https://openalex.org/W42"}],
            "meta": {"count": 75, "next_cursor": "key-required"},
        }, request=req)

    http = HTTPClient(HTTPSettings(), transport=httpx.MockTransport(handler))
    provider = OpenAlexProvider(http, per_page=50)
    first = provider.discover("microprotein", SearchFilters())
    assert first.next_cursor == "p:2"
    provider.discover("microprotein", SearchFilters(), cursor="p:2")
    assert seen[1]["page"] == "2"
    assert "cursor" not in seen[1]
    http.close()


def test_openalex_enrich_preserves_full_doi(monkeypatch):
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    seen = []

    def handler(req):
        seen.append(req.url.path)
        return httpx.Response(200, json={"id": "https://openalex.org/W1", "doi": "10.1038/s41586-024-1", "title": "Full DOI"}, request=req)

    http = HTTPClient(HTTPSettings(), transport=httpx.MockTransport(handler))
    records = OpenAlexProvider(http).enrich([{"doi": "10.1038/s41586-024-1"}])
    assert seen == ["/works/https://doi.org/10.1038/s41586-024-1"]
    assert records[0].doi == "10.1038/s41586-024-1"
    http.close()


def test_openalex_semantic_filter_uses_supported_publication_year(monkeypatch):
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    params = []

    def handler(req):
        params.append(dict(req.url.params))
        return httpx.Response(200, json={"results": [], "meta": {}}, request=req)

    http = HTTPClient(HTTPSettings(), transport=httpx.MockTransport(handler))
    OpenAlexProvider(http).discover("microprotein", SearchFilters(semantic=True, from_year=2020, to_year=2025))
    assert params[0]["filter"] == "publication_year:>2019,publication_year:<2026"
    assert "search.semantic" in params[0]
    http.close()


def test_crossref_track_venue_sorts_newest_and_filters_articles():
    seen = []

    def handler(req):
        seen.append(dict(req.url.params))
        return httpx.Response(200, json={"message": {"items": [], "next-cursor": None}}, request=req)

    http = HTTPClient(HTTPSettings(), transport=httpx.MockTransport(handler))
    CrossrefProvider(http).track_venue("1367-4811", "2026-11-01", "2026-11-12", query="protein")
    assert seen[0]["sort"] == "published" and seen[0]["order"] == "desc"
    assert "type:journal-article" in seen[0]["filter"]
    assert seen[0]["query.bibliographic"] == "protein"
    http.close()


class CapturingProvider(Provider):
    name = "mock"
    per_page = 3

    def discover(self, query, filters, cursor=None, *, per_page=None):
        return DiscoveryPage(records=[
            PaperRecord(title=f"{query} out of range", year=2010, source="mock"),
            PaperRecord(title=f"{query} in range", year=2023, source="mock"),
        ], done=True, actual_query=query)

    def enrich(self, identifiers):
        return []


def test_local_year_filter_and_query_rank_positions():
    registry = ProviderRegistry()
    registry.register(CapturingProvider())
    result = SearchService(registry, Settings()).search(["alpha", "beta"], filters=SearchFilters(from_year=2020), candidate_limit=5)
    assert result.raw_candidates == 2
    assert all(hit.paper.year == 2023 for hit in result.results)
    assert all(hit.score >= 0 for hit in result.results)


def test_details_identifier_validation_and_bare_arxiv():
    svc = DetailsService(HTTPClient(HTTPSettings()))
    assert svc.classify("garbage") is None
    assert svc.classify("pmid:123") == ("pmid", "123")
    assert svc.classify("openalex:W123") == ("openalex", "W123")
    assert svc.classify("arxiv:2601.00001v2") == ("arxiv", "2601.00001")
    assert svc.classify("2601.00001v2") == ("arxiv", "2601.00001")
    assert svc.fetch([])["error"].startswith("provide 1")
    svc.http.close()


def test_compact_paper_omits_null_fields_and_keeps_citation_count():
    row = compact_paper(PaperRecord(title="T", doi="10.1/x", citation_count=9, source="openalex"))
    assert row["citation_count"] == 9
    assert all(v is not None for v in row.values())
    assert "pmid" not in row and "arxiv_id" not in row


def test_http_request_budget_rolls_over():
    fake_time = [100.0]
    count = [0]

    def handler(req):
        count[0] += 1
        return httpx.Response(200, json={"ok": count[0]}, request=req)

    settings = HTTPSettings(request_budget_per_source=1, request_budget_window_seconds=60)
    http = HTTPClient(settings, transport=httpx.MockTransport(handler), monotonic=lambda: fake_time[0])
    http.get("s", "https://example.test/a", cache=False)
    try:
        http.get("s", "https://example.test/b", cache=False)
    except RequestBudgetExceeded:
        pass
    else:
        assert False, "request budget must stop during the active window"
    fake_time[0] += 61
    http.get("s", "https://example.test/b", cache=False)
    assert count[0] == 2
    http.close()


def test_arxiv_topic_query_uses_relevance_order_and_category_filter():
    seen = []

    def handler(req):
        seen.append(dict(req.url.params))
        return httpx.Response(200, content=b'<feed xmlns="http://www.w3.org/2005/Atom"/>', request=req)

    http = HTTPClient(HTTPSettings(), transport=httpx.MockTransport(handler), sleep=lambda _: None)
    ArxivProvider(http).discover("microprotein", SearchFilters())
    assert seen[0]["sortBy"] == "relevance"
    ArxivProvider(http).discover("", SearchFilters(category="cs.LG,cs.AI", start_date="2026-11-01", end_date="2026-11-07"))
    assert "cat:cs.LG OR cat:cs.AI" in seen[1]["search_query"]
    assert seen[1]["sortBy"] == "submittedDate"
    http.close()


def test_or_expansion_is_not_flattened_to_overconstrained_query():
    from researchlib.query import plain_variants
    variants = plain_variants('(microprotein OR "small ORF" OR sORF) AND ("coding potential" OR translation) NOT ("lung cancer")')
    assert len(variants) == 4
    assert variants[0] == "microprotein coding potential"
    assert variants[1] == "small ORF translation"
    assert all("lung" not in variant for variant in variants)
