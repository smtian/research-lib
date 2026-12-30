# ResearchLib CLI Reference

English · [中文](CLI_ZH.md) · [MCP](MCP.md) · [Configuration](CONFIGURATION.md)

The `rlib` CLI sits directly on top of the core application facade (independent of the MCP SDK) and supports **`--format text|markdown|bibtex|json`**. In interactive terminals, networked commands show a live per-source spinner on `stderr` (cleared before output prints; disable with `RESEARCHLIB_NO_PROGRESS=1`).

## Interactive Mode & Language Selection

Run `rlib` with no arguments in a terminal (or `rlib interactive`) to launch the guided menu wizard:

```bash
rlib              # launches interactive mode in a TTY (prints help when piped)
rlib interactive  # explicitly launch interactive mode
```

On first launch (when `RESEARCHLIB_LANG` is unset), interactive mode prompts you to choose **English** or **中文 (简体)** and saves your choice to `~/.config/researchlib/.env`. You can switch languages at any time from the interactive main menu (`Language / 语言`) or via CLI:

```bash
rlib lang                    # show current language and where it is configured
rlib lang zh                 # set Simplified Chinese as default
rlib lang en                 # set English as default
rlib --lang zh search "CRISPR" -n 5   # override language for one run
```

In interactive mode you can search by keyword/author, pick presets from `watchlists.yml`, watch journals from `venues.yml`, inspect abstracts, explore citations, configure API keys (`rlib setup`), and copy the printed `CLI: rlib ...` command for scripting.

---

## 1. Multi-Source Search (`rlib search`)

Use `--explain` to print title matches, per-source ranks, keyword/BM25 scores, and the active sort order.

```bash
# Basic search (space-separated terms use implicit AND; defaults to title+abstract scope)
rlib search "protein language model"
rlib search '"protein language model"'          # exact contiguous phrase

# Boolean query (AND / OR / NOT, parentheses, quoted phrases)
rlib search '("small ORF" OR smORF OR microprotein) AND bacteria NOT "lung cancer"'

# Sources, sort order, year/date range, and result limit (-n / --limit, up to 100)
rlib search "protein language model" -s openalex,arxiv --sort recent --from-year 2025 -n 15
rlib search "microbiome gene catalog" --sort citations --from-year 2020 --to-year 2026 -n 20
rlib search "antimicrobial peptide" --from-date 2026-01-01 --to-date 2026-06-30

# Search scopes: title_abstract (default), title_abstract_keywords, title, all, semantic
rlib search "microprotein" --scope title
rlib search "MMseqs2" --scope title_abstract_keywords
rlib search "MGnify" --scope all -s openalex
rlib search "small protein translation evidence" --scope semantic -s openalex

# Deep mode (larger candidate pool) and preprint control
rlib search "coding potential prediction" --mode deep --no-preprints -n 30
rlib search "world models" --preprint-policy unrestricted

# Filter by journals (slugs, full names, or ISSNs)
rlib search "small ORF" -v bioinformatics,nature-methods
rlib search "microbiome" -v "Nature" -v "Cell Host & Microbe" -v 0305-1048

# Print abstracts and export to BibTeX, Markdown, or JSON
rlib search "microprotein ribosome profiling" --abstract -n 5
rlib search "small ORF" -v bioinformatics,nature-methods -f bibtex > refs.bib
rlib search "antimicrobial peptide" -f markdown > summary.md
rlib search "MGnify" -s openalex,pubmed -f json | jq '.results[].doi'
```

## 2. Author & Joint Search (`rlib search -a`)

```bash
# Author + keyword search (tolerates initials, middle names, accents, and "Last, First")
rlib search "microbial genes" -a "Luis Pedro Coelho"
rlib search "antimicrobial peptide" -a "César de la Fuente-Núñez"

# Author-only search (QUERY is optional; automatically defaults to --sort recent)
rlib search -a "Peer Bork" -n 15

# Disambiguate by ORCID (skips arXiv) or OpenAlex Author ID (queries OpenAlex directly)
rlib search "microbiome" -a 0000-0002-9280-7885
rlib search -a A5023888391 --sort citations -n 10

# Filter by author role: first, last, or corresponding
rlib search "gene catalog" -a "Peer Bork" --author-role last
rlib search "small ORF" -a "Luis Pedro Coelho" --author-role corresponding

# Multiple authors: OR (default) vs co-authored AND (--author-match all)
rlib search "microprotein" -a "Luis Pedro Coelho" -a "Ami Bhatt"
rlib search -a "Peer Bork" -a "Luis Pedro Coelho" --author-match all --sort recent
```

