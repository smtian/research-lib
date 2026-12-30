import gzip
import json

import httpx

from researchlib.http import HTTPClient
from researchlib.models import SearchFilters
from researchlib.providers.arxiv import ArxivProvider
from researchlib.providers.biorxiv import BioRxivProvider
from researchlib.providers.crossref import CrossrefProvider
from researchlib.providers.openalex import OpenAlexProvider, restore_abstract
from researchlib.providers.pubmed import PubMedProvider


def client(settings, handler):
    return HTTPClient(settings, transport=httpx.MockTransport(handler), sleep=lambda _: None)


def test_openalex_abstract_and_cursor(http_settings):
    assert restore_abstract({"world": [1], "hello": [0]}) == "hello world"
    def handler(request):
        return httpx.Response(200, json={
            "results": [{
                "id": "https://openalex.org/W1",
                "title": "T",
                "doi": "https://doi.org/10.48550/arXiv.2501.12345",
                "ids": {
                    "pmid": "https://pubmed.ncbi.nlm.nih.gov/21551138",
                    "pmcid": "https://www.ncbi.nlm.nih.gov/pmc/articles/3106190",
                },
                "abstract_inverted_index": {"A": [0]},
            }],
            "meta": {"next_cursor": "next"},
        }, request=request)
    page = OpenAlexProvider(client(http_settings, handler)).discover("protein", SearchFilters())
    rec = page.records[0]
    assert rec.abstract == "A" and page.next_cursor == "next"
    assert rec.pmid == "21551138" and rec.pmcid == "PMC3106190" and rec.arxiv_id == "2501.12345"


def test_pubmed_multisection_xml(http_settings):
    xml = b'''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>31696235</PMID><Article>
    <Journal><JournalIssue><PubDate><Year>2020</Year><Month>Jan</Month><Day>08</Day></PubDate></JournalIssue>
    <Title>Nucleic acids research</Title></Journal>
    <ArticleTitle>MGnify: the microbiome analysis resource in 2020.</ArticleTitle>
    <Abstract><AbstractText Label="A">One</AbstractText><AbstractText Label="B">Two</AbstractText></Abstract>
    </Article></MedlineCitation><PubmedData>
    <ArticleIdList>
      <ArticleId IdType="pubmed">31696235</ArticleId>
      <ArticleId IdType="doi">10.1093/nar/gkz1035</ArticleId>
      <ArticleId IdType="pmc">PMC6943065</ArticleId>
    </ArticleIdList>
    <ReferenceList><Reference><ArticleIdList>
      <ArticleId IdType="doi">10.1101/602110</ArticleId>
      <ArticleId IdType="pmc">PMC9999999</ArticleId>
    </ArticleIdList></Reference></ReferenceList>
    </PubmedData></PubmedArticle></PubmedArticleSet>'''
    def handler(request):
        if request.url.path.endswith("esearch.fcgi"):
            return httpx.Response(200, json={"esearchresult": {"idlist": ["31696235"], "count": "1"}}, request=request)
        return httpx.Response(200, content=xml, request=request)
    record = PubMedProvider(client(http_settings, handler)).discover("MGnify", SearchFilters()).records[0]
    assert record.doi == "10.1093/nar/gkz1035"
    assert record.pmcid == "PMC6943065"
    assert record.published_date == "2020-01-08"
    assert record.abstract == "A: One\nB: Two"


def test_crossref_venue_incremental_filter(http_settings):
    def handler(request):
        assert request.url.path == "/works"
        assert "issn:1367-4811" in request.url.params["filter"]
        assert "from-index-date:2026-11-10" in request.url.params["filter"]
        return httpx.Response(200, json={"message": {"items": [], "next-cursor": None}}, request=request)
    page = CrossrefProvider(client(http_settings, handler)).track_venue(
        "1367-4811", "2026-11-01", "2026-11-12", from_index_date="2026-11-10"
    )
    assert page.done


