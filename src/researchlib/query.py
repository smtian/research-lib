"""Small deterministic adapters and evaluator for provider query syntaxes.

Providers that accept Boolean syntax (OpenAlex, PubMed, Europe PMC, arXiv)
receive Boolean expressions directly; plain-text endpoints (Crossref,
OpenAlex semantic search) receive positive plain terms/variants.
"""
from __future__ import annotations

import re

_NEGATED_GROUP = re.compile(r"\b(?:AND\s+)?NOT\s*\([^()]*\)", re.I)
_NEGATED_TOKEN = re.compile(r'\b(?:AND\s+)?NOT\s+(?:"[^"]+"|[\w.-]+)', re.I)
_PARTS = re.compile(r'"[^"]+"|\(|\)|\b(?:AND|OR|NOT)\b|[^\s()]+', re.I)


def positive_query(query: str) -> str:
    """Remove explicitly excluded clauses from relevance-bearing text."""
    cleaned = query
    while True:
        updated = _NEGATED_GROUP.sub(" ", cleaned)
        if updated == cleaned:
            break
        cleaned = updated
    return _NEGATED_TOKEN.sub(" ", cleaned)


def plain_query(query: str) -> str:
    """Remove Boolean syntax/negative clauses for plain-text search APIs."""
    clean = positive_query(query)
    clean = re.sub(r"\b(?:AND|OR|NOT)\b", " ", clean, flags=re.I)
    clean = re.sub(r'[()"]', " ", clean)
    return " ".join(clean.split())


def openalex_query(query: str) -> str:
    """Normalize a Boolean query for OpenAlex `search=` (requires uppercase AND/OR/NOT)."""
    tokens = _PARTS.findall(query)
    out: list[str] = []
    for token in tokens:
        if token.startswith('"') and token.endswith('"'):
            inner = " ".join(token[1:-1].split())
            if inner:
                out.append(f'"{inner}"')
        elif token in {"(", ")"}:
            out.append(token)
        elif token.upper() in {"AND", "OR", "NOT"}:
            out.append(token.upper())
        else:
            out.append(token)
    joined = " ".join(out)
    joined = re.sub(r"\(\s+", "(", joined)
    joined = re.sub(r"\s+\)", ")", joined)
    return joined.strip()


def arxiv_query(query: str, *, field: str = "all") -> str:
    """Compile common AND/OR/NOT expression into arXiv field-prefixed terms (all: or ti:)."""
    if "all:" in query or "ti:" in query or "abs:" in query or "submittedDate:" in query:
        return query  # API-native queries
    tokens = _PARTS.findall(query)
    output: list[str] = []
    previous_operand = False
    for token in tokens:
        upper = token.upper()
        if upper in {"AND", "OR"}:
            if output and output[-1] not in {"AND", "OR", "ANDNOT", "("}:
                output.append(upper)
            previous_operand = False
        elif upper == "NOT":
            if output and output[-1] == "AND":
                output.pop()
            output.append("ANDNOT")
            previous_operand = False
        elif token == "(":
            if previous_operand:
                output.append("AND")
            output.append("(")
            previous_operand = False
        elif token == ")":
            if output and output[-1] in {"AND", "OR", "ANDNOT"}:
                output.pop()
            output.append(")")
            previous_operand = True
        else:
            if previous_operand:
                output.append("AND")
            literal = token.strip('"')
            output.append(f'{field}:"{literal}"')
            previous_operand = True
    return " ".join(output)


def europe_pmc_query(query: str, *, title_only: bool = False) -> str:
    # Europe PMC uses explicit AND NOT in its Boolean query grammar.
    normalized = re.sub(r"(?<!AND)\s+NOT\s+", " AND NOT ", query, flags=re.I)
    if not title_only:
        return normalized
    tokens = _PARTS.findall(normalized)
    out: list[str] = []
    for token in tokens:
        if token in {"(", ")"} or token.upper() in {"AND", "OR", "NOT"}:
            out.append(token.upper() if token.isalpha() else token)
        elif ":" in token and not token.startswith('"'):
            out.append(token)
        else:
            literal = token.strip('"')
            out.append(f'TITLE:"{literal}"' if " " in literal else f"TITLE:{literal}")
    joined = " ".join(out)
    joined = re.sub(r"\(\s+", "(", joined)
    joined = re.sub(r"\s+\)", ")", joined)
    return joined.strip()


