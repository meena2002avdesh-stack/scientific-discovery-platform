#!/usr/bin/env python3
"""Live Paper Finder for the dashboard — Unified AI Scientific Discovery Platform.

Owner instruction 28 Dec 2026: the platform itself should find papers for a
problem, with citation status, without a second person doing the work.

Self-contained (Python standard library only) so it works in the flat
dashboard layout on a laptop and on Streamlit Cloud. It reuses the design of
engines/paper_finder/paper_finder.py (same sources, same ranking idea) and a
lightweight version of engines/citation_verifier (DOI -> Crossref/DataCite
title check).

Sources, tried in order, every outcome reported honestly:
  1. OpenAlex         — primary. Free key in OPENALEX_API_KEY env var gives
                        your own budget; without it a shared budget applies
                        and HTTP 429 (rate limit) can occur. Never put the
                        key in code.
  2. Semantic Scholar — free key in SEMANTIC_SCHOLAR_API_KEY env var;
                        without it HTTP 429 is common.
  3. Europe PMC       — no key needed; mostly biomedical coverage, but
                        engineering papers are also found. This is the
                        fallback when the first two are rate-limited.

Citation status per paper (checked only for papers that have a DOI):
  Verified   — DOI found in Crossref/DataCite and the registry title matches
               the paper title closely.
  Mismatch   — DOI found, but the registry title does not match. Treat with
               suspicion; a human must review.
  Not found  — DOI not in Crossref/DataCite (404). Could be a wrong DOI.
  Unverified — the check itself failed (rate limit / network). No claim.
  No DOI     — the source gave no DOI, so nothing could be checked.
Citation status proves the citation exists and matches; it does NOT prove
the paper supports any particular claim.

Cache: results are cached as JSON in paper_cache/ next to this file
(override with PAPER_CACHE_DIR). A fresh cache entry (default 7 days) is
served without network calls and is labelled as cached with its date.
On Streamlit Cloud the filesystem is ephemeral, so the cache may not
survive a restart — that is stated, not hidden.

Abstracts are NOT stored or shown here (copyright): only title, year,
authors, venue, citations, DOI, link and citation status.
"""

import difflib
import hashlib
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

USER_AGENT = "ScientificDiscoveryPlatform-PaperFinderLive/0.1 (research prototype)"
BASE = os.path.dirname(os.path.abspath(__file__))
CACHE_TTL_SECONDS = 7 * 24 * 3600
TITLE_MATCH_THRESHOLD = 0.85


def _cache_dir():
    return os.environ.get("PAPER_CACHE_DIR") or os.path.join(BASE, "paper_cache")


def http_get_json(url, headers=None, timeout=20):
    """One GET request. Returns (status, data_or_error_text)."""
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, f"HTTP {e.code} {e.reason}"
    except Exception as e:  # network, timeout, JSON — reported honestly
        return 0, f"{type(e).__name__}: {e}"


def clean_doi(doi):
    if not doi:
        return ""
    return doi.replace("https://doi.org/", "").strip()


def _rate_limit_note(status):
    if status == 429:
        return " (rate limit — too many requests on the shared free budget; " \
               "try again later or add a free API key in the environment)"
    return ""


# ------------------------------------------------------------------ sources