def test_crossref_track_venue_uses_works_endpoint_with_multi_issn_filter(http_settings):
    """Regression: Cell's electronic ISSN 1097-4172 404s on /journals/{issn}/works; use /works?filter=issn:..."""
    seen: list[tuple[str, dict[str, str]]] = []

    def handler(request):
        seen.append((request.url.path, dict(request.url.params)))
        return httpx.Response(200, json={"message": {"items": [], "total-results": 0}}, request=request)

    http = client(http_settings, handler)
    try:
        page = CrossrefProvider(http, 20).track_venue(
            ["0092-8674", "1097-4172"], "2026-12-24", "2026-12-30"
        )
    finally:
        http.close()

    assert page.done
    assert len(seen) == 1
    path, params = seen[0]
    assert path == "/works"
    assert "issn:0092-8674" in params["filter"]
    assert "issn:1097-4172" in params["filter"]
    assert params["sort"] == "published" and params["order"] == "desc" and params["offset"] == "0"


def test_arxiv_version_and_published_doi(http_settings):
    atom = b'''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom"><entry>
    <id>http://arxiv.org/abs/2601.00001v2</id><published>2026-01-01T00:00:00Z</published><title>T</title><summary>A</summary>
    <arxiv:doi>10.1/final</arxiv:doi></entry></feed>'''
    provider = ArxivProvider(client(http_settings, lambda req: httpx.Response(200, content=atom, request=req)), page_size=1)
    record = provider.discover("all:protein", SearchFilters()).records[0]
    assert record.arxiv_id == "2601.00001" and record.preprint_version == "2"
    assert record.published_doi == "10.1/final" and record.doi is None


def test_biorxiv_publication_link(http_settings):
    def handler(request):
        body = ({"messages": [{"total": "1"}], "collection": [{"preprint_doi": "10.1101/x", "published_doi": "10.1/y"}]}
                if "/pubs/" in request.url.path else
                {"messages": [{"total": "1"}], "collection": [{"doi": "10.1101/x", "version": "2", "title": "T"}]})
        return httpx.Response(200, json=body, request=request)
    provider = BioRxivProvider(client(http_settings, handler))
    record = provider.discover("", SearchFilters(start_date="2026-01-01", end_date="2026-01-01")).records[0]
    links, _ = provider.publication_links("2026-01-01", "2026-01-01")
    assert record.preprint_version == "2" and links[0].published_doi == "10.1/y"



def test_crossref_doi_lookup_twice_with_gzip_cache(http_settings):
    """Regression for lookup_doi failing on a cached gzipped Crossref reply."""
    payload = {"message": {
        "DOI": "10.64898/2026.09.29.755517",
        "title": ["Example DOI response"],
        "author": [],
        "published": {"date-parts": [[2026, 9, 29]]},
    }}
    raw = gzip.compress(json.dumps(payload).encode())
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, content=raw, headers={
            "Content-Type": "application/json", "Content-Encoding": "gzip",
        }, request=request)

    http = client(http_settings, handler)
    provider = CrossrefProvider(http, 1)
    ids = [{"doi": "10.64898/2026.09.29.755517"}]
    try:
        first = provider.enrich(ids)
        second = provider.enrich(ids)
        assert first[0].doi == second[0].doi == "10.64898/2026.09.29.755517"
        assert calls == 1
    finally:
        http.close()


def test_crossref_recent_and_track_venue_never_mix_cursor_and_sort_published(http_settings):
    """Crossref rejects combining cursor=* with sort=published (400 sort-criteria-incompatible-with-cursor)."""
    seen: list[dict[str, str]] = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, json={"message": {"items": [], "total-results": 0}}, request=request)

    http = client(http_settings, handler)
    provider = CrossrefProvider(http, 20)
    try:
        provider.discover("microprotein", SearchFilters(sort="recent"))
        provider.track_venue("0028-0836", "2026-12-20", "2026-12-27")
        provider.discover("microprotein", SearchFilters(sort="relevance"))
    finally:
        http.close()

    assert seen[0]["sort"] == "published" and "offset" in seen[0] and "cursor" not in seen[0]
    assert seen[1]["sort"] == "published" and "offset" in seen[1] and "cursor" not in seen[1]
    assert seen[2]["cursor"] == "*" and "sort" not in seen[2]