def pubmed_query(query: str, *, field: str | None = None) -> str:
    """Optionally tag bare/quoted terms with a PubMed field tag like Title or Title/Abstract."""
    if not field:
        return query
    tokens = _PARTS.findall(query)
    out: list[str] = []
    for token in tokens:
        if token in {"(", ")"} or token.upper() in {"AND", "OR", "NOT"}:
            out.append(token.upper() if token.isalpha() else token)
        elif "[" in token and "]" in token:
            out.append(token)
        else:
            out.append(f"{token}[{field}]")
    joined = " ".join(out)
    joined = re.sub(r"\(\s+", "(", joined)
    joined = re.sub(r"\s+\)", ")", joined)
    return joined.strip()


def plain_variants(query: str, max_variants: int = 4) -> list[str]:
    """Turn OR-heavy Boolean strings into bounded simple searches for plain-text APIs."""
    cleaned = positive_query(query)
    groups = list(re.finditer(r"\(([^()]*)\)", cleaned))
    alternatives: list[list[str]] = []
    fixed: list[str] = []
    for found in groups:
        inner = found.group(1)
        if re.search(r"\s+OR\s+", inner, flags=re.I):
            parts = [plain_query(part) for part in re.split(r"\s+OR\s+", inner, flags=re.I)]
            values = list(dict.fromkeys(part for part in parts if part))
            if values:
                alternatives.append(values)
        else:
            term = plain_query(inner)
            if term:
                fixed.append(term)
    outside = re.sub(r"\([^()]*\)", " ", cleaned)
    if not alternatives and re.search(r"\s+OR\s+", outside, flags=re.I):
        alternatives.append([plain_query(v) for v in re.split(r"\s+OR\s+", outside, flags=re.I) if plain_query(v)])
    else:
        remaining = plain_query(outside)
        if remaining:
            fixed.append(remaining)
    if not alternatives:
        return [plain_query(cleaned)] if plain_query(cleaned) else []
    limit = max(1, min(max_variants, 16))
    results: list[str] = []
    for i in range(limit):
        selected = fixed + [values[i % len(values)] for values in alternatives]
        value = " ".join(selected)
        if value and value not in results:
            results.append(value)
    return results


def matches_boolean_query(text: str, query: str) -> bool:
    """Evaluate a Boolean query (AND/OR/NOT, parentheses, quoted phrases) against text.

    Precedence: NOT > AND (explicit or implicit) > OR.
    Falls back to positive term matching if the query has malformed syntax.
    """
    tokens = _PARTS.findall(query)
    if not tokens:
        return True
    haystack = " ".join(text.casefold().split())

    def term_matches(raw: str) -> bool:
        phrase = " ".join(raw.strip('"').casefold().split())
        if not phrase:
            return True
        if " " in phrase or "-" in phrase:
            return phrase in haystack
        return re.search(rf"\b{re.escape(phrase)}\b", haystack) is not None

    pos = 0

    def peek() -> str | None:
        return tokens[pos] if pos < len(tokens) else None

    def parse_or() -> bool:
        nonlocal pos
        left = parse_and()
        while (tok := peek()) is not None and tok.upper() == "OR":
            pos += 1
            right = parse_and()
            left = left or right
        return left

    def parse_and() -> bool:
        nonlocal pos
        left = parse_not()
        while (tok := peek()) is not None:
            upper = tok.upper()
            if upper == "AND":
                pos += 1
                right = parse_not()
                left = left and right
            elif upper == "OR" or tok == ")":
                break
            else:
                # Implicit AND between adjacent terms / NOT / parenthesized groups.
                right = parse_not()
                left = left and right
        return left

    def parse_not() -> bool:
        nonlocal pos
        if (tok := peek()) is not None and tok.upper() == "NOT":
            pos += 1
            return not parse_not()
        return parse_primary()

    def parse_primary() -> bool:
        nonlocal pos
        tok = peek()
        if tok is None:
            return True
        if tok == "(":
            pos += 1
            val = parse_or()
            if peek() == ")":
                pos += 1
            return val
        if tok == ")":
            pos += 1
            return True
        pos += 1
        return term_matches(tok)

    try:
        return parse_or()
    except Exception:
        cleaned = plain_query(query).casefold()
        words = re.findall(r"[\w-]{2,}", cleaned)
        return any(w in haystack for w in words) if words else True