def search_openalex(query, limit):
    params = {
        "search": query,
        "per-page": min(limit, 50),
        "select": "id,title,publication_year,cited_by_count,doi,authorships,primary_location",
    }
    headers = {}
    key = os.environ.get("OPENALEX_API_KEY", "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    url = "https://api.openalex.org/works?" + urllib.parse.urlencode(params)
    status, data = http_get_json(url, headers)
    if status != 200:
        return [], f"OpenAlex: {data}{_rate_limit_note(status)}"
    papers = []
    for w in data.get("results", []):
        authors = [a.get("author", {}).get("display_name", "")
                   for a in w.get("authorships", [])]
        source = ((w.get("primary_location") or {}).get("source") or {}).get("display_name", "")
        papers.append({
            "title": w.get("title") or "",
            "year": w.get("publication_year") or "",
            "citations": w.get("cited_by_count") or 0,
            "doi": clean_doi(w.get("doi")),
            "authors": "; ".join(a for a in authors if a),
            "venue": source or "",
            "source_api": "OpenAlex",
            "url": w.get("id") or "",
        })
    return papers, f"OpenAlex: OK ({len(papers)} papers)"


def search_semantic_scholar(query, limit):
    params = {
        "query": query,
        "limit": min(limit, 50),
        "fields": "title,year,citationCount,externalIds,authors,venue,url",
    }
    headers = {}
    key = os.environ.get("SEMANTIC_SCHOLAR_API_KEY", "").strip()
    if key:
        headers["x-api-key"] = key
    url = "https://api.semanticscholar.org/graph/v1/paper/search?" + urllib.parse.urlencode(params)
    status, data = http_get_json(url, headers)
    if status != 200:
        return [], f"Semantic Scholar: {data}{_rate_limit_note(status)}"
    papers = []
    for p in data.get("data", []):
        papers.append({
            "title": p.get("title") or "",
            "year": p.get("year") or "",
            "citations": p.get("citationCount") or 0,
            "doi": clean_doi((p.get("externalIds") or {}).get("DOI")),
            "authors": "; ".join(a.get("name", "") for a in p.get("authors", [])),
            "venue": p.get("venue") or "",
            "source_api": "Semantic Scholar",
            "url": p.get("url") or "",
        })
    return papers, f"Semantic Scholar: OK ({len(papers)} papers)"


def search_europe_pmc(query, limit):
    params = {
        "query": query,
        "format": "json",
        "pageSize": min(limit, 50),
        "resultType": "core",
    }
    url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + urllib.parse.urlencode(params)
    status, data = http_get_json(url)
    if status != 200:
        return [], f"Europe PMC: {data}{_rate_limit_note(status)}"
    papers = []
    for p in (data.get("resultList") or {}).get("result", []):
        papers.append({
            "title": (p.get("title") or "").rstrip("."),
            "year": p.get("pubYear") or "",
            "citations": p.get("citedByCount") or 0,
            "doi": clean_doi(p.get("doi")),
            "authors": p.get("authorString") or "",
            "venue": ((p.get("journalInfo") or {}).get("journal") or {}).get("title", ""),
            "source_api": "Europe PMC",
            "url": f"https://europepmc.org/article/{p.get('source','')}/{p.get('id','')}",
        })
    return papers, f"Europe PMC: OK ({len(papers)} papers)"


SOURCES = [
    ("openalex", search_openalex),
    ("semantic", search_semantic_scholar),
    ("europepmc", search_europe_pmc),
]

# ------------------------------------------------------------- citation check

def _normalize_title(text):
    return re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower()).split()


def title_similarity(a, b):
    wa, wb = _normalize_title(a), _normalize_title(b)
    if not wa or not wb:
        return 0.0
    return difflib.SequenceMatcher(None, " ".join(wa), " ".join(wb)).ratio()