def test_arxiv_sends_polite_user_agent(http_settings, monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "researcher@example.org")
    seen_ua: list[str] = []
    atom = b'<feed xmlns="http://www.w3.org/2005/Atom"></feed>'

    def handler(request):
        seen_ua.append(request.headers.get("User-Agent", ""))
        return httpx.Response(200, content=atom, request=request)

    http = client(http_settings, handler)
    try:
        ArxivProvider(http, page_size=5).discover("protein", SearchFilters())
    finally:
        http.close()

    assert seen_ua == ["researchlib/0.4 (mailto:researcher@example.org)"]


def test_clean_text_preserves_inequalities_inline_tags_and_block_spacing():
    from researchlib.providers.utils import clean_text

    # Must not eat "< 0.05 and n >" when unescaping &lt;/&gt; or handling raw inequalities
    assert clean_text("Genes with p &lt; 0.05 and n &gt; 10 in vivo") == "Genes with p < 0.05 and n > 10 in vivo"
    assert clean_text("Thresholds x < 1 and y > 2") == "Thresholds x < 1 and y > 2"
    # Inline tags should not inject spurious spaces inside chemical/species tokens
    assert clean_text("Role of H<sub>2</sub>O in <i>E. coli</i> <scp>DNA</scp> repair") == "Role of H2O in E. coli DNA repair"
    # Block tags should separate adjacent text cleanly
    assert clean_text("<jats:p>First sentence.</jats:p><jats:p>Second sentence.</jats:p>") == "First sentence. Second sentence."
    # Embedded newlines/tabs/CR collapse to single spaces
    assert clean_text("Line one\r\n\tLine two") == "Line one Line two"


def test_crossref_requests_subtitle_and_composes_clean_title(http_settings):
    seen_selects: list[str] = []

    def handler(request):
        seen_selects.append(request.url.params.get("select", ""))
        payload = {
            "message": {
                "total-results": 2,
                "items": [
                    {
                        "DOI": "10.1038/s41586-026-00001-1",
                        "title": ["AlphaFold <i>3</i>"],
                        "subtitle": ["Accurate structure prediction of H<sub>2</sub>O interactions"],
                        "container-title": ["Nature\n"],
                        "type": "journal-article",
                        "published": {"date-parts": [[2026, 12, 20]]},
                    },
                    {
                        "DOI": "10.1038/s41586-026-00002-2",
                        "title": ["Already Complete: The Full Subtitle"],
                        "subtitle": ["The Full Subtitle"],
                        "container-title": ["Nature"],
                        "type": "journal-article",
                        "published": {"date-parts": [[2026, 12, 21]]},
                    },
                ],
            }
        }
        return httpx.Response(200, json=payload, request=request)

    http = client(http_settings, handler)
    provider = CrossrefProvider(http, 20)
    try:
        page1 = provider.discover("alphafold", SearchFilters(sort="relevance"))
        page2 = provider.track_venue(["0028-0836"], "2026-12-15", "2026-12-25")
    finally:
        http.close()

    assert all("subtitle" in s.split(",") for s in seen_selects)
    assert page1.records[0].title == "AlphaFold 3: Accurate structure prediction of H2O interactions"
    assert page1.records[0].journal == "Nature"
    assert page1.records[1].title == "Already Complete: The Full Subtitle"
    assert page2.records[0].title == "AlphaFold 3: Accurate structure prediction of H2O interactions"


