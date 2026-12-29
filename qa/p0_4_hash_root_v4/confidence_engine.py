#!/usr/bin/env python3
"""
Uncertainty & Confidence Engine (draft v0.1)
Unified AI Scientific Discovery Platform — Capability #9
(the name is Reconstructed; the original will be confirmed from the
laptop on 27 Dec 2026).

It applies one label to every claim: Verified / Partial / Hypothesis /
Unverified, together with the reason. It is rule-based, not a black
box — every rule is written out clearly below, so anyone can check
why a label was applied.

Input (JSON list, each item is one claim):
  claim               : the statement being made (text)
  source_type         : public_evidence | expert_input | reconstructed_name | none
  source_present      : true/false — whether a source/link is on record
  citation_status     : verified | mismatch | not_found | unverified | none
  independent_sources : how many separate sources (number)
  data_type           : real | proxy | synthetic | none
  test_status         : passed | failed | not_run
  reproduced          : true/false — the result was re-run and verified
  conflicts           : true/false — the sources conflict with each other

Rules (top to bottom; the first rule that applies wins, and the cap
rules do not let the label go above a maximum):
  R1  source_type=reconstructed_name        -> Unverified (placeholder, not the original)
  R2  no source / source_type=none          -> Unverified (no claim without evidence)
  R3  citation not_found or mismatch        -> Unverified (until reviewed)
  R4  test failed                           -> Hypothesis (the claim was not supported;
                                               the failure will go to Failure Memory)
  R5  test on synthetic data                -> at most Hypothesis
                                               (code running is not evidence)
  R6  public-evidence claim, test not_run   -> Hypothesis, whatever the
      data_type (P0-4: data_type=real must not bypass this)
  R7  expert_input alone                    -> at most Partial
                                               (field experience is valuable, but
                                               matching against public evidence remains)
  R8  proxy data                            -> at most Partial
                                               (no proof at the real site)
  R9  conflicts present                     -> at most Partial
  R10 citation verified + public evidence + >=2 independent sources
      + real data + reproduced + no conflict -> Verified
  R11 everything else where a source exists -> Partial

Limit: this engine labels the state of the evidence; it does not
itself check whether the claim is true. If the input is wrong, the
label will follow that input.
Python standard library only. It does not touch the register CSV.

Pipeline mode (--verification/--gaps/--conflicts/--opportunities):
instead of demo examples, claims are built from real engine output —
  each Citation Verifier result   -> "the paper is real, title/year match"
  each Gap Finder signal          -> "a gap signal was found" (not a confirmed gap)
  each Conflict Analyzer signal   -> "a conflict signal was found" (not a decision)
  each Opportunity Miner ranking  -> "this problem may deserve attention
                                      first" (a proposal, not proof)
Gap/Conflict/Opportunity signals will always remain Hypothesis until a
human reviews and tests them, because no test has run on them. The
source of an opportunity claim is the register row and its evidence
sources; business/willingness-to-pay remains unverified. The claims
that are built are also saved alongside the report in
<out>_claims.json, so it can later be checked which input a label was
based on.
"""

import argparse
import csv
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

def _reject_json_constant(name):
    raise ValueError(f"non-finite JSON constant {name!r} is not allowed")


def _strict_parse_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"non-finite JSON number {text!r} is not allowed")
    return value


def _strict_parse_int(text):
    if len(text.lstrip("-")) > 308:
        raise ValueError("JSON integer is too large")
    return int(text)


def _strict_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r} is not allowed")
        obj[key] = value
    return obj


def strict_json_loads(text):
    """Strict json.loads: rejects NaN/Infinity/-Infinity constants,
    overflow floats such as 1e999, huge integers and duplicate keys."""
    if not isinstance(text, (str, bytes, bytearray)):
        raise ValueError("JSON input must be text")
    return json.loads(text, parse_constant=_reject_json_constant,
                      parse_float=_strict_parse_float,
                      parse_int=_strict_parse_int,
                      object_pairs_hook=_strict_object)