def check_citation(paper):
    """DOI -> Crossref, then DataCite. Returns (status, note)."""
    doi = clean_doi(paper.get("doi"))
    if not doi:
        return "No DOI", "The source gave no DOI, so the citation could not be checked."
    quoted = urllib.parse.quote(doi, safe="")
    status, data = http_get_json(f"https://api.crossref.org/works/{quoted}")
    if status == 200 and isinstance(data, dict):
        message = data.get("message") or {}
        titles = message.get("title") or []
        registry_title = titles[0] if titles else ""
        sim = title_similarity(paper.get("title", ""), registry_title)
        if sim >= TITLE_MATCH_THRESHOLD:
            return "Verified", f"Crossref title matches (similarity {sim:.2f})."
        return "Mismatch", (f"Crossref has this DOI but a different title "
                            f"(similarity {sim:.2f}): {registry_title[:120]}")
    if status == 404:
        status2, data2 = http_get_json(f"https://api.datacite.org/dois/{quoted}")
        if status2 == 200 and isinstance(data2, dict):
            attrs = ((data2.get("data") or {}).get("attributes") or {})
            titles = attrs.get("titles") or []
            registry_title = titles[0].get("title", "") if titles else ""
            sim = title_similarity(paper.get("title", ""), registry_title)
            if sim >= TITLE_MATCH_THRESHOLD:
                return "Verified", f"DataCite title matches (similarity {sim:.2f})."
            return "Mismatch", (f"DataCite has this DOI but a different title "
                                f"(similarity {sim:.2f}): {registry_title[:120]}")
        if status2 == 404:
            return "Not found", "This DOI is not in Crossref or DataCite. It may be wrong."
        return "Unverified", f"DataCite check failed: {data2}{_rate_limit_note(status2)}"
    return "Unverified", f"Crossref check failed: {data}{_rate_limit_note(status)}"


# ------------------------------------------------------------------ ranking

STOPWORDS = {"the", "and", "for", "with", "from", "into", "using", "based", "study"}


def rank(papers, query):
    """Keyword match first, then citations (log), then recent year.
    A proposal for review order, not a judgement of paper quality."""
    words = [w for w in re.findall(r"[a-z0-9]+", query.lower())
             if len(w) > 2 and w not in STOPWORDS]
    for p in papers:
        title = p["title"].lower()
        # Singular/plural tolerant: "railways" in the query should match
        # "railway" in a title and vice versa.
        def _hit(w):
            return w in title or (w.endswith("s") and w[:-1] in title) \
                or (w + "s") in title
        match_ratio = (sum(1 for w in words if _hit(w)) / len(words)) if words else 0
        cite_score = math.log10(1 + int(p["citations"] or 0)) / 4.0
        try:
            year_score = max(0.0, (int(p["year"]) - 2000) / 30.0)
        except (TypeError, ValueError):
            year_score = 0.0
        p["rank_score"] = round(
            0.6 * match_ratio + 0.25 * min(cite_score, 1.0)
            + 0.15 * min(year_score, 1.0), 4)
    return sorted(papers, key=lambda p: p["rank_score"], reverse=True)


def dedupe(papers):
    seen, out = {}, []
    for p in papers:
        key = (p["doi"].lower() if p["doi"]
               else re.sub(r"\W+", "", p["title"].lower()))
        if not key:
            continue
        if key not in seen:
            seen[key] = p
            out.append(p)
        else:
            kept = seen[key]
            for field in ("venue", "authors", "url", "doi", "year"):
                if not kept.get(field) and p.get(field):
                    kept[field] = p[field]
            kept["citations"] = max(int(kept.get("citations") or 0),
                                    int(p.get("citations") or 0))
    return out


# --------------------------------------------------------------------- cache

def _cache_path(query, limit):
    digest = hashlib.sha256(f"{query.strip().lower()}|{limit}".encode("utf-8")).hexdigest()[:24]
    return os.path.join(_cache_dir(), f"papers_{digest}.json")


def _load_cache(query, limit):
    path = _cache_path(query, limit)
    try:
        with open(path, encoding="utf-8") as fh:
            cached = json.load(fh)
        age = time.time() - float(cached.get("cached_at_epoch", 0))
        if age <= CACHE_TTL_SECONDS and cached.get("papers") is not None:
            cached["from_cache"] = True
            cached["cache_age_days"] = round(age / 86400, 1)
            return cached
    except (OSError, ValueError, TypeError):
        pass
    return None