def test_openalex_europe_pmc_biorxiv_clean_titles(http_settings):
    from researchlib.providers.biorxiv import BioRxivProvider
    from researchlib.providers.europe_pmc import EuropePMCProvider
    from researchlib.providers.openalex import OpenAlexProvider

    oa_rec = OpenAlexProvider(client(http_settings, lambda r: httpx.Response(200)), 5)._parse(
        {"id": "https://openalex.org/W1", "title": "<i>Escherichia coli</i>\nH<sub>2</sub>O &amp; p &lt; 0.05"},
        rank=1,
    )
    assert oa_rec.title == "Escherichia coli H2O & p < 0.05"

    epmc_rec = EuropePMCProvider(client(http_settings, lambda r: httpx.Response(200)), 5)._parse(
        {"id": "1", "source": "MED", "title": "Role of <i>TP53</i>\tin cancer"},
        rank=1,
    )
    assert epmc_rec.title == "Role of TP53 in cancer"

    bio_rec = BioRxivProvider(client(http_settings, lambda r: httpx.Response(200)), server="biorxiv")._parse(
        {"doi": "10.1101/2026.01.01.1", "title": "Single-cell\r\n<i>RNA-seq</i> &amp; ATAC-seq"},
        rank=1,
    )
    assert bio_rec.title == "Single-cell RNA-seq & ATAC-seq"


def test_crossref_soft_filters_avoid_sort_published_while_strict_filters_keep_it(http_settings):
    seen: list[dict[str, str]] = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, json={"message": {"items": [], "total-results": 0}}, request=request)

    http = client(http_settings.model_copy(update={"memory_cache_ttl_seconds": 0}), handler)
    provider = CrossrefProvider(http, 20)
    try:
        # Soft author name (author-only and query + author): never combine query.author with sort=published
        provider.discover("", SearchFilters(author="Beiheng Guo", sort="recent"))
        provider.discover("", SearchFilters(author="Beiheng Guo", sort="balanced"))
        provider.discover("microprotein", SearchFilters(author="Beiheng Guo", sort="recent"))
        # Soft unverified venue name (without venue_issns): never combine query.container-title with sort=published
        provider.discover("microprotein", SearchFilters(venue="Some Unverified Journal", sort="recent"))
        # Strict ORCID (author-only): safe to use sort=published + offset in both recent and balanced
        provider.discover("", SearchFilters(author="0000-0002-9280-7885", sort="recent"))
        provider.discover("", SearchFilters(author="0000-0002-9280-7885", sort="balanced"))
        # Strict ISSN filter: safe to use sort=published + offset in recent
        provider.discover("microprotein", SearchFilters(venue="Nature", venue_issns=["0028-0836"], sort="recent"))
    finally:
        http.close()

    # Soft filters: cursor pagination, no sort=published
    for idx in (0, 1, 2, 3):
        assert seen[idx].get("cursor") == "*", f"case {idx} should use cursor pagination: {seen[idx]}"
        assert "sort" not in seen[idx], f"case {idx} must not use sort=published: {seen[idx]}"
        assert "offset" not in seen[idx]

    # Strict filters: offset pagination + sort=published&order=desc
    for idx in (4, 5, 6):
        assert seen[idx].get("sort") == "published", f"case {idx} should sort=published: {seen[idx]}"
        assert seen[idx].get("order") == "desc"
        assert "offset" in seen[idx] and "cursor" not in seen[idx]