def strict_json_dumps(obj, **kwargs):
    """json.dumps that can never emit NaN/Infinity tokens."""
    kwargs["allow_nan"] = False
    return json.dumps(obj, **kwargs)


LABELS = ["Unverified", "Hypothesis", "Partial", "Verified"]
RANK = {label: i for i, label in enumerate(LABELS)}


def cap(label, maximum, reasons, reason):
    """Do not let the label go above the maximum; record the reason."""
    if RANK[label] > RANK[maximum]:
        reasons.append(reason + f" (label capped at {maximum})")
        return maximum
    reasons.append(reason)
    return label


BAD_CITATIONS = ("not_found", "mismatch", "unverified")
# Explicit allowlist: anything else is unknown and can never support
# a Verified or Partial claim (classified Unverified, rule R3b).
ALLOWED_CITATION_STATUSES = frozenset(
    {"verified", "mismatch", "not_found", "unverified", "none"})
IDENTITY_FIELDS = ("doi", "id", "source", "title")
MAX_CITATION_COUNT = 10000


def _norm_status(raw):
    """Normalize a citation status; malformed values are an error,
    never silently dropped (v3)."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"citation status must be a non-empty string: {raw!r}")
    return "_".join(raw.strip().lower().replace("-", " ").split())


def _norm_doi(raw):
    text = str(raw).strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/",
                   "https://dx.doi.org/", "http://dx.doi.org/",
                   "doi.org/", "doi:"):
        if text.startswith(prefix):
            text = text[len(prefix):]
            break
    text = "".join(text.split()).strip(".,;)]")
    return text


def _norm_identity_text(raw):
    return " ".join(re.findall(r"[a-z0-9]+", str(raw).lower()))


def _entry_identity_keys(entry):
    """All normalized identity keys of one citation entry.

    Cross-field keys mean the same source described by DOI in one
    entry and by title/id/source in another still de-duplicates,
    and DOI prefix/case or title spacing/punctuation variants of
    one source never count as two independent sources."""
    keys = set()
    for field in IDENTITY_FIELDS:
        if field not in entry or entry[field] is None:
            continue
        raw = entry[field]
        if isinstance(raw, bool) or not isinstance(raw, (str, int)):
            raise ValueError(
                f"citation {field} must be a string: {raw!r}")
        if isinstance(raw, str) and not raw.strip():
            raise ValueError(f"citation {field} must not be empty")
        if field == "doi":
            norm = _norm_doi(raw)
            if not norm:
                raise ValueError("citation doi must not be empty")
            keys.add(("doi", norm))
            keys.add(("any", _norm_identity_text(norm)))
        else:
            norm = _norm_identity_text(raw)
            if not norm:
                raise ValueError(f"citation {field} has no identity text")
            keys.add((field, norm))
            keys.add(("any", norm))
    return keys


def _citation_analysis(item):
    """Validate every citation representation; return a dict with
    all statuses, malformed flag and the count of identifiable
    verified sources.

    Owner policy (v3): a citation count or bare status list without
    identifiable source records cannot prove independent sources.
    Only `citations` entries carrying an identity (doi/id/source/
    title), de-duplicated by normalized identity, count toward
    independent verified sources. Conflicting statuses for one
    identity are never resolved by keeping the first entry."""
    if not isinstance(item, dict):
        raise ValueError("claim item must be an object")
    statuses = []
    # Primary status
    primary = "none"
    if "citation_status" in item and item["citation_status"] is not None:
        primary = _norm_status(item["citation_status"])
        statuses.append(primary)
    # Bare status list (identity-free: statuses only, no source proof)
    list_statuses = []
    if "citation_statuses" in item and item["citation_statuses"] is not None:
        raw_list = item["citation_statuses"]
        if not isinstance(raw_list, list):
            raise ValueError("citation_statuses must be a list")
        for raw in raw_list:
            list_statuses.append(_norm_status(raw))
        statuses.extend(list_statuses)
    # Citation entries (identity-bearing ones can prove sources)
    entries = []  # (status, identity_keys)
    if "citations" in item and item["citations"] is not None:
        raw_entries = item["citations"]
        if not isinstance(raw_entries, list):
            raise ValueError("citations must be a list")
        for entry in raw_entries:
            if isinstance(entry, dict):
                if not entry:
                    raise ValueError("citation entry must not be empty")
                if "status" in entry:
                    raw_status = entry["status"]
                elif "citation_status" in entry:
                    raw_status = entry["citation_status"]
                else:
                    raise ValueError(
                        "citation entry is missing its status")
                status = _norm_status(raw_status)
                keys = _entry_identity_keys(entry)
            elif isinstance(entry, str):
                status = _norm_status(entry)
                keys = set()
            else:
                raise ValueError(
                    f"citation entry must be an object or status string: {entry!r}")
            entries.append((status, keys))
            statuses.append(status)
    # Counts (identity-free; strict positive ints only)
    count_statuses = {}
    if "citation_counts" in item and item["citation_counts"] is not None:
        counts = item["citation_counts"]
        if not isinstance(counts, dict):
            raise ValueError("citation_counts must be an object")
        for key, n in counts.items():
            status = _norm_status(key)
            if isinstance(n, bool) or not isinstance(n, int) \
                    or n <= 0 or n > MAX_CITATION_COUNT:
                raise ValueError(
                    f"citation_counts[{key!r}] must be a positive "
                    f"integer, got {n!r}")
            count_statuses[status] = count_statuses.get(status, 0) + n
            statuses.append(status)
    unknown = [x for x in statuses if x not in ALLOWED_CITATION_STATUSES]
    bad = [x for x in statuses if x in BAD_CITATIONS]
    # Union-find identifiable entries by shared identity keys.
    parent = list(range(len(entries)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    key_owner = {}
    for i, (_status, keys) in enumerate(entries):
        for key in keys:
            if key in key_owner:
                a, b = find(i), find(key_owner[key])
                if a != b:
                    parent[a] = b
            else:
                key_owner[key] = i
    groups = {}
    for i, (status, keys) in enumerate(entries):
        if keys:
            groups.setdefault(find(i), []).append(status)
    identifiable_verified = 0
    conflicting = False
    for group_statuses in groups.values():
        distinct = set(group_statuses)
        if len(distinct) > 1:
            conflicting = True
        if distinct == {"verified"}:
            identifiable_verified += 1
    # Verified count for status listing: largest single
    # representation, citations de-duplicated by identity group.
    citation_verified = sum(
        1 for g in groups.values() if set(g) == {"verified"})
    citation_verified += sum(
        1 for status, keys in entries
        if not keys and status == "verified")
    verified_listing = max(
        1 if primary == "verified" else 0,
        list_statuses.count("verified"),
        citation_verified,
        count_statuses.get("verified", 0))
    return {
        "primary": primary,
        "statuses": statuses,
        "unknown": unknown,
        "bad": bad,
        "conflicting_identity": conflicting,
        "identifiable_verified_sources": identifiable_verified,
        "verified_listing_count": verified_listing,
    }


def _all_citation_statuses(item, primary):
    """De-duplicated citation statuses for label decisions.

    'verified' appears once per distinct verified citation in the
    largest single representation (never summed across
    representations). Every bad/unknown/conflicting status is
    kept — a conflicting status for one source is never dropped
    by keeping only the first entry. Malformed representations
    raise ValueError instead of being silently ignored."""
    analysis = _citation_analysis(item)
    primary_norm = _norm_status(primary) \
        if primary is not None else "none"
    others = []
    for status in [primary_norm] + analysis["statuses"]:
        if status and status not in ("none", "verified") \
                and status not in others:
            others.append(status)
    return ["verified"] * analysis["verified_listing_count"] + others


def _strict_bool(item, key, default=False):
    """Boolean fields accept only real booleans. Strings such as
    "false" are malformed, never truthy (v3)."""
    if key not in item or item[key] is None:
        return default
    if not isinstance(item[key], bool):
        raise ValueError(f"{key} must be true or false, got {item[key]!r}")
    return item[key]


def assess_claim(item):
    if not isinstance(item, dict):
        raise ValueError("claim item must be an object")
    if not isinstance(item.get("claim"), str):
        raise ValueError("claim must be a string")
    claim = item["claim"].strip()
    try:
        for key in ("source_type", "data_type", "test_status"):
            if key in item and item[key] is not None \
                    and not isinstance(item[key], str):
                raise ValueError(f"{key} must be a string")
        source_type = (item.get("source_type") or "none").strip().lower()
        source_present = _strict_bool(item, "source_present")
        reproduced = _strict_bool(item, "reproduced")
        conflicts = _strict_bool(item, "conflicts")
        declared_sources = item.get("independent_sources", 0)
        if declared_sources is None:
            declared_sources = 0
        if isinstance(declared_sources, bool) \
                or not isinstance(declared_sources, int) \
                or declared_sources < 0:
            raise ValueError(
                "independent_sources must be a non-negative integer, "
                f"got {declared_sources!r}")
        analysis = _citation_analysis(item)
    except ValueError as exc:
        return _result(item, claim, "Unverified",
                       [f"R0: malformed claim evidence — {exc}; "
                        "malformed evidence can never support a "
                        "Verified or Partial claim"])
    citation = analysis["primary"]
    data_type = (item.get("data_type") or "none").strip().lower()
    test_status = (item.get("test_status") or "not_run").strip().lower()
    reasons = []

    # R1-R3: directly Unverified
    if source_type == "reconstructed_name":
        return _result(item, claim, "Unverified",
                       ["R1: the name is a Reconstructed placeholder; the original has not been verified"])
    if not source_present or source_type == "none":
        return _result(item, claim, "Unverified",
                       ["R2: there is no source on record — a claim without evidence does not stand"])
    if analysis["unknown"]:
        return _result(item, claim, "Unverified",
                       [f"R3b: unknown citation status "
                        f"'{analysis['unknown'][0]}' is not in the "
                        f"allowlist {sorted(ALLOWED_CITATION_STATUSES)} "
                        "— an unknown status can never support a "
                        "Verified or Partial claim"])
    if analysis["bad"]:
        return _result(item, claim, "Unverified",
                       [f"R3: citation status '{analysis['bad'][0]}' "
                        "is on record — a bad or conflicting citation "
                        "cannot be dropped to inflate the label; "
                        "not trusted until reviewed"])
    if analysis["conflicting_identity"]:
        return _result(item, claim, "Unverified",
                       ["R3c: conflicting citation statuses for the "
                        "same source identity — never resolved by "
                        "keeping only the first entry; not trusted "
                        "until reviewed"])
    # Owner policy: only identifiable, de-duplicated verified
    # source records prove independent sources. Counts and bare
    # status lists without identity prove none.
    n_sources = min(declared_sources,
                    analysis["identifiable_verified_sources"])

    # R4: failed test
    if test_status == "failed":
        return _result(item, claim, "Hypothesis",
                       ["R4: the test failed against the criteria fixed in advance — the claim "
                        "was not supported; the failed result will be recorded in Failure Memory, "
                        "and the criteria will not be changed"])

    # Start at the top, then the caps bring it down
    label = "Verified"
    if citation == "verified":
        reasons.append("the citation is verified by the Citation Verifier")
    if n_sources >= 2:
        reasons.append(f"there are {n_sources} independent sources")
    if reproduced:
        reasons.append("the result has been reproduced and verified")

    # R5-R9 caps
    if data_type == "synthetic":
        label = cap(label, "Hypothesis", reasons,
                    "R5: the test ran only on synthetic (self-made) data — "
                    "code running is not evidence for the hypothesis")
    if test_status == "not_run" and source_type == "public_evidence":
        label = cap(label, "Hypothesis", reasons,
                    "R6: no test has run yet — this is only an idea/hypothesis")
    if source_type == "expert_input":
        label = cap(label, "Partial", reasons,
                    "R7: the evidence is expert input (field experience) — valuable, "
                    "but matching against public evidence remains")
    if data_type == "proxy":
        label = cap(label, "Partial", reasons,
                    "R8: the data is proxy data — there is no proof at the real site/system")
    if conflicts:
        label = cap(label, "Partial", reasons,
                    "R9: the sources conflict with each other — the matter is not settled yet")

    # R10: conditions for Verified
    if label == "Verified":
        missing = []
        if source_type != "public_evidence":
            missing.append("there is no public evidence")
        if citation != "verified":
            missing.append("the citation is not verified")
        if n_sources < 2:
            missing.append("there are fewer than 2 identifiable, "
                           "de-duplicated verified sources (counts or "
                           "bare status lists without source identity "
                           "do not prove independent sources)")
        if data_type != "real":
            missing.append("there is no real data")
        if test_status != "passed":
            missing.append("no test has passed (untested claims "
                           "cannot be Verified)")
        if not reproduced:
            missing.append("the result has not been reproduced")
        if missing:
            label = "Partial"
            reasons.append("R11: a source exists, so Partial; still missing for Verified — "
                           + "; ".join(missing))
        else:
            reasons.append("R10: public evidence + verified citation + >=2 sources "
                           "+ real data + reproduced + no conflict")
    return _result(item, claim, label, reasons)


def _result(item, claim, label, reasons):
    out = {"claim": claim, "label": label, "reasons": reasons}
    if item.get("source_ref"):
        out["source_ref"] = item["source_ref"]
    return out


# --- Pipeline mode: building claims from real engine output ---

CITATION_MAP = {"verified": "verified", "mismatch": "mismatch",
                "not found": "not_found", "not_found": "not_found",
                "unverified": "unverified"}


def _short(text, limit=180):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def claims_from_verification(payload, source_file):
    claims = []
    for r in payload.get("results", []):
        status = CITATION_MAP.get(str(r.get("status", "")).strip().lower(),
                                  "unverified")
        doi = r.get("doi") or "(no DOI)"
        claims.append({
            "claim": (f"Paper '{_short(r.get('input_title'), 120)}' "
                      f"(DOI {doi}) is real and its title/year match the registry "
                      "record"),
            "source_type": "public_evidence", "source_present": True,
            "citation_status": status, "independent_sources": 1,
            "data_type": "real", "test_status": "not_run",
            "reproduced": False, "conflicts": False,
            "source_ref": {"engine": "citation_verifier",
                           "file": source_file, "doi": r.get("doi"),
                           "status": r.get("status"),
                           "registry": r.get("registry")},
        })
    return claims


def claims_from_gaps(payload, source_file, verified_dois, bad_dois=None):
    claims = []
    for s in payload.get("signals", []):
        paper = s.get("paper") or {}
        doi = paper.get("doi")
        if paper:
            what = (f"in paper '{_short(paper.get('title'), 100)}' "
                    f"(DOI {doi or 'none'})")
        else:
            what = "in the set of papers"
        claims.append({
            "claim": (f"Research gap signal ({s.get('kind')}): {what} "
                      f"{_short(s.get('snippet'))} — a confirmed gap will be decided by human "
                      "review"),
            "source_type": "public_evidence", "source_present": True,
            "citation_status": ("verified" if doi in verified_dois
                                else (bad_dois or {}).get(doi, "none")),
            "independent_sources": 1,
            "data_type": "none", "test_status": "not_run",
            "reproduced": False, "conflicts": False,
            "source_ref": {"engine": "gap_finder", "file": source_file,
                           "kind": s.get("kind"),
                           "priority": s.get("priority"), "doi": doi},
        })
    return claims


def claims_from_conflicts(payload, source_file, verified_dois, bad_dois=None):
    claims = []
    for s in payload.get("signals", []):
        papers = s.get("papers") or []
        dois = [p.get("doi") for p in papers if p.get("doi")]
        claims.append({
            "claim": (f"Conflict signal ({s.get('kind')}, "
                      f"severity {s.get('severity')}): "
                      f"{_short(s.get('detail'))} — a confirmed conflict will be decided by human "
                      "review"),
            "source_type": "public_evidence", "source_present": True,
            "citation_status": ("verified" if dois and
                                all(d in verified_dois for d in dois)
                                else next(((bad_dois or {})[d] for d in dois
                                           if d in (bad_dois or {})), "none")),
            "citation_statuses": [
                "verified" if d in verified_dois
                else (bad_dois or {}).get(d, "none") for d in dois],
            "independent_sources": max(1, len(papers)),
            "data_type": "none", "test_status": "not_run",
            "reproduced": False, "conflicts": True,
            "source_ref": {"engine": "conflict_analyzer",
                           "file": source_file, "kind": s.get("kind"),
                           "severity": s.get("severity"), "dois": dois},
        })
    return claims


def claims_from_opportunities(payload, source_file):
    """Each opportunity is one Hypothesis claim. If the Miner's embedded
    confidence_claim is found, that is used (with its source); if it is
    not in an older file, the claim is built here, recording the register
    row as the source. No test has run, so the label will remain
    Hypothesis (rule R6) — a ranking never becomes proof."""
    claims = []
    for o in payload.get("opportunities", []):
        embedded = o.get("confidence_claim")
        if isinstance(embedded, dict) and embedded.get("claim"):
            claim = dict(embedded)
            ref = dict(claim.get("source_ref") or {})
            ref.setdefault("engine", "opportunity_miner")
            ref["file"] = source_file
            claim["source_ref"] = ref
            # Safety: a ranking claim must never appear to have had a test run.
            claim["test_status"] = "not_run"
            claim["data_type"] = "none"
            claims.append(claim)
            continue
        claims.append({
            "claim": (f"Opportunity ranking proposal, rank {o.get('rank')}: "
                      f"#{o.get('original_ids')} {o.get('display_name')} "
                      f"(opportunity score {o.get('opportunity_score')}, "
                      f"register score {o.get('register_total_score')}/35) "
                      "may deserve attention first — human "
                      "review and a ₹0 test remain, and business/"
                      "willingness-to-pay is unverified"),
            "source_type": "public_evidence", "source_present": True,
            "citation_status": "none", "independent_sources": 1,
            "data_type": "none", "test_status": "not_run",
            "reproduced": False, "conflicts": False,
            "source_ref": {"engine": "opportunity_miner",
                           "file": source_file,
                           "unique_no": o.get("unique_no"),
                           "original_ids": o.get("original_ids"),
                           "rank": o.get("rank"),
                           "opportunity_score": o.get("opportunity_score"),
                           "register_confidence": o.get("register_confidence"),
                           "register_row": ("master_evidence_register.csv "
                                            f"unique_no={o.get('unique_no')}")},
        })
    return claims


def _payload_time(payload):
    return payload.get("generated_utc") or payload.get("checked_at_utc") or ""


def build_pipeline_claims(files, since=""):
    """files: {'verification': path, 'gaps': path, 'conflicts': path,
    'opportunities': path}.
    If since (ISO UTC) is given, outputs older than that will be treated
    as belonging to an older run and skipped — so that no label is
    applied to old data.
    Returns (claims, used, skipped) — used/skipped are honest lists."""
    payloads, used, skipped = {}, [], []
    for kind, path in files.items():
        if not path:
            continue
        p = Path(path)
        if not p.is_file():
            skipped.append(f"{kind}: file not found ({path})")
            continue
        payload = strict_json_loads(p.read_text(encoding="utf-8"))
        stamp = _payload_time(payload)
        if since and stamp and stamp < since:
            skipped.append(f"{kind}: the output is from {stamp}, older than "
                           "this run — skipped")
            continue
        payloads[kind] = (payload, str(path))
        used.append(f"{kind}: {path} ({stamp or 'no date on record'})")

    verified_dois = set()
    bad_dois = {}
    claims = []
    if "verification" in payloads:
        payload, src = payloads["verification"]
        claims += claims_from_verification(payload, src)
        verified_dois = {r.get("doi") for r in payload.get("results", [])
                         if str(r.get("status", "")).lower() == "verified"}
        bad_dois = {r.get("doi"): CITATION_MAP.get(
                        str(r.get("status", "")).strip().lower(), "unverified")
                    for r in payload.get("results", [])
                    if r.get("doi") and str(r.get("status", "")).strip().lower()
                    not in ("verified", "")}
    if "gaps" in payloads:
        payload, src = payloads["gaps"]
        claims += claims_from_gaps(payload, src, verified_dois, bad_dois)
    if "conflicts" in payloads:
        payload, src = payloads["conflicts"]
        claims += claims_from_conflicts(payload, src, verified_dois, bad_dois)
    if "opportunities" in payloads:
        payload, src = payloads["opportunities"]
        claims += claims_from_opportunities(payload, src)
    return claims, used, skipped


DEMO_CLAIMS = [
    {"claim": "Catenary strand failure is caused by overload and pollution (field experience)",
     "source_type": "expert_input", "source_present": True, "citation_status": "none",
     "independent_sources": 1, "data_type": "none", "test_status": "not_run",
     "reproduced": False, "conflicts": False},
    {"claim": "The TRD pilot hypothesis is correct (it passed on a synthetic sample)",
     "source_type": "public_evidence", "source_present": True, "citation_status": "none",
     "independent_sources": 1, "data_type": "synthetic", "test_status": "passed",
     "reproduced": False, "conflicts": False},
    {"claim": "The pantograph contact-loss arc paper is real and its details are correct",
     "source_type": "public_evidence", "source_present": True, "citation_status": "verified",
     "independent_sources": 1, "data_type": "real", "test_status": "not_run",
     "reproduced": False, "conflicts": False},
    {"claim": "The original name of problem #27 is 'Affordable Energy Storage for Remote Communities'",
     "source_type": "reconstructed_name", "source_present": True, "citation_status": "none",
     "independent_sources": 0, "data_type": "none", "test_status": "not_run",
     "reproduced": False, "conflicts": False},
    {"claim": "The Space Debris score formula identifies conjunction risk",
     "source_type": "public_evidence", "source_present": True, "citation_status": "none",
     "independent_sources": 1, "data_type": "real", "test_status": "failed",
     "reproduced": False, "conflicts": False},
    {"claim": "On proxy DC data the arcing features are better than the baseline, so they will also work on Indian 25kV AC",
     "source_type": "public_evidence", "source_present": True, "citation_status": "none",
     "independent_sources": 1, "data_type": "proxy", "test_status": "passed",
     "reproduced": False, "conflicts": False},
    {"claim": "A claim with no source: this problem will be solved tomorrow itself",
     "source_type": "none", "source_present": False, "citation_status": "none",
     "independent_sources": 0, "data_type": "none", "test_status": "not_run",
     "reproduced": False, "conflicts": False},
]


def main():
    parser = argparse.ArgumentParser(
        description="Confidence Engine — a Verified/Partial/Hypothesis/Unverified label for every claim")
    parser.add_argument("input_json", nargs="?",
                        help="File containing a JSON list of claims (if not given, --demo will run)")
    parser.add_argument("--demo", action="store_true",
                        help="Run the test on our real examples")
    parser.add_argument("--verification", default="",
                        help="Citation Verifier JSON output (pipeline mode)")
    parser.add_argument("--gaps", default="",
                        help="Gap Finder JSON output (pipeline mode)")
    parser.add_argument("--conflicts", default="",
                        help="Conflict Analyzer JSON output (pipeline mode)")
    parser.add_argument("--opportunities", default="",
                        help="Opportunity Miner JSON output (pipeline mode); "
                             "each ranking will become one Hypothesis claim")
    parser.add_argument("--since", default="",
                        help="ISO UTC time; engine outputs older than this "
                             "will be treated as an older run and skipped")
    parser.add_argument("--out", default="output/confidence_report",
                        help="Output path without an extension (.csv and .json will be created)")
    args = parser.parse_args()

    pipeline_files = {"verification": args.verification,
                      "gaps": args.gaps, "conflicts": args.conflicts,
                      "opportunities": args.opportunities}
    used, skipped = [], []
    if any(pipeline_files.values()):
        items, used, skipped = build_pipeline_claims(pipeline_files,
                                                     since=args.since)
        print("Confidence Engine: pipeline mode — "
              f"{len(items)} claims built from real engine output")
        for u in used:
            print(f"  used: {u}")
        for s in skipped:
            print(f"  skipped: {s}")
        if not items:
            print("Error: no claim was built — see the reason above. "
                  "No label was applied to the demo examples.",
                  file=sys.stderr)
            return 1
    elif args.demo or not args.input_json:
        items = DEMO_CLAIMS
        print("Confidence Engine: demo mode — our real examples")
    else:
        path = Path(args.input_json)
        if not path.exists():
            print(f"Input file not found: {path}", file=sys.stderr)
            return 1
        items = strict_json_loads(path.read_text(encoding="utf-8"))
        if isinstance(items, dict):
            items = [items]

    results = [assess_claim(item) for item in items]
    for r in results:
        print(f"  [{r['label']:<10}] {r['claim']}")
        for reason in r["reasons"]:
            print(f"               - {reason}")

    counts = {}
    for r in results:
        counts[r["label"]] = counts.get(r["label"], 0) + 1

    out_base = Path(args.out)
    out_base.parent.mkdir(parents=True, exist_ok=True)
    with out_base.with_suffix(".csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["claim", "label", "reasons",
                                                "source_ref"])
        writer.writeheader()
        for r in results:
            writer.writerow({"claim": r["claim"], "label": r["label"],
                             "reasons": " | ".join(r["reasons"]),
                             "source_ref": strict_json_dumps(r.get("source_ref", {}),
                                                      ensure_ascii=False)})
    mode = "pipeline" if any(pipeline_files.values()) else (
        "demo" if (args.demo or not args.input_json) else "claims_file")
    payload = {
        "engine": "confidence_engine v0.2 (draft, rule-based)",
        "mode": mode,
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "inputs_used": used,
        "inputs_skipped": skipped,
        "counts": counts,
        "results": results,
        "note": ("The label reflects the state of the evidence, not a guarantee that the claim is true. "
                 "Gap/Conflict/Opportunity signals are "
                 "Hypothesis until review and testing; a ranking is not proof. "
                 "Nothing was written to the register."),
    }
    if mode == "pipeline":
        claims_path = Path(str(out_base) + "_claims.json")
        claims_path.write_text(strict_json_dumps(
            {"mode": "pipeline", "inputs_used": used,
             "inputs_skipped": skipped, "claims": items},
            indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Claims built: {claims_path}")
    out_base.with_suffix(".json").write_text(
        strict_json_dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print("Result:", ", ".join(f"{k} {v}" for k in LABELS if k in counts for v in [counts[k]]))
    print(f"Report: {out_base.with_suffix('.csv')} and {out_base.with_suffix('.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