def _save_cache(query, limit, result):
    try:
        os.makedirs(_cache_dir(), exist_ok=True)
        with open(_cache_path(query, limit), "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2, ensure_ascii=False)
        return True
    except OSError:
        return False  # e.g. read-only cloud filesystem — stated in result


# ---------------------------------------------------------------------- main

def find_papers(query, limit=10, use_cache=True, check_citations=True):
    """Search all sources, dedupe, rank, check citations, cache.

    Returns a dict: query, generated_utc, source_log (honest per-source
    outcome incl. rate limits), papers (title/year/authors/venue/citations/
    doi/url/source_api/rank_score/citation_status/citation_note),
    from_cache, note. Never invents a paper: if every source fails, papers
    is empty and source_log says why.
    """
    query = (query or "").strip()
    if not query:
        return {"query": query, "papers": [], "source_log": ["Empty query — nothing searched."],
                "from_cache": False, "generated_utc": datetime.now(timezone.utc).isoformat(),
                "note": "Type a problem or keywords first."}
    if use_cache:
        cached = _load_cache(query, limit)
        if cached:
            return cached
    all_papers, log = [], []
    working_sources = []
    for _name, fn in SOURCES:
        try:
            papers, message = fn(query, limit)
        except Exception as exc:  # a source must never crash the dashboard
            papers, message = [], f"{_name}: {type(exc).__name__}: {exc}"
        log.append(message)
        all_papers.extend(papers)
        if ": OK (" in message:
            working_sources.append((_name, fn))
        time.sleep(0.5)  # be polite to free APIs
    if not all_papers and working_sources:
        # A long problem name can be too specific (e.g. the full TRD name
        # returns 0 in Europe PMC, which ANDs every term; acronyms like
        # TRD/OHE kill it too). Retry with fewer core keywords — 4, then
        # 3, then 2 — only on sources that answered; never hammer a
        # rate-limited source. Every retry is logged honestly.
        words = [w for w in re.findall(r"[A-Za-z0-9]+", query)
                 if len(w) > 2 and w.lower() not in STOPWORDS
                 and not (w.isupper() and len(w) <= 5)]
        for count in (4, 3, 2):
            if all_papers or len(words) <= count:
                continue
            short_query = " ".join(words[:count])
            log.append(f"No papers yet; retrying with core keywords: "
                       f"\"{short_query}\"")
            for _name, fn in working_sources:
                try:
                    papers, message = fn(short_query, limit)
                except Exception as exc:
                    papers, message = [], f"{_name}: {type(exc).__name__}: {exc}"
                log.append(message)
                all_papers.extend(papers)
                time.sleep(0.5)
    papers = rank(dedupe(all_papers), query)[:limit]
    if check_citations:
        for paper in papers:
            try:
                status, note = check_citation(paper)
            except Exception as exc:
                status, note = "Unverified", f"Citation check error: {exc}"
            paper["citation_status"] = status
            paper["citation_note"] = note
            time.sleep(0.2)
    else:
        for paper in papers:
            paper["citation_status"] = "Unverified"
            paper["citation_note"] = "Citation check was not run."
    result = {
        "query": query,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "cached_at_epoch": time.time(),
        "source_log": log,
        "papers": papers,
        "from_cache": False,
        "note": ("Ranking is a proposal for review order, not proof of quality. "
                 "Citation Verified means the DOI exists and the title matches; "
                 "it does not prove the paper supports a claim. "
                 "Confidence: Partial until a human reads the papers."),
    }
    if papers:
        result["cache_saved"] = _save_cache(query, limit, result)
    return result


if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:]) or "climate adaptation information farmers"
    out = find_papers(q, limit=10)
    for line in out["source_log"]:
        print(line)
    print(f"From cache: {out.get('from_cache')}")
    for i, p in enumerate(out["papers"], 1):
        print(f"{i}. [{p['rank_score']}] {p['title']} ({p['year']}, "
              f"citations {p['citations']}, DOI {p['doi'] or 'not found'}, "
              f"citation {p['citation_status']})")