def test_pubmed_author_initials_fallback_and_sort_guard(http_settings):
    from researchlib.providers.pubmed import PubMedProvider

    seen: list[dict[str, str]] = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, json={"esearchresult": {"count": "0", "idlist": []}}, request=request)

    http = client(http_settings.model_copy(update={"memory_cache_ttl_seconds": 0}), handler)
    pm = PubMedProvider(http, 20)
    try:
        # 0, 1, 2: Full given name + 1-letter initial -> exact [FAU] only (no "guo b"[AU]), safe pub_date
        pm.discover("", SearchFilters(author="Beiheng Guo", sort="recent"))
        pm.discover("", SearchFilters(author="Beiheng Guo", sort="balanced"))
        pm.discover("crispr", SearchFilters(author="Beiheng Guo", sort="recent"))
        # 3: First author role with 1-letter full name -> exact [1AU] only
        pm.discover("", SearchFilters(author="Beiheng Guo", author_role="first", sort="recent"))
        # 4, 5, 6: 2-letter initials -> keeps [AU] fallback, guards upstream sort to relevance
        pm.discover("", SearchFilters(author="Luis Pedro Coelho", sort="recent"))
        pm.discover("", SearchFilters(author="Luis Pedro Coelho", sort="balanced"))
        pm.discover("microbial", SearchFilters(author="Luis Pedro Coelho", sort="recent"))
        # 7: Initial-only input ("B Guo") -> keeps "guo b"[AU] fallback, guards upstream sort to relevance
        pm.discover("", SearchFilters(author="B Guo", sort="recent"))
        # 8, 9: Strict ORCID -> pub_date in both recent and balanced (author-only)
        pm.discover("", SearchFilters(author="0000-0002-9280-7885", sort="recent"))
        pm.discover("", SearchFilters(author="0000-0002-9280-7885", sort="balanced"))
    finally:
        http.close()

    for idx in (0, 1, 2):
        assert '"Beiheng Guo"[FAU]' in seen[idx]["term"]
        assert '"guo b"[AU]' not in seen[idx]["term"]
        assert seen[idx]["sort"] == "pub_date"

    assert '"Beiheng Guo"[1AU]' in seen[3]["term"]
    assert '"guo b"[1AU]' not in seen[3]["term"]
    assert seen[3]["sort"] == "pub_date"

    for idx in (4, 5, 6):
        assert '"Luis Pedro Coelho"[FAU]' in seen[idx]["term"]
        assert '"coelho lp"[AU]' in seen[idx]["term"]
        assert seen[idx]["sort"] == "relevance"

    assert '"guo b"[AU]' in seen[7]["term"]
    assert seen[7]["sort"] == "relevance"

    assert '"0000-0002-9280-7885"[auid]' in seen[8]["term"] and seen[8]["sort"] == "pub_date"
    assert '"0000-0002-9280-7885"[auid]' in seen[9]["term"] and seen[9]["sort"] == "pub_date"