## 3. Fetch Full Metadata & Abstracts (`rlib get`)

```bash
# Batch lookup (1-15 mixed DOI, arXiv, PMID, OpenAlex IDs)
rlib get 10.1038/s41586-021-04233-4 arxiv:2401.12345 pmid:31696235 W2984894304

# Export verified BibTeX, Markdown, or compact JSON
rlib get 10.1093/bioinformatics/btr275 -f bibtex
rlib get 10.1093/nar/gkz1035 --output compact -f json
```

## 4. Citation Graph (`rlib related`)

```bash
# Both outgoing references and incoming citations
rlib related 10.1093/nar/gkz1035 -n 10

# Newest follow-up papers citing a foundational work
rlib related 10.1038/s41586-021-03819-2 -d citations --sort recent --from-year 2025 -n 20

# Key prior references from any supported ID
rlib related arxiv:2401.12345 -d references --sort citations -f markdown
```

## 5. Track Journals, Preprints & Watchlists (`rlib watch` / `rlib track`)

```bash
# Watch custom journals (any name not in venues.yml is auto-resolved via OpenAlex)
rlib watch -v "Nature,Bioinformatics,Cell Genomics" --days 7
rlib watch -v "Nature Methods" -v "Genome Biology" -q "protein design" --days 14

# Save a custom journal watch directly as a reusable watchlist
rlib watch -v "Nature,Science" -q "CRISPR" --days 7 --save my-crispr

# Preview and validate a watchlist preset offline
rlib watch ai-agents --preview
rlib track watchlist computational-biology --days 14 --preview -f json

# Run a watchlist preset (with optional overrides)
rlib watch ai-agents --days 7
rlib watch computational-biology -v "Nature,Science" -f markdown

# Track venues with --all-types (includes editorials/corrections) or by ISSN
rlib track venues -v "Nature,Science" -q "protein design" --from-date 2026-12-01 --all-types
rlib track venues -v 1367-4811 --days 14 -n 30

# Track preprints from arXiv, bioRxiv, and medRxiv
rlib track preprints -q "small ORF" -s arxiv,biorxiv --days 7
rlib track preprints -c cs.LG,cs.AI -s arxiv --days 3 -n 25
```

## 6. MCP Setup, API Keys & Diagnostics

```bash
rlib setup                       # interactive API key & email wizard (~/.config/researchlib/.env)
rlib setup --show                # check key status without printing secrets
rlib setup --openalex-key KEY --email you@example.org --ncbi-key KEY  # non-interactive (Docker / CI)
rlib setup --clear NCBI_API_KEY  # remove one or more keys (comma-separated)
rlib lang [en|zh]                # inspect or set default CLI language (en / zh)
rlib mcp install                 # interactive picker for detected AI clients
rlib mcp install claude-code     # connect Claude Code
rlib mcp install codex           # connect Codex
rlib mcp install agy             # connect Antigravity
rlib mcp install cursor          # connect Cursor
rlib mcp install claude-desktop  # connect Claude Desktop
rlib mcp install --all --dry-run # preview changes for all detected clients
rlib mcp config [client]         # print JSON/TOML snippets without writing
rlib mcp prompt                  # print one-shot AI assistant install prompt
rlib mcp status                  # inspect connected AI clients
rlib mcp uninstall <client>      # remove ResearchLib from a client config
rlib doctor                      # check config paths, providers, keys, and MCP status
rlib venues                      # list local journal catalog
rlib watchlists                  # list active tracking presets
rlib watchlists add              # launch guided interactive watchlist creator
rlib watchlists add my-topic -v "Nature,Bioinformatics" -q "CRISPR" --preprints biorxiv --days 14
rlib watchlists show my-topic    # inspect a single watchlist preset
rlib watchlists remove my-topic  # delete a watchlist preset
rlib watchlists path             # show active and writable watchlists.yml paths
```

## Installation, Update & Uninstall

```sh
# Install or update from GitHub main (Linux / macOS, no sudo)
curl -fsSL https://senmao.org/rlib.py | python3 -

# Install or update on Windows (PowerShell, no admin needed)
curl.exe -fsSL https://senmao.org/rlib.py | py -

# Self-maintenance commands
rlib --version
rlib update
rlib uninstall          # removes managed installation, keeps ~/.config/researchlib
rlib uninstall --purge  # also prompts to delete ~/.config/researchlib
```

### Development from a checkout

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
./scripts/check --strict
```