def test_author_only_balanced_and_recent_consistent_upstream_and_counts(http_settings):
    from researchlib.config import Settings
    from researchlib.providers import ProviderRegistry
    from researchlib.providers.europe_pmc import EuropePMCProvider
    from researchlib.providers.openalex import OpenAlexProvider
    from researchlib.providers.pubmed import PubMedProvider
    from researchlib.service import SearchService

    captured: dict[str, list[dict[str, str]]] = {
        "openalex": [],
        "europe_pmc": [],
        "pubmed": [],
        "crossref": [],
        "arxiv": [],
    }

    def handler(request):
        host = request.url.host
        params = dict(request.url.params)
        if "openalex.org" in host:
            captured["openalex"].append(params)
            if "/sources" in request.url.path:
                return httpx.Response(200, json={"results": []}, request=request)
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "https://openalex.org/W1",
                            "doi": "https://doi.org/10.1000/bg-1",
                            "title": "Older High-Citation Paper",
                            "publication_year": 2020,
                            "publication_date": "2020-05-01",
                            "cited_by_count": 500,
                            "authorships": [{"author": {"display_name": "Beiheng Guo"}}],
                            "primary_location": {"source": {"display_name": "Nature"}},
                        },
                        {
                            "id": "https://openalex.org/W2",
                            "doi": "https://doi.org/10.1000/bg-2",
                            "title": "Newest Paper",
                            "publication_year": 2026,
                            "publication_date": "2026-11-01",
                            "cited_by_count": 1,
                            "authorships": [{"author": {"display_name": "Beiheng Guo"}}],
                            "primary_location": {"source": {"display_name": "Cell"}},
                        },
                    ],
                    "meta": {"next_cursor": None},
                },
                request=request,
            )
        if "ebi.ac.uk" in host:
            captured["europe_pmc"].append(params)
            return httpx.Response(200, json={"resultList": {"result": []}}, request=request)
        if "ncbi.nlm.nih.gov" in host:
            captured["pubmed"].append(params)
            return httpx.Response(200, json={"esearchresult": {"count": "0", "idlist": []}}, request=request)
        if "crossref.org" in host:
            captured["crossref"].append(params)
            # Simulate Crossref returning Beiheng Guo only when relevance-sorted (no sort=published),
            # and returning unrelated "Wei Guo" papers when sort=published is used.
            if params.get("sort") == "published":
                items = [
                    {
                        "DOI": f"10.1000/other-guo-{i}",
                        "title": [f"Unrelated Guo Paper {i}"],
                        "author": [{"given": "Wei", "family": "Guo"}],
                        "published": {"date-parts": [[2026, 12, 1]]},
                        "type": "journal-article",
                    }
                    for i in range(25)
                ]
            else:
                items = [
                    {
                        "DOI": "10.1000/bg-3",
                        "title": "Crossref Only Beiheng Guo Paper",
                        "author": [{"given": "Beiheng", "family": "Guo"}],
                        "published": {"date-parts": [[2024, 3, 15]]},
                        "type": "journal-article",
                    }
                ]
                items[0]["title"] = [items[0]["title"]]
            return httpx.Response(200, json={"message": {"items": items, "total-results": len(items)}}, request=request)
        if "arxiv.org" in host:
            captured["arxiv"].append(params)
            return httpx.Response(200, content=b'<feed xmlns="http://www.w3.org/2005/Atom"></feed>', request=request)
        raise AssertionError(f"unexpected host: {host}")

    no_cache = http_settings.model_copy(update={"memory_cache_ttl_seconds": 0})
    http = client(no_cache, handler)
    try:
        registry = ProviderRegistry()
        registry.register(OpenAlexProvider(http, 20, venue_metrics=False))
        registry.register(EuropePMCProvider(http, 20))
        registry.register(PubMedProvider(http, 20))
        registry.register(CrossrefProvider(http, 20))
        registry.register(ArxivProvider(http, 20, min_interval=0.0))

        svc = SearchService(registry, Settings())
        res_recent = svc.search(None, sort="recent", result_limit=10, filters=SearchFilters(author="Beiheng Guo"))
        res_balanced = svc.search(None, sort="balanced", result_limit=10, filters=SearchFilters(author="Beiheng Guo"))

        # Citations mode still preserves citation-first upstream sort on OpenAlex and Europe PMC
        svc.search(None, sort="citations", result_limit=10, filters=SearchFilters(author="Beiheng Guo"))
    finally:
        http.close()

    # Every provider sends identical upstream sort params for author-only recent vs balanced
    assert captured["openalex"][0].get("sort") == captured["openalex"][1].get("sort") == "publication_date:desc"
    assert captured["europe_pmc"][0].get("sort") == captured["europe_pmc"][1].get("sort") == "P_PDATE_D desc"
    assert captured["pubmed"][0].get("sort") == captured["pubmed"][1].get("sort") == "pub_date"
    assert captured["crossref"][0].get("sort") == captured["crossref"][1].get("sort") is None
    assert captured["arxiv"][0].get("sortBy") == captured["arxiv"][1].get("sortBy") == "submittedDate"

    # Citations mode keeps upstream citation sort
    assert captured["openalex"][2].get("sort") == "cited_by_count:desc"
    assert captured["europe_pmc"][2].get("sort") == "CITED desc"

    # Identical candidate pool and counts between recent and balanced (all 3 Beiheng Guo papers found)
    assert res_recent.unique_candidates == res_balanced.unique_candidates == 3
    assert res_recent.returned == res_balanced.returned == 3
    # Recent puts 2026 paper first
    assert res_recent.results[0].paper.title == "Newest Paper"

