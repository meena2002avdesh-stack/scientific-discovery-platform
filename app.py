#!/usr/bin/env python3
"""ProblemVerdict — Problem → Evidence → Hypothesis → Test.

Streamlit app, read-only: it reads master_evidence_register.csv and never changes it.
6 screens: Home, Problems List, Problem Detail, Failure Memory,
Opportunity Ranking, Confidence Claims.
The Failure Memory screen is filled from real data: the Reproducibility engine's
failure_memory.json (failed tests) and the pipeline_run records in test_log.jsonl
— all read-only; nothing can be edited or deleted from here.
The Opportunity Ranking screen reads the Opportunity Miner's opportunities.json:
ranking, Hypothesis claim and its sources in one place,
read-only. If the file is not found, the screen states that honestly; it does not invent data.
Confidence Claims screen pipeline_output/confidence_report_claims.json
reads it. The truth is that that file contains only input claims —
the label and reason are not in it; they are in the Confidence Engine report
(confidence_report.json, in the same folder), in its results.
So the screen joins the label/reason from there by exact claim-text match.
If there is no match, no label is invented; the reason is shown.
With each problem, both the primary mapping from the original 25 domains
(domain_mapping.json, source ../DOMAIN_MAPPING_DEC24.md) and the
proposed domain are shown. For the 5 flagged proposed domains, the
decision was made on 24 December 2026
(../DOMAIN_DECISION_SHEET_DEC24.md): the original 25 stay, no new domain,
#1-10 in a separate Platform Capability category, and Education (#23)'s
original domain is Computer Science & Software. The flag note now means:
the decision has been made. The laptop database check on
27 December 2026 confirmed 25 domain rows and the register was imported
into evidence_register (100 rows, Ready for review 100, Partial 100).
Mapping register rows into the problems table is still pending, so the
mapping remains Partial. If the mapping file is not found,
only the proposed domain is shown, with the reason; no domain is
invented.
Design: ../DASHBOARD_DESIGN.md (Section 3 card, Section 6 never-rules).

To run (on a laptop):
    pip install -r requirements.txt
    streamlit run app.py
"""
import csv
import datetime
import difflib
import json
import os
import re
import time
from collections import Counter
from functools import lru_cache

try:
    import streamlit as st
except ImportError:  # so syntax/data tests can run without streamlit
    st = None

BASE = os.path.dirname(os.path.abspath(__file__))
import sys
if BASE not in sys.path:
    sys.path.insert(0, BASE)
try:
    import upload_feature
except ImportError:  # upload module missing: Home says so honestly
    upload_feature = None
try:
    import workspace_feature
except ImportError:  # workspace module missing: screen says so honestly
    workspace_feature = None
try:
    import autonomous_workflow
except ImportError:  # autonomous module missing: upload section says so
    autonomous_workflow = None
try:
    import paper_finder_live
except ImportError:  # paper finder missing: Find papers buttons say so
    paper_finder_live = None
try:
    import ai_brain
except ImportError:  # AI brain missing: explanation section says so
    ai_brain = None
try:
    import cloud_workspace
except ImportError:  # cloud module missing: workspace stays local, says so
    cloud_workspace = None


SCREENS = ["Home", "My Workspace", "Problems List", "Problem Detail",
           "Failure Memory", "Opportunity Ranking", "Confidence Claims",
           "Help"]


def goto(screen, problem_label=None):
    """Navigation callback: switch screen (and optionally problem)."""
    st.session_state["screen"] = screen
    if problem_label:
        st.session_state["detail_choice"] = problem_label


def _resolve_path(*candidates):
    """Return the first candidate path that exists.

    On Streamlit Cloud the data files sit next to app.py in the
    repository root, so same-folder candidates are listed first.
    Locally the dashboard lives in dashboard/ and the data files are
    in the parent project folder, so those paths are the fallback.
    If no candidate exists, return the first (same-folder) one so
    the error message names the expected location; no data is invented.
    """
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return candidates[0]


DEFAULT_CSV = _resolve_path(
    os.path.join(BASE, "master_evidence_register.csv"),
    os.path.join(BASE, "..", "master_evidence_register.csv"),
)
REPRO_OUTPUT = os.path.join(BASE, "..", "engines", "reproducibility", "output")
DEFAULT_FAILURE_MEMORY = _resolve_path(
    os.path.join(BASE, "failure_memory.json"),
    os.path.join(REPRO_OUTPUT, "failure_memory.json"),
)
DEFAULT_TEST_LOG = _resolve_path(
    os.path.join(BASE, "test_log.jsonl"),
    os.path.join(REPRO_OUTPUT, "test_log.jsonl"),
)
DEFAULT_OPPORTUNITIES = _resolve_path(
    os.path.join(BASE, "opportunities.json"),
    os.path.join(BASE, "..", "engines", "opportunity_miner", "output",
                 "opportunities.json"),
)
# The claims file has no label/reason (only input claims);
# label/reason come from the sibling confidence_report.json by matching
# (see load_confidence_claims).
DEFAULT_CONFIDENCE_CLAIMS = _resolve_path(
    os.path.join(BASE, "confidence_report_claims.json"),
    os.path.join(BASE, "..", "pipeline_output",
                 "confidence_report_claims.json"),
)
CONFIDENCE_ORDER = ["Verified", "Partial", "Hypothesis", "Unverified"]
NO_LABEL = "No label record"
DEFAULT_DOMAIN_MAPPING = _resolve_path(
    os.path.join(BASE, "domain_mapping.json"),
    os.path.join(BASE, "..", "domain_mapping.json"),
)
NO_ORIGINAL_DOMAIN = "Not decided (no domain in the mapping record)"
NO_MAPPING_RECORD = "No mapping record"

CRITERIA = [
    ("score_scientific_evidence", "Scientific evidence"),
    ("score_human_impact", "Human impact"),
    ("score_existing_solution_limitations", "Limitations of existing solutions"),
    ("score_innovation_potential", "Innovation potential"),
    ("score_technical_feasibility", "Technical feasibility"),
    ("score_zero_rupee_mvp_feasibility", "₹0 MVP feasibility"),
    ("score_business_potential", "Business potential"),
]

CONFIDENCE_LABEL = {
    "Verified": "🟢 Verified — confirmed by reliable sources",
    "Partial": "🟡 Partial — some evidence exists, gaps remain",
    "Hypothesis": "🔵 Hypothesis — an idea, not yet tested",
    "Unverified": "⚪ Unverified — not yet checked",
}

# Failure Memory — a failed result will never be hidden (DASHBOARD_DESIGN.md §6).
# This hardcoded entry is only a fallback: it is shown, with a label, when
# failure_memory.json is not found. Real data comes from the file (load_failure_memory).
FAILURE_ENTRIES = [
    {
        "problem": "Space Debris Management and Identification (#22 + #26)",
        "hypothesis": "Dangerous derelict LEO objects can be identified from a "
                      "congestion/RCS/persistence/derelict score.",
        "criteria": "Enrichment ≥ 2.0×, AUC ≥ 0.65, altitude-only margin ≥ 0.05 "
                    "(fixed in advance, locked).",
        "result": "23 Dec 2026 dry run (real CelesTrak/SOCRATES data): enrichment "
                  "1.65× FAIL, AUC 0.496 FAIL, margin +0.189 PASS. Overall: FAIL.",
        "lesson": "Weights were not changed after seeing the result. A new hypothesis "
                  "will be tested only after being pre-registered separately.",
    },
]



# Historical records are append-only history and are never rewritten.
# A few early records were written in Hinglish; the dashboard shows an
# English display translation for those exact strings and labels the
# section as historical, while test_log.jsonl itself stays unchanged.
HISTORICAL_DISPLAY_TRANSLATIONS = {
    "Congestion, RCS, persistence aur derelict features se bana score (weights 0.35/0.25/0.20/0.20, pehle se tay) derelict LEO objects ko unke <5 km conjunction rate ke hisaab se rank kar sakta hai.":
        "A score built from congestion, RCS, persistence and derelict features (weights 0.35/0.25/0.20/0.20, fixed in advance) can rank derelict LEO objects by their <5 km conjunction rate.",
    "FAIL. 11,691 derelict LEO objects score hue, 172,681 SOCRATES conjunction rows. Enrichment 1.65x (chahiye tha 2.0x), AUC 0.496 (chahiye tha 0.65), margin +0.189 pass. Pehla score formula kamzor nikla. Weights result dekhkar nahi badle gaye. Ye dry run tha; final laptop run 27 Dec ko fresh data se hoga, criteria wahi rahenge.":
        "FAIL. 11,691 derelict LEO objects were scored from 172,681 SOCRATES conjunction rows. Enrichment 1.65x (required 2.0x), AUC 0.496 (required 0.65), margin +0.189 PASS. The first score formula was weak. Weights were not changed after seeing the result. This was a dry run; any later run keeps the same locked criteria.",
    "Failure Memory ka pehla record. Naya hypothesis ho to alag se pre-register karke test hoga.":
        "The first Failure Memory record. Any new hypothesis will be pre-registered separately before testing.",
    "Operational collision avoidance ka claim kabhi nahi":
        "No operational collision-avoidance claim is ever made",
    "Score ko true collision probability nahi kahenge":
        "The score is not called a true collision probability",
    "Free, bina registration/API key ke download; dry run Muse ki machine par asli data se hua":
        "Free download, no registration or API key; dry run on real data",
    "Public data; operational use ka claim nahi":
        "Public data; no operational-use claim",
    "Engines ek flow mein chal sakte hain aur Confidence ke labels is run ke Citation/Gap/Conflict output se bane asli claims par lagenge, demo examples par nahi.":
        "The engines can run in one flow, and Confidence labels will be applied to real claims built from this run's Citation/Gap/Conflict output, not to demo examples.",
    "Engines ek flow mein chal sakte hain aur Confidence ke labels is run ke Citation/Gap/Conflict/Opportunity output se bane asli claims par lagenge (har opportunity Hypothesis claim, source ke saath), demo examples par nahi.":
        "The engines can run in one flow, and Confidence labels will be applied to real claims built from this run's Citation/Gap/Conflict/Opportunity output (every opportunity a Hypothesis claim with its source), not to demo examples.",
    "Saare chune hue steps poore hue.":
        "All chosen steps completed.",
    "Chune hue steps poore hue":
        "Chosen steps completed",
    "Step 'confidence' par rate limit (HTTP 429) ke sanket mile. Pipeline yahi roki gayi — baaki steps chalaye nahi gaye. Free API key ya kuch der rukna iska ilaaj hai; key lena Avdesh ji ka decision hoga.":
        "A rate limit (HTTP 429) was detected at the 'confidence' step. The pipeline stopped there; the remaining steps were not run. A free API key or waiting is the remedy; taking a key is the owner's decision.",
    "Gap/Conflict sanket pakke nishkarsh nahi hain — review baaki hai":
        "Gap/Conflict signals are not firm conclusions — review remains",
    "Confidence label saboot ki sthiti hai, sachchai ki guarantee nahi":
        "A confidence label is the state of evidence, not a guarantee of truth",
    "Pipeline COMPLETED hona scientific discovery ka saboot nahi hai":
        "Pipeline COMPLETED is not proof of scientific discovery",
    "Opportunity ranking Hypothesis prastaav hai — business/willingness-to-pay unverified, ranking proof nahi hai":
        "Opportunity ranking is a Hypothesis proposal — business/willingness-to-pay unverified, ranking is not proof",
    "Pipeline input/output files (snapshot ke saath)":
        "Pipeline input/output files (with snapshot)",
    "Local files; network sirf Paper Finder/Citation Verifier steps mein":
        "Local files; network only in the Paper Finder/Citation Verifier steps",
    "Papers ke metadata open APIs se; register sirf padha gaya":
        "Paper metadata from open APIs; register read only",
    "Rate limit (HTTP 429) nahi aaya":
        "No rate limit (HTTP 429) occurred",
    "Record ke samay file nahi mili":
        "File not found at record time",
    "Register CSV badla nahi (hash ek raha)":
        "Register CSV unchanged (same hash)",
}


def display_text(value):
    """English display copy of historical record text; history is unchanged."""
    if isinstance(value, str):
        return HISTORICAL_DISPLAY_TRANSLATIONS.get(value, value)
    if isinstance(value, list):
        return [display_text(v) for v in value]
    if isinstance(value, dict):
        return {k: display_text(v) for k, v in value.items()}
    return value


# Plain-English display labels for raw technical tags. The underlying
# records keep their original values; only what the user sees changes.
TAG_LABELS = {
    "future_work": "future work",
    "data_method_gap": "data or method gap",
    "number_difference_within_rounding_tolerance":
        "number difference within rounding tolerance",
    "unit_or_definition_difference": "unit or definition difference",
    "number_difference": "number difference",
    "context_gap": "context gap",
    "approach_divergence": "approach divergence",
    "claim_words": "claim-heavy words",
    "near_duplicate_titles": "near-duplicate titles",
    "citation_verifier": "Citation Verifier",
    "gap_finder": "Gap Finder",
    "conflict_analyzer": "Conflict Analyzer",
    "cross_field_connector": "Cross-Field Connector",
    "opportunity_miner": "Opportunity Miner",
    "confidence_engine": "Confidence Engine",
    "paper_finder": "Paper Finder",
    "hypothesis_to_test": "Hypothesis-to-Test",
    "originality_checker": "Originality Checker",
    "scientific_evidence": "scientific evidence",
    "human_impact": "human impact",
    "existing_solution_limitations": "existing-solution limitations",
    "innovation_potential": "innovation potential",
    "technical_feasibility": "technical feasibility",
    "zero_rupee_mvp_feasibility": "₹0 MVP feasibility",
    "zero_rupee_mvp": "₹0 MVP feasibility",
    "business_potential": "business potential",
    "unique_no": "problem number",
    "display_name": "display name",
    "score_scientific_evidence": "scientific evidence score",
    "score_human_impact": "human impact score",
    "score_existing_solution_limitations":
        "existing-solution limitations score",
    "score_innovation_potential": "innovation potential score",
    "score_technical_feasibility": "technical feasibility score",
    "score_zero_rupee_mvp_feasibility": "₹0 MVP feasibility score",
    "score_business_potential": "business potential score",
    "stopped_here": "stopped here",
    "not_run": "not run yet",
}

ENGINE_LABELS = {
    "paper_finder": "Paper Finder",
    "citation_verifier": "Citation Verifier",
    "gap_finder": "Gap Finder",
    "conflict_analyzer": "Conflict Analyzer",
    "cross_field_connector": "Cross-Field Connector",
    "opportunity_miner": "Opportunity Miner",
    "confidence_engine": "Confidence Engine",
    "hypothesis_to_test": "Hypothesis-to-Test",
    "originality_checker": "Originality Checker",
    "reproducibility": "Reproducibility",
}

STEP_LABELS = {
    "paper_finder": "Paper Finder",
    "citation_verifier": "Citation Verifier",
    "gap": "Gap Finder",
    "conflict": "Conflict Analyzer",
    "cross_field": "Cross-Field Connector",
    "opportunity": "Opportunity Miner",
    "confidence": "Confidence Engine",
    "hypothesis": "Hypothesis-to-Test",
    "originality": "Originality Checker",
    "reproducibility": "Failure Memory",
}
STEP_STATUS = {
    "done": "completed",
    "stopped_here": "stopped here",
    "skipped": "skipped",
    "failed": "failed",
    "not_run": "not run",
}


def clean_display_text(value):
    """User-visible copy with no internal paths or raw technical tags.

    URLs and DOIs are protected first, so a DOI such as
    10.3390/app13042660 is shown exactly as recorded and is never
    glued to replacement text. Ordinary word/word prose (for example
    "Gap/Conflict signals") is not a path and is left alone. Only
    known internal locations (engines/..., pipeline output folders,
    absolute system paths, internal data files) become friendly
    labels. The stored records themselves are never changed.
    """
    if not isinstance(value, str):
        return value
    protected = []

    def protect(match):
        protected.append(match.group(0))
        return f"\x00{len(protected) - 1}\x00"

    text = re.sub(r"https?://[^\s'\")\]]+", protect, value)
    text = re.sub(r"\b10\.\d{4,9}/[^\s'\")\]]+", protect, text)
    # Recorded pipeline snapshot path -> friendly sentence.
    text = re.sub(r"Snapshot:\s*\S+",
                  "A recorded snapshot was saved", text)
    # Pipeline step strings: citation_verifier=done -> Citation Verifier: completed
    text = re.sub(
        r"\b(" + "|".join(STEP_LABELS) + r")=(" +
        "|".join(STEP_STATUS) + r")\b",
        lambda m: f"{STEP_LABELS[m.group(1)]}: {STEP_STATUS[m.group(2)]}",
        text)
    # Register references: master_evidence_register.csv unique_no=42 -> problem 42
    text = re.sub(r"master_evidence_register\.csv\s+unique_no=(\d+)",
                  r"problem \1", text)
    text = re.sub(r"\bunique_no=(\d+)", r"problem \1", text)
    text = text.replace("master_evidence_register.csv", "the problem register")
    # Internal engine folders -> friendly engine names.
    text = re.sub(
        r"\bengines/([a-z_]+)(?:/[\w.-]+)*/?",
        lambda m: ENGINE_LABELS.get(
            m.group(1), m.group(1).replace("_", " ").title()) + " engine",
        text)
    # Other known internal locations and absolute system paths.
    text = re.sub(r"\b(?:pipeline_output[\w-]*|pilot_[a-z_]+|output|data)"
                  r"/[\w./-]+", "recorded data", text)
    text = re.sub(r"\bdashboard/[\w.-]+\.(?:jsonl?|csv|md|py|txt)\b",
                  "recorded data", text)
    text = re.sub(r"(?<![\w.-])/(?:mount|tmp|home|Users|var|etc)"
                  r"/[^\s'\")\]]+", "recorded data", text)
    text = re.sub(r"[A-Za-z]:\\[^\s'\")\]]+", "recorded data", text)
    # Internal note/data file names.
    text = re.sub(r"\b[A-Z][A-Z0-9_]*\.md\b", "internal project notes", text)
    text = re.sub(r"\b[\w.-]+\.(?:jsonl?|csv|py|txt)\b",
                  "recorded data", text)
    # Raw snake_case tags -> plain English (longest first).
    for tag in sorted(TAG_LABELS, key=len, reverse=True):
        text = re.sub(r"\b" + re.escape(tag) + r"\b", TAG_LABELS[tag], text)
    text = text.replace("(DOI none)", "(no DOI)")
    text = re.sub(r" {2,}", " ", text)
    text = re.sub(r" ([,.;:])", r"\1", text)
    text = text.replace("saved..", "saved.")
    for i, original in enumerate(protected):
        text = text.replace(f"\x00{i}\x00", original)
    return text


# Keys whose values are identifiers, links or dates: shown exactly as
# recorded, never passed through the display cleaner.
_CLEAN_SKIP_KEYS = {"id", "doi", "dois", "url", "recorded_utc", "test_date",
                    "generated_utc", "checked_at_utc", "source_date"}


def clean_payload(value, key=None):
    """Display-clean every string in a loaded copy; files stay unchanged."""
    if isinstance(value, str):
        return value if key in _CLEAN_SKIP_KEYS else clean_display_text(value)
    if isinstance(value, list):
        return [clean_payload(v, key) for v in value]
    if isinstance(value, dict):
        return {k: clean_payload(v, k) for k, v in value.items()}
    return value


def friendly_value(value):
    """Human-readable English for raw technical values."""
    if value is True:
        return "Yes"
    if value is False:
        return "No"
    if value is None or value == "":
        return "No record"
    if isinstance(value, str):
        known = {
            "not_run": "Not run yet",
            "not run yet": "Not run yet",
            "STOPPED_EARLY": "Stopped early",
            "COMPLETED": "Completed",
            "PASS": "PASS",
            "FAIL": "FAIL",
            "high": "High",
            "medium": "Medium",
            "low": "Low",
            # Legacy domain-mapping value; display-only English label.
            # The stored mapping record is not changed.
            "Kareeb": "Nearest",
            "Seedha": "Direct",
            "FLAG": "Flagged",
        }
        known.update({k: v for k, v in TAG_LABELS.items()
                      if k in ENGINE_LABELS or "_" in k})
        if value in known:
            label = known[value]
            return label[:1].upper() + label[1:]
        if "_" in value and " " not in value:
            return clean_display_text(
                value.replace("_", " ").strip().capitalize())
        return clean_display_text(value)
    return value


def friendly_label(field):
    labels = {
        "source_type": "Source type",
        "citation_status": "Citation status",
        "independent_sources": "Independent sources",
        "data_type": "Data type",
        "test_status": "Test status",
        "reproduced": "Reproduced",
        "conflicts": "Conflicts",
        "unique_no": "Problem number",
        "original_ids": "Original ID",
        "register_row": "Register row",
        "register_confidence": "Register confidence",
        "opportunity_score": "Opportunity score",
        "total_score": "Total score",
        "zero_rupee_mvp": "₹0 MVP feasibility",
        "innovation": "Innovation",
        "limitations_gap": "Limitations and research gap",
        "business_signal": "Business signal",
        "cross_field": "Cross-field connection",
        "engine": "Engine",
        "kind": "Signal kind",
        "priority": "Priority",
        "severity": "Severity",
        "status": "Citation status",
        "registry": "Registry",
        "doi": "DOI",
        "dois": "DOIs",
        "gap_note": "Gap note",
        "rank": "Rank",
    }
    return labels.get(field, field.replace("_", " ").capitalize())


def _load_failure_memory_uncached(path=DEFAULT_FAILURE_MEMORY):
    """Read failure_memory.json read-only.

    Returns (failures, note): failures is a list, and the note honestly states
    where the data came from. If the file is missing or corrupt, an empty list and
    the reason — the dashboard does not invent data, and does not hide it either.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            payload = json.load(fh)
    except OSError as exc:
        return [], "Failure Memory data was not found — no record was invented."
    except json.JSONDecodeError as exc:
        return [], "Failure Memory data could not be read — no record was invented."
    failures = clean_payload(display_text(payload.get("failures") or []))
    note = (f"Source: recorded Failure Memory · total records "
            f"{payload.get('total_records', '?')}, fail {len(failures)} · "
            f"report generated {payload.get('generated_utc', 'no date record')}")
    return failures, note


def _load_pipeline_runs_uncached(path=DEFAULT_TEST_LOG):
    """Read only pipeline_run records from test_log.jsonl, read-only.

    Returns (runs, note). A pipeline stopping is not a scientific failure,
    so these are shown in a separate section from Failure Memory.
    A corrupt line is not silently skipped — its count appears in the note.
    """
    runs, bad_lines = [], 0
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    bad_lines += 1
                    continue
                if record.get("record_type") == "pipeline_run":
                    runs.append(clean_payload(display_text(record)))
    except OSError as exc:
        return [], "Recorded test log was not found — no record was invented."
    note = f"Source: recorded test log · pipeline runs {len(runs)}"
    if bad_lines:
        note += f" · {bad_lines} corrupt line(s) found, checking is necessary"
    return runs, note


def _load_test_records_uncached(path=DEFAULT_TEST_LOG):
    """Read recorded test results (PASS and FAIL) from test_log.jsonl.

    Pipeline runs are excluded here because they have their own section.
    Returns (records, note); corrupt lines are counted, never hidden.
    """
    records, bad_lines = [], 0
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    bad_lines += 1
                    continue
                if record.get("record_type") != "pipeline_run":
                    records.append(clean_payload(display_text(record)))
    except OSError as exc:
        return [], "Recorded test log was not found — no record was invented."
    note = f"Source: recorded test log · recorded tests {len(records)}"
    if bad_lines:
        note += f" · {bad_lines} corrupt line(s) found, checking is necessary"
    return records, note


def _load_opportunities_uncached(path=DEFAULT_OPPORTUNITIES):
    """Read opportunities.json read-only.

    Returns (payload, note): payload is the full dict or None. If the file is
    missing, corrupt, or has no 'opportunities' list, None and the reason —
    the dashboard does not invent a ranking, and shows no fallback data either.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            payload = json.load(fh)
    except OSError as exc:
        return None, "Opportunity ranking data was not found — no ranking was invented."
    except json.JSONDecodeError as exc:
        return None, "Opportunity ranking data could not be read — no ranking was invented."
    if not isinstance(payload, dict) or not isinstance(
            payload.get("opportunities"), list):
        return None, ("Opportunity ranking data has no ranking list — "
                      "check the file; no ranking was invented.")
    payload = clean_payload(payload)
    note = (f"Source: recorded opportunity ranking · ranking generated "
            f"{payload.get('generated_utc', 'no date record')} · "
            f"out of {payload.get('problems_total', '?')} total problems, "
            f"{payload.get('scored', '?')} scored, "
            f"{payload.get('unscored_excluded', '?')} unscored excluded from the ranking")
    return payload, note


def _confidence_report_path(claims_path):
    """Path of the report file alongside the claims file.

    confidence_report_claims.json -> confidence_report.json
    (the Confidence Engine creates a separate _claims.json with --out).
    If the name does not follow this pattern, None — we do not guess a file to open.
    """
    if claims_path.endswith("_claims.json"):
        return claims_path[: -len("_claims.json")] + ".json"
    return None


def _read_json(path):
    """(payload, error_note) — if there is an error, payload is None and the reason is clear."""
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh), ""
    except OSError as exc:
        return None, "data was not found."
    except json.JSONDecodeError as exc:
        return None, "data could not be read."


def _load_confidence_claims_uncached(path=DEFAULT_CONFIDENCE_CLAIMS):
    """Read confidence claims read-only, with label/reason.

    Returns (payload, note): payload is a normalized dict or None.
    The truth is: confidence_report_claims.json contains only input claims
    (claim, source fields, source_ref) — label/reason are NOT
    in it. They are in the Confidence Engine report
    (confidence_report.json), in its 'results', so
    here label/reason are joined from there by exact claim-text match.
    If the report is missing or corrupt, or a claim has no match,
    that claim is shown without a label and the reason appears in warnings
    — the dashboard does not apply a label itself, and does not invent one either.
    confidence_report.json itself (the file with results) can also be given
    from the sidebar; then label/reason come from that same file.
    If the file is missing, corrupt, or has no 'claims'/'results' list,
    None and the reason — never fake data.
    """
    payload, error = _read_json(path)
    if payload is None:
        return None, f"Confidence claims {error}"
    if not isinstance(payload, dict) or not (
            isinstance(payload.get("claims"), list)
            or isinstance(payload.get("results"), list)):
        return None, ("The confidence file has no 'claims' or 'results' list "
                      "— check the file; no claims were invented.")

    warnings = []
    report = None
    if isinstance(payload.get("results"), list):
        # The report file itself was given: label/reason are in it.
        raw_claims = payload["results"]
        report = payload
        report_path = path
    else:
        raw_claims = payload["claims"]
        report_path = _confidence_report_path(path)
        if report_path is None:
            warnings.append(
                "Label/reason cannot be shown: this file's name does not end "
                "in the expected format, so the alongside report was not guessed. "
                "Claims are shown without labels.")
        else:
            report, error = _read_json(report_path)
            if report is None:
                warnings.append(
                    "Label/reason cannot be shown: the confidence report "
                    f"{error} Claims are shown without labels.")
            elif not isinstance(report, dict) or not isinstance(
                    report.get("results"), list):
                warnings.append(
                    "Label/reason cannot be shown: the confidence report "
                    "has no results list. Claims are shown without labels.")
                report = None

    # Join report results by claim text; if the same claim appears twice,
    # matches are taken one by one in order, never reused.
    results_by_claim = {}
    if report is not None and report is not payload:
        for result in report["results"]:
            if isinstance(result, dict) and result.get("claim"):
                results_by_claim.setdefault(result["claim"], []).append(result)

    claims, bad_entries, unmatched = [], 0, 0
    for entry in raw_claims:
        if not isinstance(entry, dict) or not (
                isinstance(entry.get("claim"), str) and entry["claim"].strip()):
            bad_entries += 1
            continue
        claim = display_text(dict(entry))
        if report is payload:
            pass  # label/reasons are in this entry (or are not)
        elif report is not None:
            matches = results_by_claim.get(claim["claim"]) or []
            if matches:
                matched = matches.pop(0)
                claim["label"] = matched.get("label")
                claim["reasons"] = display_text(matched.get("reasons"))
            else:
                unmatched += 1
        if not isinstance(claim.get("label"), str) or not claim["label"].strip():
            claim["label"] = None
        reasons = claim.get("reasons")
        if isinstance(reasons, str):
            reasons = [reasons]
        claim["reasons"] = [r for r in reasons if isinstance(r, str)] \
            if isinstance(reasons, list) else []
        if not isinstance(claim.get("source_ref"), dict):
            claim["source_ref"] = {}
        claims.append(claim)

    if bad_entries:
        warnings.append(f"{bad_entries} corrupt entr(ies) found (no claim text) "
                        "— they were skipped; checking is necessary.")
    if unmatched:
        warnings.append(f"{unmatched} claim(s) had no exact match in the report "
                        "— no label was applied to them. "
                        "The report may be from a different run.")
    claims = clean_payload(claims)
    counts = Counter(c["label"] or NO_LABEL for c in claims)
    meta = report if isinstance(report, dict) else payload
    normalized = {
        "claims": claims,
        "counts": counts,
        "warnings": warnings,
        "mode": meta.get("mode") or payload.get("mode"),
        "checked_at_utc": meta.get("checked_at_utc"),
        "inputs_used": clean_payload(meta.get("inputs_used") or payload.get("inputs_used") or []),
        "inputs_skipped": clean_payload(meta.get("inputs_skipped")
        or payload.get("inputs_skipped") or []),
        "report_note": clean_display_text(meta.get("note")),
        "report_path": report_path if report is not None else None,
    }
    note = (f"Source: recorded confidence claims · total claims {len(claims)} · "
            f"label/reason report: "
            f"{'available' if normalized['report_path'] else 'not found (reason below)'} · "
            f"report generated {normalized['checked_at_utc'] or 'no date record'}")
    return normalized, note


_ROW_KEEP_EXACT = {"unique_no", "original_ids", "display_name",
                   "name_status", "proposed_domain", "confidence",
                   "register_status"}


def _load_rows_uncached(path=DEFAULT_CSV):
    """Read the register CSV read-only. Return the list of rows.

    Descriptive text is display-cleaned in the loaded copy only
    (internal paths and raw tags become friendly labels); the CSV
    file, names, IDs, scores and confidence are unchanged.
    """
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for row in rows:
        for field, value in row.items():
            if field not in _ROW_KEEP_EXACT and isinstance(value, str):
                row[field] = clean_display_text(value)
    return rows


def _load_domain_mapping_uncached(path=DEFAULT_DOMAIN_MAPPING):
    """Read domain_mapping.json read-only (primary mapping proposal).

    Returns (payload, note): payload is a normalized dict or None.
    The source is ../DOMAIN_MAPPING_DEC24.md; the register CSV was not changed
    by this and no database import happened. If the file is missing,
    corrupt, or has no 'mappings' dict, None and the reason —
    the dashboard does not invent an original domain; it only shows the proposed
    domain. A corrupt entry is not silently skipped:
    its count appears in the note. For flagged entries, the decision
    was made on 24 December 2026; the flag now means that
    final confirmation of the original 25 from the laptop
    database on 27 December 2026 confirmed 25 domain rows; mapping into
    the problems table is still pending (Partial).
    """
    payload, error = _read_json(path)
    if payload is None:
        return None, f"Domain mapping {error}"
    if not isinstance(payload, dict) or not isinstance(
            payload.get("mappings"), dict) or not payload["mappings"]:
        return None, ("Domain mapping data has no mapping list "
                      "— no original domain was invented.")
    original_25 = payload.get("original_25_domains")
    original_25 = [d for d in original_25 if isinstance(d, str)] \
        if isinstance(original_25, list) else []
    mappings, bad_entries = {}, 0
    for proposed, entry in payload["mappings"].items():
        if not isinstance(proposed, str) or not proposed.strip() \
                or not isinstance(entry, dict) \
                or not (entry.get("original_domain") is None
                        or (isinstance(entry.get("original_domain"), str)
                            and entry["original_domain"].strip())) \
                or (original_25 and entry.get("original_domain") is not None
                    and entry["original_domain"] not in original_25):
            bad_entries += 1
            continue
        mappings[proposed] = {
            "original_domain": entry.get("original_domain"),
            "mapping_type": entry.get("mapping_type") or "",
            "flagged": bool(entry.get("flagged")),
            "reason": clean_display_text(entry.get("reason") or ""),
            "problems_in_register": entry.get("problems_in_register"),
        }
    if not mappings:
        return None, ("No valid entry was found in the domain mapping "
                      "— no original domain was invented.")
    flagged = sorted(p for p, e in mappings.items() if e["flagged"])
    normalized = {
        "mappings": mappings,
        "original_25_domains": original_25,
        "flagged_proposed_domains": flagged,
        "source": payload.get("source"),
        "source_date": payload.get("source_date"),
        "mapping_note": clean_display_text(payload.get("note")),
    }
    note = (f"Domain mapping source: recorded domain decision "
            f"({normalized['source_date'] or 'no date record'}) · "
            f"{len(mappings)} proposed domains → original 25 domains "
            f"(primary mapping proposal) · flagged {len(flagged)}: "
            f"{', '.join(flagged) if flagged else 'none'} — "
            "the decision on these was made on 24 Dec 2026; "
            "the laptop database check on 27 Dec 2026 confirmed "
            "25 domain rows, and mapping into the problems table "
            "is still pending (Partial)")
    if bad_entries:
        note += f" · {bad_entries} corrupt entr(ies) skipped; checking is necessary"
    return normalized, note



# --- Performance cache (29 Dec 2026) -------------------------------------
# Streamlit reruns the whole script on every click/keystroke. Without a
# cache, the register CSV (336 KB, display-cleaning every field) and the
# JSON data files were re-read and re-parsed on every rerun, which made
# the site feel slow and refreshes heavy. Loaders below are cached by
# file path + modification time + size, so a changed file is re-read and
# an unchanged file is served from memory. Data is never altered.
_FILE_CACHE = {}


def _file_stamp(path):
    try:
        info = os.stat(path)
        return (info.st_mtime_ns, info.st_size)
    except OSError:
        return None


def _cached_load(name, path, loader):
    stamp = _file_stamp(path)
    if stamp is None:
        return loader(path)  # missing file: honest note, never cached
    key = (name, os.path.abspath(path), stamp)
    if key not in _FILE_CACHE:
        if len(_FILE_CACHE) > 32:
            _FILE_CACHE.clear()
        _FILE_CACHE[key] = loader(path)
    return _FILE_CACHE[key]


def load_failure_memory(path=DEFAULT_FAILURE_MEMORY):
    return _cached_load("failure", path, _load_failure_memory_uncached)


def load_pipeline_runs(path=DEFAULT_TEST_LOG):
    return _cached_load("pipeline", path, _load_pipeline_runs_uncached)


def load_test_records(path=DEFAULT_TEST_LOG):
    return _cached_load("tests", path, _load_test_records_uncached)


def load_opportunities(path=DEFAULT_OPPORTUNITIES):
    return _cached_load("opportunities", path, _load_opportunities_uncached)


def load_confidence_claims(path=DEFAULT_CONFIDENCE_CLAIMS):
    # The joined label/reason also depends on the alongside report file.
    report = _confidence_report_path(path)
    stamp = (_file_stamp(path), _file_stamp(report) if report else None)
    if stamp[0] is None:
        return _load_confidence_claims_uncached(path)
    key = ("confidence", os.path.abspath(path), stamp)
    if key not in _FILE_CACHE:
        _FILE_CACHE[key] = _load_confidence_claims_uncached(path)
    return _FILE_CACHE[key]


def load_rows(path=DEFAULT_CSV):
    return _cached_load("rows", path, _load_rows_uncached)


def load_domain_mapping(path=DEFAULT_DOMAIN_MAPPING):
    return _cached_load("domains", path, _load_domain_mapping_uncached)


def domain_entry(row, domain_mapping):
    """The mapping entry for the row's proposed_domain, or None.

    domain_mapping is the payload from load_domain_mapping (or None when
    the file was not found). The row may be a register row or an
    opportunity dict — both contain proposed_domain.
    """
    if not isinstance(domain_mapping, dict):
        return None
    mappings = domain_mapping.get("mappings")
    if not isinstance(mappings, dict):
        return None
    return mappings.get((row.get("proposed_domain") or "").strip())


def original_domain_name(row, domain_mapping):
    """The original domain name, or an honest placeholder.

    If the mapping did not load / no record is found, NO_MAPPING_RECORD;
    if there is an entry but it has no original domain,
    NO_ORIGINAL_DOMAIN. A name is never invented.
    """
    entry = domain_entry(row, domain_mapping)
    if entry is None:
        return NO_MAPPING_RECORD
    return entry.get("original_domain") or NO_ORIGINAL_DOMAIN


def flagged_domain_note(entry):
    """The note shown for a flagged proposed domain, or empty."""
    if not entry or not entry.get("flagged"):
        return ""
    note = ("⚠ Flag: the decision on this proposed domain was made on "
            "24 December 2026 (the original 25 domains stay, no new "
            "domain). The laptop database check on 27 December 2026 "
            "confirmed 25 domain rows; mapping into the problems table "
            "is still pending, so confidence is Partial.")
    if entry.get("reason"):
        note += f" Reason: {entry['reason']}"
    return note


def domain_text(row, domain_mapping):
    """Original (25) + proposed domain in one line, honestly."""
    proposed = (row.get("proposed_domain") or "").strip() or "no record"
    entry = domain_entry(row, domain_mapping)
    if entry is None:
        return (f"Domain: {proposed} (proposed) · Original domain "
                "(of the 25): No mapping record found — the reason "
                "is in the domain mapping note; no domain was "
                "invented")
    original = entry.get("original_domain")
    if not original:
        return (f"Original domain (of the 25): not in the mapping record · "
                f"Proposed domain: {proposed}")
    return (f"Original domain (of the 25, primary mapping): "
            f"{original} · Proposed domain: {proposed}")


def is_reconstructed(row):
    status = row.get("name_status") or ""
    return "Reconstructed" in status or "Adopted final name" in status


def total_score(row):
    """Score as an int, or None if not scored (never 0)."""
    raw = (row.get("total_score") or "").strip()
    try:
        return int(float(raw)) if raw else None
    except ValueError:
        return None


def score_text(row):
    s = total_score(row)
    return f"{s} / 35" if s is not None else "Not scored yet"


# --- Problem search -------------------------------------------------------
# First-user check (28 Dec 2026): "climat changing problam for farmer"
# returned 0 results because the old search needed the whole typed phrase
# to appear word-for-word. Search now works word by word: stopwords are
# ignored, spelling variants match fuzzily (climat -> climate,
# farmer -> farmers), and problems matching more of the typed words
# rank first. No match still means an honest 0 -- nothing is invented.
SEARCH_STOPWORDS = {
    "a", "an", "and", "are", "for", "in", "is", "of", "on", "or",
    "problem", "problems", "problam", "problams", "the", "to", "with",
}
# (field, weight): name and domain count most, evidence text least.
SEARCH_FIELDS = (
    ("display_name", 5.0),
    ("original_ids", 5.0),
    ("proposed_domain", 3.0),
    ("scope_note", 2.0),
    ("problem_description", 2.0),
    ("scientific_evidence", 1.0),
    ("existing_technology", 1.0),
    ("limitations", 1.0),
    ("research_gap", 1.0),
    ("new_hypothesis", 1.0),
    ("dataset", 1.0),
)


def _search_tokens(text):
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def _token_variants(token):
    """Light stemming so changing/change and farmers/farmer meet."""
    variants = {token}
    for suffix in ("ing", "ed", "es", "s"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            variants.add(token[:-len(suffix)])
    return variants


@lru_cache(maxsize=200000)
def _token_match_quality(query_token, field_token):
    """1.0 exact, lower for prefix/fuzzy, 0.0 for no match."""
    if query_token == field_token:
        return 1.0
    if query_token.isdigit() or field_token.isdigit():
        return 0.0  # IDs/numbers match exactly or not at all
    q_vars = _token_variants(query_token)
    f_vars = _token_variants(field_token)
    if q_vars & f_vars:
        return 0.95
    if min(len(query_token), len(field_token)) >= 4 and (
            field_token.startswith(query_token)
            or query_token.startswith(field_token)):
        return 0.92
    if len(query_token) <= 3 or len(field_token) <= 3:
        return 0.0
    if query_token[0] != field_token[0]:
        return 0.0  # fuzzy spelling only, not a different word
    if abs(len(query_token) - len(field_token)) > 3:
        return 0.0
    best = 0.0
    for qv in q_vars:
        for fv in f_vars:
            matcher = difflib.SequenceMatcher(None, qv, fv)
            if matcher.real_quick_ratio() < 0.84:
                continue
            best = max(best, matcher.ratio())
    threshold = 0.85 if len(query_token) <= 4 else 0.84
    return best if best >= threshold else 0.0



_SEARCH_INDEX_CACHE = {}


def _search_index(rows, domain_mapping=None):
    """Tokenised search fields per row, built once and reused.

    Keyed by the identity of the (cached) rows list, so a reloaded
    register builds a fresh index and an unchanged one is reused on
    every rerun/keystroke instead of re-tokenising all evidence text.
    Tokens are grouped by first letter for fast fuzzy matching.
    """
    key = (id(rows), len(rows), id(domain_mapping))
    cached = _SEARCH_INDEX_CACHE.get(key)
    if cached is not None and cached[0] is rows:
        return cached[1]
    index = []
    for row in rows:
        field_tokens = []
        for field, weight in SEARCH_FIELDS:
            tokens = set(_search_tokens(row.get(field, "")))
            if tokens:
                grouped = {}
                for token in tokens:
                    grouped.setdefault(token[0], []).append(token)
                field_tokens.append((weight, grouped))
        entry = domain_entry(row, domain_mapping)
        if entry and entry.get("original_domain"):
            grouped = {}
            for token in set(_search_tokens(entry["original_domain"])):
                grouped.setdefault(token[0], []).append(token)
            field_tokens.append((3.0, grouped))
        index.append((row, field_tokens))
    _SEARCH_INDEX_CACHE.clear()
    _SEARCH_INDEX_CACHE[key] = (rows, index)
    return index


def search_problems(rows, query, domain_mapping=None):
    """Ranked fuzzy search over the register rows (read-only).

    Returns a list of dicts: {"row", "matched_words", "matched_count",
    "search_score"}, best first -- more matched query words first, then
    stronger (name/domain, closer spelling) matches, then total score.
    matched_words shows what matched, e.g. "climat -> climate".
    """
    query_tokens = []
    for token in _search_tokens(query):
        if token not in SEARCH_STOPWORDS and token not in query_tokens:
            query_tokens.append(token)
    if not query_tokens:
        return []
    results = []
    index = _search_index(rows, domain_mapping)
    for row, field_tokens in index:
        matched_words = []
        search_score = 0.0
        for q_token in query_tokens:
            best_quality, best_word, best_weighted = 0.0, None, 0.0
            if q_token.isdigit():
                # A number means a problem ID, not a number that happens
                # to appear inside evidence text.
                id_tokens = set(_search_tokens(row.get("original_ids", "")))
                id_tokens.add(str(row.get("unique_no", "")))
                if q_token in id_tokens:
                    best_word, best_weighted = q_token, 5.0
                if best_word:
                    search_score += best_weighted
                    if q_token not in matched_words:
                        matched_words.append(q_token)
                continue
            for weight, tokens in field_tokens:
                # Only tokens starting with the same letter can match
                # (exact, prefix, stem or fuzzy spelling), so the rest
                # of the evidence vocabulary is skipped.
                for f_token in tokens.get(q_token[0], ()):
                    quality = _token_match_quality(q_token, f_token)
                    if quality and quality * weight > best_weighted:
                        best_quality = quality
                        best_word = f_token
                        best_weighted = quality * weight
            if best_word:
                search_score += best_weighted
                label = (q_token if best_word == q_token
                         else f"{q_token} -> {best_word}")
                if label not in matched_words:
                    matched_words.append(label)
        if matched_words:
            results.append({
                "row": row,
                "matched_words": matched_words,
                "matched_count": len(matched_words),
                "search_score": round(search_score, 2),
            })
    results.sort(key=lambda r: (-r["matched_count"], -r["search_score"],
                                -(total_score(r["row"]) or 0),
                                r["row"].get("display_name", "")))
    return results


def name_badge(row):
    if is_reconstructed(row):
        return ('<span style="border:2px solid orange;color:orange;'
                'padding:2px 8px;border-radius:8px;font-weight:bold">'
                '⚠ Adopted final name — not a recovered original</span>')
    if "Merged" in (row.get("name_status") or ""):
        return f"`Merged {row.get('original_ids','')}`"
    if "New" in (row.get("name_status") or ""):
        return "`New — added by you`"
    return ""


def problem_card(row, domain_mapping=None):
    st.markdown(f"### #{row.get('original_ids','')}  {row.get('display_name','')}")
    badge = name_badge(row)
    if badge:
        st.markdown(badge, unsafe_allow_html=True)
    st.write(
        f"{domain_text(row, domain_mapping)}  ·  "
        f"{CONFIDENCE_LABEL.get(row.get('confidence',''), row.get('confidence',''))}  ·  "
        f"{row.get('register_status','')}"
    )
    flag_note = flagged_domain_note(domain_entry(row, domain_mapping))
    if flag_note:
        st.warning(flag_note)
    st.write(f"**Total score: {score_text(row)}**")
    for field, label in CRITERIA:
        raw = (row.get(field) or "").strip()
        if raw:
            try:
                val = int(float(raw))
            except ValueError:
                val = None
        else:
            val = None
        if val is None:
            st.write(f"{label}: — (Not scored yet)")
        else:
            st.write(f"{label}: {'█' * val}{'░' * (5 - val)} {val}/5")
    dataset = (row.get("dataset") or "").strip()
    st.write(f"Dataset: {dataset if dataset else 'Not yet checked (Unverified).'}")
    sources = [s.strip() for s in (row.get("evidence_sources") or "").split(";") if s.strip()]
    st.write(f"Sources: {len(sources)}" if sources else "Sources: none yet.")
    label = f"#{row.get('original_ids','')} — {row.get('display_name','')}"
    st.button("Open detail", key=f"card_open_{row.get('unique_no','')}",
              on_click=goto, args=("Problem Detail", label))
    st.divider()


CITATION_BADGE = {
    "Verified": "🟢 Citation Verified",
    "Mismatch": "🔴 Citation Mismatch — review needed",
    "Not found": "🔴 Citation Not found",
    "Unverified": "⚪ Citation Unverified",
    "No DOI": "⚪ No DOI to check",
}


def _render_papers(found):
    """Papers from the live finder, with honest source log + citation status."""
    for line in found.get("source_log", []):
        st.caption(line)
    if found.get("from_cache"):
        st.caption(f"Shown from a saved search ({found.get('cache_age_days', '?')} "
                   "day(s) old), so it opened faster.")
    papers = found.get("papers", [])
    if not papers:
        st.warning("No papers were returned. The source log above says "
                   "why (for example a rate limit) — no paper was invented. "
                   "Try again later.")
        return
    st.write(f"**{len(papers)} paper(s) found.** Ranking is a proposal "
             "for review order, not proof of quality. Confidence: Partial "
             "until a human reads them.")
    for i, paper in enumerate(papers, 1):
        st.markdown(f"**{i}. {paper.get('title','')}** "
                    f"({paper.get('year','') or 'year unknown'})")
        authors = paper.get("authors", "")
        if authors:
            st.caption(authors[:220] + ("…" if len(authors) > 220 else ""))
        doi = paper.get("doi", "")
        st.write(
            f"Citations: {paper.get('citations', 0)} · "
            f"Source: {paper.get('source_api','')} · "
            f"DOI: {doi if doi else 'not found'} · "
            f"{CITATION_BADGE.get(paper.get('citation_status',''), paper.get('citation_status',''))}")
        if paper.get("citation_note"):
            st.caption(paper["citation_note"])
        if paper.get("url"):
            st.markdown(f"[Open paper record]({paper['url']})")
    st.caption(found.get("note", ""))


def _find_papers_section(query, key_prefix):
    """Find papers button + results, kept in session state per problem."""
    if paper_finder_live is None:
        st.warning("Paper search is temporarily unavailable. "
                   "No papers were searched; please try again later.")
        return
    state_key = f"papers_{key_prefix}"
    if st.button("🔎 Find papers for this problem", key=f"find_{key_prefix}"):
        with st.spinner("Searching OpenAlex, Semantic Scholar and Europe "
                        "PMC, then checking citations…"):
            try:
                st.session_state[state_key] = paper_finder_live.find_papers(
                    query, limit=10)
            except Exception as exc:  # honest failure, nothing invented
                st.session_state[state_key] = {
                    "papers": [],
                    "source_log": [f"Paper search failed: {exc}"],
                    "note": "No paper was invented. Try again later.",
                }
    found = st.session_state.get(state_key)
    if found:
        _render_papers(found)


def _explanation_section(context, key_prefix):
    """AI-brain explanation, or honest rule-based fallback. Never fake AI."""
    if ai_brain is None:
        st.warning("Explanations are temporarily unavailable. "
                   "The hypothesis and locked criteria above are unchanged.")
        return
    brain_status = ai_brain.status()
    st.caption("AI brain: " + brain_status["mode"] + ". "
               "The brain explains; the platform's locked criteria "
               "decide PASS/FAIL.")
    state_key = f"explain_{key_prefix}"
    if st.button("🧠 Explain this hypothesis", key=f"explain_btn_{key_prefix}"):
        with st.spinner("Preparing explanation…"):
            st.session_state[state_key] = ai_brain.explain(context)
    out = st.session_state.get(state_key)
    if out:
        label = ("AI explanation" if out["source"] == "ai"
                 else "Rule-based explanation (no AI used)")
        st.markdown(f"**{label}** · Confidence: {out['confidence']}")
        st.write(out["text"])
        st.caption(out["note"])


def _render_autonomous_result(result, data):
    """Autonomous workflow for CSV/XLSX: pattern -> locked test -> verdict.

    Runs by itself on dataset upload (owner instruction 28 Dec 2026:
    the platform should do the work, no second person needed). Result
    is saved to the local workspace only; the official test log and
    Failure Memory are read for recall, never written.
    """
    st.markdown("**Autonomous workflow — the platform tests this dataset**")
    if autonomous_workflow is None:
        st.warning("Automatic dataset testing is temporarily unavailable. "
                   "Your file was read, but no test was run and no "
                   "verdict was invented.")
        return
    cache_key = f"autonomous_{result['sha256']}"
    auto = st.session_state.get(cache_key)
    if auto is None:
        try:
            records, _note = load_test_records()
        except Exception:
            records = []
        try:
            auto = autonomous_workflow.run_autonomous(
                result["file_name"], data, result["extension"],
                failure_records=records)
        except Exception as exc:  # honest failure, nothing invented
            st.warning(f"Autonomous workflow could not run on this "
                       f"dataset: {exc}. No verdict was invented.")
            return
        st.session_state[cache_key] = auto
        if workspace_feature is not None:
            try:
                _entry, created = autonomous_workflow.save_to_workspace(auto)
                st.session_state[cache_key + "_saved"] = created
            except OSError as exc:
                st.warning(f"Autonomous result could not be saved to My "
                           f"Workspace: {exc}")
    clean = auto["clean_summary"]
    st.write(f"Cleaning summary: **{clean['rows']} rows**, "
             f"**{clean['columns']} columns**, "
             f"{clean['duplicate_rows']} duplicate row(s). "
             f"Split: {auto['split']['note']} — train "
             f"{auto['split']['train_rows']}, holdout "
             f"{auto['split']['holdout_rows']}.")
    for col in clean["columns_detail"]:
        if col["missing"] or col["constant"]:
            st.caption(f"{col['name']} ({col['type']}): missing "
                       f"{col['missing']} ({col['missing_percent']}%)"
                       + (" · constant column" if col["constant"] else ""))
    if auto.get("patterns"):
        st.markdown("**Patterns found (training part only)**")
        for pattern in auto["patterns"][:3]:
            st.write(f"- {pattern['description']}")
        st.caption("Confidence: Partial — associations in this file, "
                   "not proof of cause.")
    if auto.get("time_patterns"):
        tp = auto["time_patterns"]
        st.write(f"Time pattern ({tp['date_column']}): "
                 f"{tp['first_date']} to {tp['last_date']}, busiest "
                 f"weekday {tp['busiest_weekday']}, monthly trend "
                 f"correlation {tp['trend_correlation']}.")
        st.caption(tp["note"])
    recall = auto.get("recall") or {}
    if recall.get("warning"):
        st.warning("WARNING — Failure Memory recall before this test: "
                   "a similar recorded test already FAILed: "
                   + "; ".join(m.get("title", m.get("id", ""))
                               for m in recall["matched"][:3])
                   + ". The test still ran; check Failure Memory.")
    elif recall.get("total_recorded_fails"):
        st.info(f"Failure Memory recall checked before the test: "
                f"{recall['total_recorded_fails']} recorded FAIL(s), "
                "none closely matches this hypothesis. That is not "
                "proof the hypothesis is new.")
    if auto.get("hypothesis"):
        st.markdown("**Hypothesis (auto-drafted, Hypothesis label)**")
        st.write(auto["hypothesis"])
        st.markdown("**Locked criteria (fixed before holdout evaluation)**")
        st.write(auto["criteria_text"])
        st.caption(f"Criteria fingerprint SHA-256: `{auto['fingerprint']}` "
                   f"· locked at {auto['locked_at_utc']} · dataset "
                   f"SHA-256: `{auto['dataset_sha256']}`")
    verdict = auto["verdict"]
    metrics = auto.get("test_metrics") or {}
    if verdict == "PASS":
        st.success(f"Autonomous test verdict: **PASS** — locked criteria "
                   f"met on the holdout. Metrics: {metrics}")
    elif verdict == "FAIL":
        st.error(f"Autonomous test verdict: **FAIL** — locked criteria "
                 f"not met on the holdout. Metrics: {metrics}")
    else:
        st.warning(f"Autonomous test verdict: **INCONCLUSIVE** — "
                   f"{metrics.get('reason', 'sample too small.')}")
    st.caption("PASS means the locked criteria were met on this holdout; "
               "it does not prove cause or general truth. Result saved "
               "to My Workspace (local only). The official test log and "
               "Failure Memory were not changed.")
    _explanation_section(
        {
            "problem": result["file_name"],
            "pattern": "; ".join(p["description"]
                                 for p in auto.get("patterns", [])[:2]),
            "hypothesis": auto.get("hypothesis", ""),
            "criteria": auto.get("criteria_text", ""),
            "verdict": verdict,
        },
        f"auto_{result['sha256'][:12]}")



def _upload_search_query(result):
    """Search words from an uploaded file: name, evidence, columns.

    File-name words come first and short acronyms are kept, so an
    image-heavy file with little readable text (for example
    "TRD OHE.pptx") still searches for "trd ohe" instead of nothing.
    """
    stop = {"the","and","for","with","from","this","that","file","pdf",
            "pptx","docx","data","unknown","limitation","research",
            "needed","because","every"}
    name_words = []
    stem = re.sub(r"\.[a-z0-9]+$", "", result.get("file_name", "").lower())
    for word in re.findall(r"[a-z][a-z0-9-]{1,}", stem):
        if word not in stop and word not in name_words:
            name_words.append(word)
    parts = [n.get("text", "") for n in result.get("notes", [])[:4]]
    parts += [g.get("text", "") for g in result.get("gap_signals", [])[:2]]
    parts += [c.get("name", "") for c in result.get("column_stats", [])]
    counts = {}
    for word in re.findall(r"[a-z][a-z-]{3,}", " ".join(parts).lower()):
        if word not in stop:
            counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts, key=lambda w: (-counts[w], w))
    words = name_words[:3] + [w for w in ranked if w not in name_words]
    return " ".join(words[:6])


def _render_upload_search(result, rows, domain_mapping=None):
    """After upload: search related problems + papers (Path B search)."""
    st.markdown("#### Step 2 — Search related problems and papers")
    key = result["sha256"][:12]
    default_query = _upload_search_query(result)
    query = st.text_input(
        "Search words from your file (change them if needed)",
        value=default_query, key=f"upload_search_{key}",
        placeholder="Example: climate farmer crop")
    if not query.strip():
        st.warning("No readable words were found in this file, so no "
                   "search could be made. Type search words above, or "
                   "upload a text version. Scanned or image-only files "
                   "need OCR, which this version does not do. "
                   "Nothing was invented.")
        return
    if rows:
        found = search_problems(rows, query, domain_mapping)
        best = (found[0]["row"].get("display_name", "")
                if found else "none")
        st.info(f"**What we found:** {len(found)} related problem(s) "
                f"in the 100-problem register. Best match first: "
                f"**{best}**. Papers: tap Find papers below.")
        for item in found[:5]:
            row = item["row"]
            label = (f"#{row.get('original_ids','')} — "
                     f"{row.get('display_name','')}")
            st.write(f"**{label}** — score {score_text(row)} · "
                     f"{row.get('confidence','')}")
            st.caption("Matched words: " + ", ".join(item["matched_words"]))
            st.button("Open detail", key=f"upload_open_{key}_{row.get('unique_no','')}",
                      on_click=goto, args=("Problem Detail", label))
        if not found:
            st.warning("No related problem matches these words. "
                       "Change the search words above — no result was invented.")
    _find_papers_section(query, f"upload_{key}")


def _render_upload_result(result, data=None, rows=None, domain_mapping=None):
    # Clear summary first, so the user sees what was found without
    # scrolling through every detail (owner feedback 29 Dec 2026).
    auto = st.session_state.get(f"autonomous_{result['sha256']}") or {}
    verdict = auto.get("verdict") or auto.get("result")
    st.success(
        "**What we found**\n\n"
        f"- File: **{result['file_name']}** ({result['size_human']})\n"
        f"- Evidence lines: **{len(result.get('notes') or [])}** · "
        f"Gap signals: **{len(result.get('gap_signals') or [])}** · "
        f"DOIs detected: **{len(result.get('dois') or [])}**\n"
        + (f"- Dataset test verdict: **{verdict}**\n" if verdict else "")
        + "- Related problems and papers: **Step 2 below**\n"
        "- Hypothesis and locked criteria: **Step 3 below**")
    st.markdown("#### Step 1 — What the platform read")
    st.success(f"File read: **{result['file_name']}** "
               f"({result['size_human']}, {result['extension']})")
    st.caption(f"SHA-256: `{result['sha256']}`")
    if result.get("processing_seconds") is not None:
        st.caption(f"Reading time on the server: "
                   f"{result['processing_seconds']} second(s) "
                   "(upload transfer time depends on your internet).")
    st.write(f"Confidence: {CONFIDENCE_LABEL.get(result['confidence'], result['confidence'])}")
    if result["kind"] == "document":
        if result.get("pages") is not None:
            st.write(f"Pages: **{result['pages']}** · Words extracted: "
                     f"**{result['words_extracted']}** · Reading method: "
                     f"{result['method']}")
        elif result.get("slides") is not None:
            st.write(f"Slides: **{result['slides']}** · Words extracted: "
                     f"**{result['words_extracted']}** · Reading method: "
                     f"{result['method']}")
        elif result.get("paragraphs") is not None:
            st.write(f"Paragraphs: **{result['paragraphs']}** · Words "
                     f"extracted: **{result['words_extracted']}** · "
                     f"Reading method: {result['method']}")
        else:
            st.write(f"Words extracted: **{result['words_extracted']}**")
        if not result["notes"]:
            st.warning("No readable text was extracted from this file, so "
                       "no evidence lines were made. Scanned or image files "
                       "need OCR, which this version does not do. "
                       "Nothing was invented.")
        else:
            st.markdown("**Evidence lines (from your document)**")
            for i, note in enumerate(result["notes"][:2], start=1):
                st.write(f"{i}. {note['text']}")
                st.caption(f"Confidence: {note['confidence']} — {note['reason']}")
            if len(result["notes"]) > 2:
                with st.expander(
                        f"Show all {len(result['notes'])} evidence lines"):
                    for i, note in enumerate(result["notes"], start=1):
                        st.write(f"{i}. {note['text']}")
                        st.caption(f"Confidence: {note['confidence']} — "
                                   f"{note['reason']}")
        st.markdown("**What was left out**")
        st.write(result["left_out"])
    elif result["kind"] == "image":
        st.write(f"Format: **{result['image_format']}** · Dimensions: "
                 f"**{result['dimensions']}**")
        if data:
            try:
                st.image(data, caption=result["file_name"])
            except Exception:
                st.warning("This image could not be displayed here, but "
                           "its size, dimensions and hash above are exact.")
        st.warning("Text inside this image was not read. OCR is not "
                   "available yet, so no evidence was made from the image. "
                   "Nothing was invented.")
        st.markdown("**What was left out**")
        st.write(result["left_out"])
    elif result["kind"] == "structure":
        st.markdown("**JSON structure**")
        st.code("\n".join(result["structure_lines"]))
        st.markdown("**What was left out / caution**")
        st.write(result["left_out"])
    else:
        if result.get("sheets"):
            st.write(f"Sheets in file: **{result['sheets']}** (first sheet read)")
        st.write(f"Rows: **{result['rows']}** · Columns: **{result['columns']}**")
        st.markdown("**First rows**")
        st.table([dict(zip(result["preview_header"], row))
                  for row in result["preview_rows"]])
        st.markdown("**Column check**")
        for col in result["column_stats"]:
            line = (f"**{col['name']}** — missing {col['missing']} "
                    f"({col['missing_percent']}%)")
            if "numeric" in col:
                n = col["numeric"]
                line += (f" · numeric: min {n['min']}, max {n['max']}, "
                         f"mean {n['mean']}, median {n['median']}")
            elif col.get("top_values"):
                line += " · most common: " + ", ".join(
                    f"{v} ({c})" for v, c in col["top_values"])
            st.write(line)
        st.markdown("**What was left out / caution**")
        st.write(result["left_out"])
        if data:
            _render_autonomous_result(result, data)
    st.caption("This upload was recorded in the local uploads log with its "
               "hash, date and size. The test log and Failure Memory were "
               "not changed. On Streamlit Cloud local storage is temporary.")
    # Evidence workflow: DOI, gap, hypothesis, locked criteria, verdict.
    st.markdown("**Citations / DOIs detected**")
    if result.get("dois"):
        for doi in result["dois"]:
            st.write(f"- DOI: `{doi}` — detected in your file only; "
                     "not yet verified against Crossref.")
    else:
        st.write("No DOI found in this file. Citation status: Unverified.")
    st.markdown("**Research gap signals**")
    if result.get("gap_signals"):
        for g in result["gap_signals"]:
            st.write(f"- {g['text']}")
            st.caption(f"Confidence: {g.get('confidence','Partial')} — "
                       f"{g.get('reason','Signal only; human review needed.')}")
    else:
        st.write("No gap signal found by simple keyword check. "
                 "That does not prove there is no gap (Unverified).")
    _render_upload_search(result, rows, domain_mapping)
    if workspace_feature is None:
        st.warning("Saving to My Workspace is temporarily unavailable. "
                   "The upload result above is still shown.")
        return
    key = result["sha256"][:12]
    st.markdown("#### Step 3 — Hypothesis and locked test criteria")
    st.caption("Write the hypothesis and lock the criteria BEFORE running "
               "a test. PASS means locked criteria were met; it does not "
               "prove the hypothesis is true.")
    problem = st.text_input("Problem", key=f"wf_problem_{key}",
                            placeholder="Example: Semiconductor defects")
    hypothesis = st.text_area("Hypothesis draft", key=f"wf_hyp_{key}",
        placeholder="Example: A model retrained on recent data beats the static model.")
    criteria = st.text_area("Locked criteria (write before the test)",
        key=f"wf_crit_{key}",
        placeholder="Example: margin >= +0.05 AUC and AUC >= 0.60")
    # Failure Memory recall warning (read-only).
    try:
        records, _note = load_test_records()
    except Exception:
        records = []
    fails = [r for r in records
             if str(r.get("verdict", r.get("result", ""))).upper() == "FAIL"]
    words = {w for w in re.findall(r"[a-z]{4,}",
             (problem + " " + hypothesis + " " + result["file_name"]).lower())}
    matched = []
    for r in fails:
        title = str(r.get("title", r.get("hypothesis", r.get("id", ""))))
        if words & set(re.findall(r"[a-z]{4,}", title.lower())):
            matched.append(title)
    if matched:
        st.warning("WARNING — Failure Memory recall: a similar test "
                   "already FAILed: " + "; ".join(matched[:3]) +
                   ". Check Failure Memory before repeating it.")
    elif fails:
        st.info(f"Failure Memory holds {len(fails)} recorded FAIL(s); "
                "none matches the words above. That is not proof this "
                "hypothesis is new.")
    verdict = st.selectbox("Test verdict (after running the test)",
                           ["INCONCLUSIVE", "PASS", "FAIL"],
                           key=f"wf_verdict_{key}")
    result_summary = st.text_input("Result summary (numbers, honestly)",
                                   key=f"wf_result_{key}")
    col1, col2 = st.columns(2)
    with col1:
        if st.button("Save evidence to My Workspace", key=f"save_ev_{key}"):
            data_ws = workspace_feature.load_workspace()
            workspace_feature.save_upload_evidence(data_ws, result)
            workspace_feature.save_workspace(data_ws)
            st.success("Evidence saved in My Workspace. Confidence stays "
                       "Partial — saving does not verify it.")
    with col2:
        if st.button("Save test record (local workspace)",
                     key=f"save_test_{key}"):
            data_ws = workspace_feature.load_workspace()
            entry = workspace_feature.add_test_record(
                data_ws, problem, hypothesis, criteria, verdict,
                dataset_name=result["file_name"],
                dataset_sha256=result["sha256"],
                result_summary=result_summary)
            if entry:
                workspace_feature.save_workspace(data_ws)
                st.success(f"Test record saved locally: {verdict}. "
                           "The official test log and Failure Memory "
                           "were not changed.")
            else:
                st.warning("Write problem, hypothesis and locked "
                           "criteria first. No verdict without criteria.")


def _render_feedback_box():
    """Feedback box (owner request 29 Dec 2026).

    Saved to workspace_data/feedback.jsonl beside the app. Honest storage
    note: on Streamlit Cloud local storage is temporary and can be lost
    on restart, so this is not yet a permanent feedback inbox.
    """
    st.markdown("#### 💬 Feedback — tell us what did not work")
    st.caption("Found a problem, or have an idea? Write it here. "
               "Feedback is saved on this server; on Streamlit Cloud "
               "local storage is temporary and may be lost when the "
               "app restarts, so please also keep your own copy of "
               "anything important.")
    rating = st.selectbox(
        "How was your experience?",
        ["Not rated", "Good", "Okay", "Bad — something did not work"],
        key="feedback_rating")
    text = st.text_area(
        "Your feedback",
        key="feedback_text",
        placeholder="Example: I uploaded a 73 MB PPTX and no result appeared.")
    name = st.text_input("Your name (optional)", key="feedback_name")
    if st.button("Send feedback", key="feedback_send"):
        if not text.strip():
            st.warning("Please write your feedback first — nothing was sent.")
            return
        entry = {
            "time_utc": datetime.datetime.now(
                datetime.timezone.utc).isoformat(),
            "rating": rating,
            "feedback": text.strip(),
            "name": name.strip(),
        }
        try:
            folder = os.path.join(BASE, "workspace_data")
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "feedback.jsonl"),
                      "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            st.success("Thank you — your feedback was saved. "
                       "Reminder: on Streamlit Cloud this storage is "
                       "temporary and may be lost on app restart.")
        except OSError as exc:
            st.error(f"Feedback could not be saved on this server: {exc}. "
                     "Please copy your text and share it another way.")



def _upload_waiting_indicator():
    """Animated waiting guidance for Path B (owner request, 29 Dec 2026).

    Honest limit: Streamlit's file_uploader transfer happens in the
    browser and the server code only runs again after the whole file
    arrives. The server is not told when the user picks a file and is
    given no percentage, so a real progress bar cannot be shown and no
    percentage is invented. This panel is therefore always visible in
    Path B with a moving (indeterminate) spinner: after choosing a
    file, if the green "File received" message and the Search button
    have not appeared yet, the upload is still not finished.
    """
    st.markdown(
        """
        <style>
        .pv-upload-wait {
            border: 1px solid rgba(128,128,128,0.45);
            border-radius: 0.6rem;
            padding: 0.7rem 0.9rem;
            margin: 0.4rem 0 0.6rem 0;
        }
        .pv-spinner {
            display: inline-block;
            width: 18px; height: 18px;
            border: 3px solid rgba(128,128,128,0.35);
            border-top-color: #2e9e5b;
            border-radius: 50%;
            vertical-align: -4px;
            margin-right: 0.5rem;
            animation: pv-spin 0.9s linear infinite;
        }
        @keyframes pv-spin { to { transform: rotate(360deg); } }
        .pv-dots::after {
            content: "";
            animation: pv-dots 1.6s steps(4, end) infinite;
        }
        @keyframes pv-dots {
            0% { content: ""; }
            25% { content: "."; }
            50% { content: ".."; }
            75% { content: "..."; }
        }
        .pv-bar {
            height: 8px;
            border-radius: 4px;
            margin-top: 0.55rem;
            background: linear-gradient(90deg,
                rgba(128,128,128,0.25) 25%,
                #2e9e5b 50%,
                rgba(128,128,128,0.25) 75%);
            background-size: 200% 100%;
            animation: pv-slide 1.4s linear infinite;
        }
        @keyframes pv-slide {
            from { background-position: 200% 0; }
            to { background-position: -200% 0; }
        }
        </style>
        <div class="pv-upload-wait">
          <span class="pv-spinner"></span>
          <strong>After you choose a file: Uploading<span
          class="pv-dots"></span></strong><br>
          Keep this page open and wait. The upload is <strong>not
          finished</strong> until the green
          <strong>✅ File received</strong> message and the
          <strong>🔎 Search</strong> button appear
          below. The moving bar is only a waiting sign — this site
          cannot measure the exact percentage, so no percentage is
          shown.<br>
          Expected waiting time: under 20 MB usually seconds to about
          a minute; 20–50 MB can take a few minutes; 50–200 MB can
          take many minutes and may get stuck (our own 73.1 MB file
          did not finish in 14 minutes on Wi-Fi). If no green message
          appears after about 5 minutes for a small file, or about
          10 minutes for a large file, treat the upload as stuck:
          use the text search below, a smaller file, or a PDF export.
          <div class="pv-bar"></div>
        </div>
        """,
        unsafe_allow_html=True)


def home_start_panels(rows, domain_mapping=None):
    """Path A and Path B together at the top of Home (owner decision)."""
    st.markdown("## Start here — search a problem, or upload your file")
    pending_upload = None  # (result, data) rendered full width below
    col_a, col_b = st.columns(2)
    with col_a:
        st.subheader("Path A — Problem Search")
        st.caption("Search the 100 problems. No file needed. "
                   "Words are matched one by one and spelling need not "
                   "be exact. Tap a result to open its full detail.")
        query = st.text_input(
            "🔎 Search a problem", "", key="home_problem_search",
            placeholder="Example: railway, climate farmer, water, 99")
        if query:
            found = search_problems(rows, query, domain_mapping)
            matches = [item["row"] for item in found]
            best = (matches[0].get("display_name", "")
                    if matches else "none")
            st.info(f"**What we found:** {len(matches)} matching "
                    f"problem(s). Best match first: **{best}**. "
                    "Tap Open detail for full evidence.")
            for item in found[:5]:
                row = item["row"]
                label = (f"#{row.get('original_ids','')} — "
                         f"{row.get('display_name','')}")
                st.write(f"**{label}** — "
                         f"score {score_text(row)} · "
                         f"{row.get('confidence','')} · "
                         f"{domain_text(row, domain_mapping)}")
                st.caption("Matched words: "
                           + ", ".join(item["matched_words"]))
                st.button("Open detail",
                          key=f"open_{row.get('unique_no','')}",
                          on_click=goto,
                          args=("Problem Detail", label))
                _find_papers_section(row.get("display_name", ""),
                                     f"home_{row.get('unique_no','')}")
            if len(matches) > 5:
                st.caption(f"Showing first 5 of {len(matches)}. "
                           "Open Problems List to see all matches.")
                st.button("Open Problems List", key="home_open_list",
                          on_click=goto, args=("Problems List",))
            if not matches:
                st.warning("No problem matches this search. Try another "
                           "word — no result was invented.")
    with col_b:
        st.subheader("Path B — Upload Your File")
        st.caption("Upload your own file. Maximum size: 200 MB. "
                   "PDF, DOCX, PPTX, TXT, MD, CSV, XLSX, JSON, JPG or PNG. "
                   "After upload, related problems are searched and "
                   "papers can be found. A CSV/XLSX dataset is tested "
                   "automatically: pattern, "
                   "hypothesis, locked criteria, PASS/FAIL/INCONCLUSIVE. "
                   "Size guidance from our own live test: under 20 MB "
                   "usually works well; 20-50 MB can be slow; over "
                   "50 MB may get stuck on Streamlit Cloud even on "
                   "Wi-Fi (our 73.1 MB PPTX did not finish in 14 "
                   "minutes). For a large file, compress pictures, "
                   "export as PDF, split it, or use the text-only "
                   "search below the upload box — it is always "
                   "visible, so you can search without waiting "
                   "for a large upload. The 200 MB limit applies, but large files may still stall on Streamlit Cloud; 200 MB is not a reliability promise. "
                   "Once the file "
                   "arrives, reading it usually takes a few seconds. "
                   "Important: the file name chip appears immediately, "
                   "but the file is still uploading then. When the "
                   "upload finishes, a green \"File received\" message "
                   "and a 🔎 Search button appear below — "
                   "tap that button and the result shows directly "
                   "underneath. If no button appears after a few "
                   "minutes, the upload is stuck: try Wi-Fi, a smaller "
                   "file, or exporting the file as PDF.")
        if upload_feature is None:
            st.warning("Uploads are temporarily unavailable. "
                       "Problem Search (Path A) still works.")
            return
        _upload_waiting_indicator()
        uploaded = st.file_uploader(
            "Choose a file (maximum 200 MB)",
            type=["pdf", "docx", "pptx", "txt", "md", "csv", "xlsx",
                  "json", "jpg", "jpeg", "png"],
            key="home_upload")
        if uploaded is not None:
            # The uploaded object only exists after the transfer to the
            # server has finished. The file chip in the browser appears
            # immediately, long before that, which made a large mobile
            # upload look finished when nothing had arrived yet (owner
            # test, 29 Dec 2026: 73.1 MB PPTX, no result). So: show a
            # clear "File received" state plus an explicit search-like
            # button, and render the result full width directly below
            # the panels, not squeezed inside this column.
            cache_key = (getattr(uploaded, "file_id", None)
                         or f"{uploaded.name}:{getattr(uploaded, 'size', '')}")
            cached = st.session_state.get("upload_result_cache")
            already = bool(cached and cached.get("key") == cache_key)
            size_mb = (getattr(uploaded, "size", 0) or 0) / (1024 * 1024)
            st.success(
                f"✅ File received by the server: **{uploaded.name}** "
                f"({size_mb:.1f} MB). Upload finished — now tap the "
                "search button below.")
            clicked = st.button(
                "🔎 Search",
                key="home_upload_search_btn")
            result = None
            data = None
            if already and not clicked:
                result = cached["result"]
                if result.get("kind") in ("dataset", "image"):
                    data = uploaded.getvalue()
            elif clicked:
                data = uploaded.getvalue()
                status = st.empty()
                status.info(
                    f"Reading **{uploaded.name}** on the server — "
                    "this part usually takes a few seconds. Please "
                    "wait, do not close this page.")
                try:
                    started = time.perf_counter()
                    with st.spinner("Reading your file and searching…"):
                        result = upload_feature.analyse_upload(
                            uploaded.name, data)
                    result["processing_seconds"] = round(
                        time.perf_counter() - started, 2)
                    st.session_state["upload_result_cache"] = {
                        "key": cache_key, "result": result}
                except upload_feature.UploadRefused as exc:
                    result = None
                    st.error(str(exc))
                except Exception:
                    result = None
                    st.error(
                        "This file could not be read. It may be damaged, "
                        "password-protected, or in an unusual format. "
                        "Nothing was invented. Please try saving it "
                        "again, exporting it as PDF, or uploading a "
                        "smaller copy.")
                status.empty()
            else:
                st.info("Tap **🔎 Search** above. "
                        "The result — What we found, Step 1 and the "
                        "Step 2 search — will appear directly below.")
            if result is not None:
                seen_key = f"logged_{result['sha256']}"
                if not st.session_state.get(seen_key):
                    try:
                        if data is None:
                            data = uploaded.getvalue()
                        upload_feature.record_upload(
                            uploaded.name, data, result["extension"],
                            result["summary"], digest=result["sha256"])
                        st.session_state[seen_key] = True
                    except OSError as exc:
                        st.warning(
                            "File was read, but the local uploads log "
                            f"could not be written: {exc}")
                pending_upload = (result, data)
        st.markdown("#### 🔎 Search without uploading "
                    "(text only — always available)")
        st.caption("No need to wait for a large upload. If a file "
                   "over about 50 MB does not finish, "
                   "do not keep waiting. Type or paste the file "
                   "title and a few important lines here. Only "
                   "this small text is sent, so it works even "
                   "when the large file cannot upload. This "
                   "searches related problems and papers; it "
                   "does not read the whole file.")
        text_query = st.text_area(
            "File title and important lines",
            key="large_file_text_query",
            placeholder="Example: TRD OHE insulator flashover")
        if st.button("🔎 Search with this text",
                     key="large_file_text_search_btn"):
            words = " ".join(text_query.split()[:30])
            if not words:
                st.warning("Type the file title or a few "
                           "important lines first.")
            elif rows:
                found = search_problems(rows, words, domain_mapping)
                best = (found[0]["row"].get("display_name", "")
                        if found else "none")
                st.info(f"**What we found:** {len(found)} related "
                        f"problem(s). Best match first: **{best}**.")
                for item in found[:5]:
                    row = item["row"]
                    label = (f"#{row.get('original_ids','')} — "
                             f"{row.get('display_name','')}")
                    st.write(f"**{label}** — score "
                             f"{score_text(row)} · "
                             f"{row.get('confidence','')}")
                    st.caption("Matched words: " + ", ".join(
                        item["matched_words"]))
                _find_papers_section(words, "large_file_text")
    if pending_upload is not None:
        # Full width, directly under the panels: no hunting, no squeeze.
        st.markdown("### 📄 Your upload result")
        _render_upload_result(pending_upload[0], pending_upload[1],
                              rows, domain_mapping)
    st.divider()


def screen_home(rows, domain_mapping=None, domain_mapping_note=""):
    st.title("ProblemVerdict")
    st.caption("Problem → Evidence → Hypothesis → Test")
    st.write("**One line:** find a scientific problem, see its evidence and "
             "confidence label, and check the cheapest (₹0) test — with every "
             "PASS and FAIL recorded.")
    home_start_panels(rows, domain_mapping)
    st.write("Problem → Evidence → Existing Technology → Research Gap → "
             "Hypothesis → ₹0 Test → Result recorded.")
    st.write("**Who it is for:** researchers, engineers and "
             "organisations who want research claims with sources and honest "
             "confidence labels, not unsupported promises.")
    st.info("How to use: search above (Path A) or upload your file (Path B). "
            "Save evidence and test records in My Workspace. Failure Memory "
            "shows recorded PASS and FAIL tests, Confidence Claims shows "
            "how strong each claim is, and Help explains everything in "
            "simple steps.")
    nav1, nav2, nav3 = st.columns(3)
    with nav1:
        st.button("My Workspace / Sign in", key="home_go_workspace",
                  on_click=goto, args=("My Workspace",))
    with nav2:
        st.button("Failure Memory", key="home_go_failure",
                  on_click=goto, args=("Failure Memory",))
    with nav3:
        st.button("Help", key="home_go_help",
                  on_click=goto, args=("Help",))
    _render_feedback_box()
    st.caption("Honest status: 100 problems screened (confidence Partial), "
               "real-data pilot results recorded, and cloud workspace "
               "available. Wider user proof is still pending and business "
               "demand is Unverified. A score is a signal, not proof of "
               "demand or a working solution.")
    scored = [r for r in rows if total_score(r) is not None]
    ready = [r for r in rows if r.get("register_status") == "Ready for review"]
    recon = [r for r in rows if is_reconstructed(r)]
    cols = st.columns(4)
    cols[0].metric("Total problems", len(rows))
    cols[1].metric("Ready for review", len(ready))
    cols[2].metric("Scored", len(scored))
    cols[3].metric("Adopted final names", len(recon))
    st.subheader("Confidence")
    for conf, count in sorted(Counter(r.get("confidence", "") for r in rows).items()):
        st.write(f"{CONFIDENCE_LABEL.get(conf, conf)}: **{count}**")
    st.subheader("Original 25 domains (primary mapping)")
    if domain_mapping_note:
        st.caption(domain_mapping_note)
    if domain_mapping is None:
        st.warning("Domain mapping did not load — no original domain "
                   "was shown, and none was invented either. "
                   "The proposed domain will appear in Problems List / Problem Detail "
                   "screen.")
    else:
        st.caption("This is the primary mapping; "
                   "the decision on the flagged 5 was made on 24 Dec 2026. "
                   "The register was not "
                   "changed. The laptop database check on 27 Dec 2026 confirmed "
                   "25 domain rows; mapping into the problems table is still "
                   "pending (Partial) — a note appears for flagged problems "
                   "in List / Detail.")
        domain_counts = Counter(
            original_domain_name(r, domain_mapping) for r in rows)
        for domain, count in sorted(domain_counts.items(),
                                    key=lambda kv: (-kv[1], kv[0])):
            st.write(f"{domain}: **{count}**")
    st.subheader("Top 5 problems (by score)")
    st.caption("This dashboard will never say the highest score = the best problem. "
               "A score is a signal; the decision is yours.")
    for row in sorted(scored, key=lambda r: -total_score(r))[:5]:
        st.write(f"**#{row.get('original_ids','')} {row.get('display_name','')}** — "
                 f"{score_text(row)} · {row.get('confidence','')} · "
                 f"{domain_text(row, domain_mapping)}")
        flag_note = flagged_domain_note(domain_entry(row, domain_mapping))
        if flag_note:
            st.warning(flag_note)
        label = f"#{row.get('original_ids','')} — {row.get('display_name','')}"
        st.button("Open detail", key=f"top_open_{row.get('unique_no','')}",
                  on_click=goto, args=("Problem Detail", label))
    st.info("Scores are based on evidence; check the confidence label. "
            "There is no guarantee of any discovery or business success.")


def screen_list(rows, domain_mapping=None, domain_mapping_note=""):
    st.title("Problems List")
    if domain_mapping_note:
        st.caption(domain_mapping_note)
    if domain_mapping is None:
        st.warning("Domain mapping did not load — each card will show only the "
                   "proposed domain; no original domain was "
                   "invented.")
    st.caption("Search by problem name, keyword, domain or original ID. "
               "Filters are optional — leave them empty to see everything.")
    query = st.text_input("Search (name, keyword, domain or ID)", "",
                          placeholder="Example: sepsis, water, 99, TRD")
    original_domains = sorted(
        {original_domain_name(r, domain_mapping) for r in rows})
    domains = sorted({r.get("proposed_domain", "") for r in rows if r.get("proposed_domain")})
    confidences = sorted({r.get("confidence", "") for r in rows if r.get("confidence")})
    statuses = sorted({r.get("register_status", "") for r in rows if r.get("register_status")})
    name_statuses = sorted({r.get("name_status", "") for r in rows if r.get("name_status")})
    with st.expander("Filters and sorting (optional)"):
        sel_original = st.multiselect(
            "Original domain (of the 25, primary mapping)", original_domains)
        sel_domains = st.multiselect("Domain (proposed)", domains)
        sel_conf = st.multiselect("Confidence", confidences)
        sel_status = st.multiselect("Register status", statuses)
        sel_name = st.multiselect("Name status", name_statuses)
        sort_by = st.selectbox("Sort", ["Total score (high to low)", "Original ID", "Name (A–Z)"])

    out = rows
    matched_by_id = {}
    if query:
        found = search_problems(rows, query, domain_mapping)
        out = [item["row"] for item in found]
        matched_by_id = {item["row"].get("unique_no"): item["matched_words"]
                         for item in found}
    if sel_original:
        out = [r for r in out
               if original_domain_name(r, domain_mapping) in sel_original]
    if sel_domains:
        out = [r for r in out if r.get("proposed_domain") in sel_domains]
    if sel_conf:
        out = [r for r in out if r.get("confidence") in sel_conf]
    if sel_status:
        out = [r for r in out if r.get("register_status") in sel_status]
    if sel_name:
        out = [r for r in out if r.get("name_status") in sel_name]
    if query:
        # Search results stay ranked by matched words (best first);
        # the Sort choice applies when there is no search text.
        pass
    elif sort_by.startswith("Total score"):
        # Unscored always last — "Not scored yet", never 0.
        out = sorted(out, key=lambda r: (total_score(r) is None, -(total_score(r) or 0)))
    elif sort_by == "Name (A–Z)":
        out = sorted(out, key=lambda r: r.get("display_name", ""))
    else:
        out = sorted(out, key=lambda r: int(r["unique_no"]) if r.get("unique_no", "").isdigit() else 9999)
    st.write(f"Showing {len(out)} of {len(rows)} problems.")
    if query and out:
        st.caption("Ranked by matched words, best match first. "
                   "Spelling need not be exact.")
    if not out:
        st.warning("No problem matches this search and filter combination. "
                   "Clear the search text or remove a filter and try again — "
                   "no result was invented.")
        return
    show_limit = st.selectbox(
        "Cards to show (smaller is faster on mobile)", [10, 25, 50, 100],
        index=1)
    if len(out) > show_limit:
        st.caption(f"Showing the first {show_limit} cards. Use search or "
                   "filters, or increase the card limit, to see more.")
    for row in out[:show_limit]:
        if row.get("unique_no") in matched_by_id:
            st.caption("Matched words: " + ", ".join(
                matched_by_id[row.get("unique_no")]))
        problem_card(row, domain_mapping)


def field_or_unverified(row, field):
    val = (row.get(field) or "").strip()
    return val if val else "Not yet checked (Unverified)."


def screen_detail(rows, domain_mapping=None, domain_mapping_note=""):
    st.title("Problem Detail")
    nav1, nav2 = st.columns(2)
    with nav1:
        st.button("← Back to Home search", key="detail_back_home",
                  on_click=goto, args=("Home",))
    with nav2:
        st.button("← Back to Problems List", key="detail_back_list",
                  on_click=goto, args=("Problems List",))
    if domain_mapping_note:
        st.caption(domain_mapping_note)
    labels = [f"#{r.get('original_ids','')} — {r.get('display_name','')}" for r in rows]
    if st.session_state.get("detail_choice") not in labels:
        st.session_state["detail_choice"] = labels[0] if labels else None
    choice = st.selectbox("Choose a problem", labels,
                          key="detail_choice")
    row = rows[labels.index(choice)]
    st.info(
        f"**In short:** score {score_text(row)} · confidence "
        f"{row.get('confidence','')} (Partial means some evidence, gaps "
        f"remain). Research gap: "
        f"{(row.get('research_gap') or 'Not yet checked (Unverified).')[:300]} "
        f"Hypothesis (not proof): "
        f"{(row.get('new_hypothesis') or 'Not yet checked (Unverified).')[:300]}")
    st.caption("Read in order: what the problem is, what the evidence says, "
               "what exists today, the research gap, the hypothesis, and the "
               "₹0 test. The hypothesis is not proof.")
    st.header(row.get("display_name", ""))
    badge = name_badge(row)
    if badge:
        st.markdown(badge, unsafe_allow_html=True)
    st.write(f"Original ID: #{row.get('original_ids','')}  ·  "
             f"{domain_text(row, domain_mapping)}  ·  "
             f"{CONFIDENCE_LABEL.get(row.get('confidence',''), row.get('confidence',''))}  ·  "
             f"Total score: **{score_text(row)}**  ·  {row.get('register_status','')}")
    entry = domain_entry(row, domain_mapping)
    flag_note = flagged_domain_note(entry)
    if flag_note:
        st.warning(flag_note)
    st.subheader("Domain mapping")
    if entry is None:
        st.write("No mapping record was found for this problem's proposed domain "
                 "— no original domain was invented. "
                 "The reason is in the domain mapping note above.")
    else:
        st.write(f"Proposed domain: {row.get('proposed_domain','')}")
        st.write("Original domain (of the 25, primary mapping): "
                 f"{entry.get('original_domain') or 'not in the mapping record'}")
        st.write(f"Mapping type: {friendly_value(entry.get('mapping_type'))}"
                 + (" (flagged — decision made on 24 Dec 2026; "
                      "25 domain rows confirmed on laptop 27 Dec 2026, problems-table mapping pending, Partial)"
                    if entry.get("flagged") else ""))
        if entry.get("reason"):
            st.write(f"Mapping reason: {entry['reason']}")
        st.caption("Source: recorded domain mapping and the 24 December "
                   "domain decision. The register was not changed by this. "
                   "The laptop database check on 27 December 2026 confirmed "
                   "25 domain rows; mapping into the problems table is still "
                   "pending (Partial).")
    sections = [
        ("What the problem is", "problem_description"),
        ("Scope note", "scope_note"),
        ("What the science says (evidence)", "scientific_evidence"),
        ("What exists today", "existing_technology"),
        ("Its limitations", "limitations"),
        ("Research gap", "research_gap"),
        ("New hypothesis (this is still a hypothesis, not proof)", "new_hypothesis"),
        ("Dataset (with licence)", "dataset"),
        ("Technical feasibility", "technical_feasibility"),
        ("₹0 test", "zero_rupee_mvp_test"),
        ("Notes / risk", "notes"),
    ]
    for title, field in sections:
        st.subheader(title)
        st.write(field_or_unverified(row, field))
    st.subheader("Evidence sources")
    sources = [s.strip() for s in (row.get("evidence_sources") or "").split(";") if s.strip()]
    if sources:
        for src in sources:
            st.markdown(f"- {src}")
    else:
        st.write("Not yet checked (Unverified).")
    st.subheader("Find papers (live)")
    st.caption("Searches OpenAlex, Semantic Scholar and Europe PMC now, "
               "and checks each DOI against Crossref/DataCite. If a "
               "source is rate-limited, it says so honestly and the "
               "next source is tried.")
    _find_papers_section(row.get("display_name", ""),
                         f"detail_{row.get('unique_no','')}")
    st.subheader("Explain the hypothesis")
    _explanation_section(
        {
            "problem": row.get("display_name", ""),
            "pattern": (row.get("scientific_evidence") or "")[:400],
            "hypothesis": row.get("new_hypothesis", ""),
            "criteria": (row.get("zero_rupee_mvp_test") or "")[:300],
            "verdict": "",
        },
        f"detail_{row.get('unique_no','')}")
    st.subheader("Seven criteria")
    for field, label in CRITERIA:
        raw = (row.get(field) or "").strip()
        st.write(f"{label}: {raw + '/5' if raw else '— (Not scored yet)'}")


def _criteria_lines(record):
    lines = []
    for c in record.get("locked_criteria") or []:
        mark = "PASS" if c.get("passed") else "FAIL"
        lines.append(f"- {c.get('metric', '?')}: result {c.get('result_value')} "
                     f"{c.get('operator', '')} {c.get('threshold')} — **{mark}**")
    return lines


def screen_failure_memory(rows, failure_path=DEFAULT_FAILURE_MEMORY,
                          test_log_path=DEFAULT_TEST_LOG):
    st.title("Failure Memory")
    st.write("A memory of failed tests — so the same mistake is not repeated. "
             "A failed entry cannot be deleted or hidden. This screen "
             "only **reads** the Reproducibility engine records.")
    failures, note = load_failure_memory(failure_path)
    tests_preview, _tests_note = load_test_records(test_log_path)
    pass_count = sum(1 for e in tests_preview if e.get("verdict") == "PASS")
    fail_count = sum(1 for e in tests_preview if e.get("verdict") == "FAIL")
    cols = st.columns(3)
    cols[0].metric("Recorded FAILs", len(failures))
    cols[1].metric("Recorded PASS tests", pass_count)
    cols[2].metric("Recorded FAIL tests", fail_count)
    st.caption("Newest recorded tests are further down this page. "
               "Pipeline run records are at the end.")
    st.caption(note)
    st.caption("Historical records are shown with an English display "
               "translation where an early record was written in Hinglish. "
               "The original append-only test log itself is never rewritten.")
    if failures:
        for entry in failures:
            st.subheader(f"{entry.get('problem', '?')} — {entry.get('verdict', '?')}")
            st.write(f"**Record id:** `{entry.get('id', '?')}` · "
                     f"**Test date:** {entry.get('test_date', '?')}")
            st.write(f"**Hypothesis:** {entry.get('hypothesis', '')}")
            st.write("**Pass criteria (fixed in advance, locked):**")
            for line in _criteria_lines(entry):
                st.markdown(line)
            st.write(f"**Actual result:** {entry.get('result_summary', '')}")
            data_source = entry.get("data_source") or {}
            if data_source.get("name"):
                st.write(f"**Data source:** {data_source['name']} "
                         f"({data_source.get('licence', 'no licence record')})")
            for claim in entry.get("claims_not_made") or []:
                st.write(f"**Claim not made:** {claim}")
            if entry.get("notes"):
                st.write(f"**Lesson / note:** {entry['notes']}")
            st.divider()
    else:
        st.warning("Real failure_memory data was not found — below is only a "
                   "fallback entry; do not treat it as a real record.")
        for entry in FAILURE_ENTRIES:
            st.subheader(entry["problem"] + " (fallback, file not found)")
            st.write(f"**Hypothesis:** {entry['hypothesis']}")
            st.write(f"**Pass criteria (fixed in advance):** {entry['criteria']}")
            st.write(f"**Actual result:** {entry['result']}")
            st.write(f"**Lesson:** {entry['lesson']}")
            st.divider()

    st.header("Recorded Test Results")
    st.write("Every recorded pilot test — PASS and FAIL together, with the "
             "criteria that were locked before the run. A PASS on one dataset "
             "is a first proof step, not proof of demand or business success.")
    tests, test_note = load_test_records(test_log_path)
    st.caption(test_note)
    if not tests:
        st.write("There is no recorded test result yet.")
    for entry in reversed(tests):  # newest first
        verdict = entry.get("verdict", "?")
        icon = "✅" if verdict == "PASS" else "❌" if verdict == "FAIL" else "•"
        st.subheader(f"{icon} {entry.get('problem', '?')} — {verdict}")
        st.write(f"**Record id:** `{entry.get('id', '?')}` · "
                 f"**Test date:** {entry.get('test_date', '?')}")
        if entry.get("hypothesis"):
            st.write(f"**Hypothesis:** {entry['hypothesis']}")
        criteria = _criteria_lines(entry)
        if criteria:
            st.write("**Pass criteria (fixed in advance, locked):**")
            for line in criteria:
                st.markdown(line)
        if entry.get("result_summary"):
            st.write(f"**Actual result:** {entry['result_summary']}")
        data_source = entry.get("data_source") or {}
        if data_source.get("name"):
            st.write(f"**Data source:** {data_source['name']} "
                     f"({data_source.get('licence', 'no licence record')})")
        for claim in entry.get("claims_not_made") or []:
            st.write(f"**Claim not made:** {claim}")
        if entry.get("notes"):
            st.write(f"**Lesson / note:** {entry['notes']}")
        st.divider()

    st.header("Pipeline Run Records")
    st.write("A record of every pipeline run — completed or stopped early. "
             "A pipeline stopping is not a scientific failure, so these "
             "are separate from Failure Memory.")
    runs, run_note = load_pipeline_runs(test_log_path)
    st.caption(run_note)
    if not runs:
        st.write("There is no pipeline run record yet.")
    for run in reversed(runs):  # newest first
        st.subheader(f"{run.get('id', '?')} — {friendly_value(run.get('verdict'))}")
        st.write(f"**Test date:** {run.get('test_date', '?')} · "
                 f"**Recorded:** {run.get('recorded_utc', '?')}")
        st.write(f"**Problem/query:** {run.get('problem', '')}")
        st.write(f"**Outcome:** {run.get('result_summary', '')}")
        for line in _criteria_lines(run):
            st.markdown(line)
        if run.get("notes"):
            st.write(f"**Note:** {run['notes']}")
        st.divider()


def screen_opportunities(path=DEFAULT_OPPORTUNITIES, domain_mapping=None,
                         domain_mapping_note="", rows=None):
    st.title("Opportunity Ranking")
    st.write("The Opportunity Miner's proposal — which problem to focus on first. "
             "With each ranking, its **Hypothesis claim** "
             "and **sources** are in one place, so no claim appears without evidence. "
             "This screen only **reads**.")
    payload, note = load_opportunities(path)
    st.caption(note)
    if domain_mapping_note:
        st.caption(domain_mapping_note)
    if payload is None:
        st.warning("Ranking data was not found — the reason is written above. "
                   "The dashboard does not invent a ranking itself.")
        return
    st.warning(payload.get("confidence_label",
                           "Hypothesis — a proposal, not proof"))
    if payload.get("business_warning"):
        st.write(f"**Business truth:** {payload['business_warning']}")
    if payload.get("gap_note"):
        st.caption(payload["gap_note"])
    weights = payload.get("weights") or {}
    if weights:
        st.caption("Weights (proposal): " + ", ".join(
            f"{friendly_label(k)} {v}" for k, v in weights.items()))
    opportunities = sorted(payload["opportunities"],
                           key=lambda o: o.get("rank", 9999))
    st.write(f"Showing {len(opportunities)} opportunities.")
    # Take the domain from the register row (joined by unique_no): the register
    # is the truth for the proposed domain; even if opportunities.json's domain
    # field has changed, both original + proposed are shown correctly.
    # If no register row is found, the opp dict itself is used,
    # and if no mapping is found, the reason is shown; nothing is invented.
    rows_by_unique = {str(r.get("unique_no")): r for r in (rows or [])}
    for opp in opportunities:
        domain_row = rows_by_unique.get(str(opp.get("unique_no")), opp)
        claim = opp.get("confidence_claim") or {}
        source_ref = claim.get("source_ref") or {}
        sources = source_ref.get("evidence_sources") or []
        st.subheader(
            f"Rank {opp.get('rank', '?')} — #{opp.get('original_ids', '')} "
            f"{opp.get('display_name', '')}")
        st.write(
            f"Opportunity score: **{opp.get('opportunity_score', '?')}** · "
            f"Register score: {opp.get('register_total_score', '?')} / 35 · "
            f"{domain_text(domain_row, domain_mapping)} · "
            f"Register confidence: {opp.get('register_confidence', '?')}")
        flag_note = flagged_domain_note(
            domain_entry(domain_row, domain_mapping))
        if flag_note:
            st.warning(flag_note)
        st.write(f"**Confidence label: {opp.get('confidence_label', 'Hypothesis')}"
                 "** — a proposal, not proof")
        # Hypothesis claim and source in one place — no claim without evidence.
        st.write(f"**Hypothesis claim:** {claim.get('claim', 'No claim record.')}")
        st.write(f"**Claim source:** register row "
                 f"{clean_display_text(str(source_ref.get('register_row', 'no record')))} · "
                 f"Independent sources: {claim.get('independent_sources', 'no record')} · "
                 f"Test status: {friendly_value(claim.get('test_status'))} · "
                 f"Reproduced: {friendly_value(claim.get('reproduced'))}")
        if sources:
            st.write("**Evidence sources:**")
            for src in sources:
                st.markdown(f"- {src}")
        else:
            st.write("**Evidence sources:** no source record exists — "
                     "do not trust this claim.")
        with st.expander("Why this rank? Gap, ₹0 test and review questions"):
            for reason in opp.get("why") or []:
                st.markdown(f"- {reason}")
            if opp.get("research_gap_excerpt"):
                st.write(f"**Research gap:** {opp['research_gap_excerpt']}")
            if opp.get("zero_rupee_test_excerpt"):
                st.write(f"**₹0 test proposal:** {opp['zero_rupee_test_excerpt']}")
            for question in opp.get("review_questions") or []:
                st.markdown(f"- Review question: {question}")
        st.divider()


def _source_ref_lines(source_ref):
    """Turn source_ref into lines, honestly — hide nothing."""
    lines = []
    handled = {"evidence_sources", "file", "connections_file_used"}
    labels = [
        ("engine", "Engine"),
        ("register_row", "Register row"),
        ("unique_no", "Problem number"),
        ("original_ids", "Original ID"),
        ("rank", "Rank"),
        ("opportunity_score", "Opportunity score"),
        ("register_confidence", "Register confidence"),
        ("kind", "Kind"),
        ("priority", "Priority"),
        ("severity", "Severity"),
        ("doi", "DOI"),
        ("status", "Citation status"),
        ("registry", "Registry"),
        ("gap_note", "Gap note"),
    ]
    for field, label in labels:
        value = source_ref.get(field)
        if value not in (None, ""):
            shown = clean_display_text(str(value)) if field == "register_row" else friendly_value(value)
            lines.append(f"{label}: {shown}")
            handled.add(field)
    dois = source_ref.get("dois")
    if isinstance(dois, list) and dois:
        lines.append("DOIs: " + ", ".join(str(d) for d in dois))
        handled.add("dois")
    for field, value in source_ref.items():
        if field not in handled and value not in (None, "", [], {}):
            lines.append(f"{friendly_label(field)}: {friendly_value(value)}")
    return lines


def screen_confidence_claims(path=DEFAULT_CONFIDENCE_CLAIMS):
    st.title("Confidence Claims")
    st.write("For every claim, the Confidence Engine label — "
             "**Verified / Partial / Hypothesis / Unverified** — with its "
             "**reason** and **source**, so no claim looks certain "
             "without evidence. The label is about the state of the evidence, "
             "not a guarantee that the claim is true. This screen only "
             "**reads**; labels are not changed from here.")
    payload, note = load_confidence_claims(path)
    st.caption(note)
    if payload is None:
        st.warning("Confidence claims data was not found — the reason is written above. "
                   "The dashboard does not invent claims or labels itself.")
        return
    for warning in payload["warnings"]:
        st.warning(warning)
    if payload.get("report_note"):
        st.caption(clean_display_text(payload["report_note"]))
    if payload["inputs_used"] or payload["inputs_skipped"]:
        with st.expander("Which inputs were used, which were skipped"):
            for used in payload["inputs_used"]:
                st.markdown(f"- Used: {clean_display_text(str(used).split(':')[0].capitalize())} data")
            for skipped in payload["inputs_skipped"]:
                st.markdown(f"- Skipped: {clean_display_text(str(skipped).split(':')[0].capitalize())} data")

    counts = payload["counts"]
    cols = st.columns(4)
    for col, label in zip(cols, CONFIDENCE_ORDER):
        col.metric(label, counts.get(label, 0))
    if counts.get(NO_LABEL):
        st.warning(f"{counts[NO_LABEL]} claim(s) have no label record "
                   "— the reason is written above; do not trust them "
                   "without a label.")

    present = [label for label in CONFIDENCE_ORDER if counts.get(label)]
    present += sorted(label for label in counts
                      if label not in CONFIDENCE_ORDER)
    selected = st.multiselect("Filter by label", present,
                               default=present)
    claims = [c for c in payload["claims"]
              if (c["label"] or NO_LABEL) in selected]
    st.write(f"Showing {len(claims)} claims "
             f"(out of {len(payload['claims'])} total).")
    if not claims:
        st.warning("No claim matches the selected label filter. "
                   "Select at least one label above to see claims again.")
        return
    for index, claim in enumerate(claims, start=1):
        label = claim["label"]
        st.subheader(f"Claim {index} — "
                     f"{CONFIDENCE_LABEL.get(label, label or NO_LABEL)}")
        st.write(f"**Claim:** {claim['claim']}")
        if claim["reasons"]:
            st.write("**Reason for the label:**")
            for reason in claim["reasons"]:
                st.markdown(f"- {reason}")
        else:
            st.write("**Reason for the label:** no record — "
                     "do not trust a label without a reason.")
        # Source: input fields (from the claims file) + source_ref, in one place.
        input_bits = []
        for field, text in [
                ("source_type", "source type"),
                ("citation_status", "citation status"),
                ("independent_sources", "independent sources"),
                ("data_type", "data type"),
                ("test_status", "test status"),
                ("reproduced", "reproduced"),
                ("conflicts", "conflicts")]:
            if field in claim:
                input_bits.append(f"{friendly_label(field)}: {friendly_value(claim[field])}")
        if input_bits:
            st.write("**Source status:** " + " · ".join(input_bits))
        source_lines = _source_ref_lines(claim["source_ref"])
        sources = claim["source_ref"].get("evidence_sources")
        if source_lines or sources:
            st.write("**Source:**")
            for line in source_lines:
                st.markdown(f"- {line}")
            if isinstance(sources, list) and sources:
                st.write("**Evidence sources:**")
                for src in sources:
                    st.markdown(f"- {src}")
        else:
            st.write("**Source:** no source record exists — do not trust "
                     "this claim.")
        st.divider()


def _cloud_configure_from_secrets():
    """Pass Streamlit Secrets (SUPABASE_URL / SUPABASE_ANON_KEY) to the
    cloud module in memory. Keys never appear in code, GitHub or chat.
    On a laptop the same names can be set as environment variables."""
    if cloud_workspace is None:
        return False
    url = key = None
    try:
        url = st.secrets.get("SUPABASE_URL")
        key = st.secrets.get("SUPABASE_ANON_KEY")
    except Exception:
        url = key = None
    return cloud_workspace.configure(url, key)


def _render_cloud_signin(local_data):
    """Optional Supabase sign-in + cloud workspace. Local workspace below
    keeps working whether or not cloud is configured or signed in."""
    st.subheader("Cloud account (optional)")
    if cloud_workspace is None:
        st.info("Cloud sign-in is temporarily unavailable. "
                "The local workspace below still works on this device.")
        return
    _cloud_configure_from_secrets()
    status = cloud_workspace.status()
    if not status["configured"]:
        st.info(status["label"])
        return
    session = st.session_state.get("cloud_session")
    if not session:
        st.write("Sign in to see the same My Workspace on phone and "
                 "laptop. Your password goes only to Supabase Auth over "
                 "HTTPS; it is never stored by this platform.")
        email = st.text_input("Email", key="cloud_email",
                              placeholder="you@example.com")
        password = st.text_input(
            "Password", key="cloud_password", type="password",
            placeholder="At least 10 characters for a new account",
            help="Use Sign in if you already have an account. Use Create "
                 "account only the first time.")
        col1, col2, col3 = st.columns(3)
        with col1:
            if st.button("Sign in", key="cloud_signin"):
                try:
                    st.session_state["cloud_session"] = \
                        cloud_workspace.sign_in(email, password)
                    st.success("Signed in. Your cloud workspace is below.")
                    st.rerun()
                except cloud_workspace.CloudError as exc:
                    st.error(str(exc))
        with col2:
            if st.button("Create account", key="cloud_signup"):
                try:
                    result = cloud_workspace.sign_up(email, password)
                    if result.get("needs_email_confirmation"):
                        st.info(result["message"])
                    else:
                        st.session_state["cloud_session"] = result
                        st.success("Account created and signed in.")
                        st.rerun()
                except cloud_workspace.CloudError as exc:
                    st.error(str(exc))
        with col3:
            if st.button("Forgot password", key="cloud_reset"):
                try:
                    st.info(cloud_workspace.request_password_reset(email))
                except cloud_workspace.CloudError as exc:
                    st.error(str(exc))
        st.caption("First time here? Choose Create account, confirm the "
                   "email we send, then Sign in. New passwords need at "
                   "least 10 characters. Forgot password emails a reset link.")
        return
    st.success(f"Signed in as **{session.get('email', '')}**. This cloud "
               "workspace is yours only (Row Level Security: other users "
               "cannot see your rows).")
    if st.button("Sign out", key="cloud_signout"):
        cloud_workspace.sign_out(session)
        st.session_state.pop("cloud_session", None)
        st.rerun()
    if st.button("Import this device's local workspace into my account",
                 key="cloud_import"):
        try:
            counts = cloud_workspace.import_local_workspace(session,
                                                            local_data)
            st.success(f"Import sent: {counts['problems']} problem(s), "
                       f"{counts['evidence']} evidence item(s), "
                       f"{counts['tests']} test(s), "
                       f"{counts['skipped']} skipped. {counts['note']}")
        except cloud_workspace.CloudError as exc:
            st.error(str(exc))
    try:
        problems = cloud_workspace.list_problems(session)
        evidence = cloud_workspace.list_evidence(session)
        tests = cloud_workspace.list_tests(session)
    except cloud_workspace.CloudError as exc:
        st.error(str(exc))
        return
    st.write(f"**Cloud problems: {len(problems)}**")
    for entry in problems[:20]:
        st.write(f"- **{entry.get('title', '')}** — "
                 f"{entry.get('description') or ''}")
        st.caption(f"Confidence: {entry.get('confidence', 'Hypothesis')} · "
                   f"Added: {entry.get('created_at', '')}")
    with st.expander("Add a problem to cloud workspace"):
        c_title = st.text_input("Problem title", key="cloud_p_title")
        c_desc = st.text_area("Problem description", key="cloud_p_desc")
        if st.button("Save problem to cloud", key="cloud_add_problem"):
            try:
                cloud_workspace.add_problem(session, c_title, c_desc)
                st.success("Problem saved to your cloud workspace. "
                           "Reload to see it above.")
            except cloud_workspace.CloudError as exc:
                st.error(str(exc))
    st.write(f"**Cloud evidence: {len(evidence)}**")
    for entry in evidence[:20]:
        st.write(f"- **{entry.get('title') or entry.get('file_name', '')}**")
        st.caption(f"SHA-256: `{entry.get('sha256') or ''}` · "
                   f"Confidence: {entry.get('confidence', 'Partial')} — "
                   "saving does not verify it.")
    st.write(f"**Cloud tests and results: {len(tests)}**")
    st.caption("Personal workspace records only. Official records live "
               "in Failure Memory.")
    for entry in tests[:20]:
        st.write(f"- **{entry.get('problem', '')}** — "
                 f"**{entry.get('verdict', '')}**")
        st.caption(f"Hypothesis: {entry.get('hypothesis', '')} · "
                   f"Locked criteria: {entry.get('locked_criteria', '')}")
    st.divider()


def screen_workspace():
    st.title("My Workspace")
    st.write("Your own space: your problems, uploads, evidence, tests "
             "and results. Sign in (optional) for the same workspace on "
             "phone and laptop, or use the local workspace on this "
             "computer without any account.")
    if workspace_feature is None:
        st.error("My Workspace is temporarily unavailable. "
                 "Home search and upload still work.")
        return
    data = workspace_feature.load_workspace()
    _render_cloud_signin(data)
    st.subheader("Local workspace (this computer/browser)")
    st.warning("The local workspace below is **not** a cloud account. "
               "There is no password and no login security for it. On "
               "your own laptop its data stays in the workspace_data "
               "folder. On Streamlit Cloud local storage is temporary "
               "and can be lost on restart. Do not store private or "
               "patient data here. Use the cloud account above for "
               "workspace data you want on every device.")
    name = st.text_input("Your name (only shown here, no password)",
                         data.get("user_name", ""), key="ws_name",
                         placeholder="Example: your name")
    if st.button("Save my name", key="ws_save_name"):
        workspace_feature.set_user_name(data, name)
        workspace_feature.save_workspace(data)
        st.success("Name saved in this local workspace.")
    if data.get("user_name"):
        st.write(f"Welcome, **{data['user_name']}**.")
    st.button("Upload a file (Home, Path B)", key="ws_go_upload",
              on_click=goto, args=("Home",))

    st.subheader("My uploads")
    log_path = (upload_feature.UPLOADS_LOG if upload_feature
                else os.path.join(BASE, "uploads", "uploads_log.jsonl"))
    uploads = workspace_feature.read_uploads_log(log_path)
    if not uploads:
        st.write("No uploads yet. Go to Home, Path B, and upload a file "
                 "(maximum 200 MB).")
    for entry in uploads[:20]:
        st.write(f"**{entry.get('file_name','')}** "
                 f"({entry.get('extension','')}, "
                 f"{entry.get('size_bytes','')} bytes) — "
                 f"{entry.get('summary','')}")
        st.caption(f"Uploaded: {entry.get('uploaded_at_utc','')} · "
                   f"SHA-256: `{entry.get('sha256','')}` · "
                   f"Confidence: Partial")

    st.subheader("My problems")
    if not data["problems"]:
        st.write("No problem saved yet. Add one below, or search on Home.")
    for entry in data["problems"][:20]:
        st.write(f"**{entry.get('title','')}** — {entry.get('description','')}")
        st.caption(f"Confidence: {entry.get('confidence','Hypothesis')} · "
                   f"Added: {entry.get('created_at_utc','')}")
    with st.expander("Add a problem"):
        p_title = st.text_input("Problem title", key="ws_p_title")
        p_desc = st.text_area("Problem description", key="ws_p_desc")
        if st.button("Save problem", key="ws_add_problem"):
            entry = workspace_feature.add_problem(data, p_title, p_desc)
            if entry:
                workspace_feature.save_workspace(data)
                st.success("Problem saved. Reload to see it above.")
            else:
                st.warning("Write a problem title first.")

    st.subheader("My evidence")
    if not data["evidence"]:
        st.write("No saved evidence yet. Upload a file on Home, Path B, "
                 "and tap **Save evidence to My Workspace**.")
    for entry in data["evidence"][:20]:
        st.write(f"**{entry.get('title','')}** — saved "
                 f"{entry.get('saved_at_utc','')}")
        for i, note in enumerate(entry.get("notes", []), start=1):
            st.write(f"{i}. {note.get('text','')}")
            st.caption(f"Confidence: {note.get('confidence','Partial')} — "
                       "saving evidence does not verify it.")
        for doi in entry.get("dois", []):
            st.write(f"DOI detected: `{doi}` (not yet verified)")
        for g in entry.get("gap_signals", []):
            st.write(f"Gap signal: {g.get('text','')}")
        if entry.get("left_out"):
            st.caption(f"What was left out: {entry['left_out']}")
        st.divider()

    st.subheader("My tests and results")
    st.caption("Local workspace records only. PASS = locked criteria "
               "were met; FAIL = they were not; INCONCLUSIVE = no valid "
               "verdict. Official records live in Failure Memory.")
    if not data["tests"]:
        st.write("No test record yet. Upload a file on Home, write the "
                 "hypothesis and locked criteria, run the test, then "
                 "save the honest verdict.")
    for entry in data["tests"][:30]:
        st.write(f"**{entry.get('problem','')}** — "
                 f"**{entry.get('verdict','')}**")
        st.write(f"Hypothesis: {entry.get('hypothesis','')}")
        st.write(f"Locked criteria: {entry.get('locked_criteria','')}")
        if entry.get("result_summary"):
            st.write(f"Result: {entry['result_summary']}")
        st.caption(f"Dataset: {entry.get('dataset_name','')} · "
                   f"SHA-256: `{entry.get('dataset_sha256','')}` · "
                   f"Recorded: {entry.get('recorded_at_utc','')}")
        st.divider()


def screen_help():
    st.title("Help — how to use ProblemVerdict")
    st.markdown(
        "### Purpose\n"
        "**Problem → Evidence → Existing Technology → Research Gap → "
        "Hypothesis → Test → Result recorded.**\n\n"
        "ProblemVerdict is a scientific discovery platform. It is not a student "
        "revision app.\n")
    st.markdown(
        "### Start in 4 simple steps\n"
        "1. **Search a problem (Home, Path A):** type a word like "
        "*railway* or *water*. Tap **Open detail** on a result.\n"
        "2. **Or upload your file (Home, Path B):** PDF, DOCX, PPTX, TXT, "
        "MD, CSV, XLSX, JSON, JPG or PNG, maximum **200 MB**. You will see "
        "evidence lines, detected DOIs and research gap signals, each "
        "with a confidence label.\n"
        "3. **Hypothesis and locked criteria:** write the hypothesis and "
        "lock the test criteria BEFORE running a test. Check the Failure "
        "Memory warning so a failed test is not repeated blindly.\n"
        "4. **Record the result:** save PASS, FAIL or INCONCLUSIVE "
        "honestly in My Workspace. **Failure Memory** shows official "
        "recorded tests; **Confidence Claims** shows how strong each "
        "claim is.\n"
        "5. **Find papers:** on a search result or Problem Detail, tap "
        "**Find papers**. The platform searches OpenAlex, Semantic "
        "Scholar and Europe PMC live and checks each DOI "
        "(Verified / Mismatch / Not found / Unverified). A rate limit "
        "is shown honestly; results are cached for 7 days.\n"
        "6. **Explain:** tap **Explain this hypothesis**. If an AI key "
        "is set in the environment, the AI brain explains; otherwise a "
        "rule-based explanation is shown and labelled as such — it "
        "never pretends to be AI. The brain explains; the platform's "
        "locked criteria decide PASS/FAIL.\n")
    st.markdown(
        "### Confidence labels — what they mean\n"
        "- 🟢 **Verified** — confirmed by reliable sources.\n"
        "- 🟡 **Partial** — some evidence exists, gaps remain. Most "
        "things here are Partial, including evidence from uploads.\n"
        "- 🔵 **Hypothesis** — an idea, not yet tested. Not proof.\n"
        "- ⚪ **Unverified** — not yet checked.\n")
    st.markdown(
        "### Honest limits\n"
        "- Evidence lines are sentences from your own document. They are "
        "not checked against outside sources. Detected DOIs are not yet "
        "verified. Gap signals need human review.\n"
        "- Scanned PDFs and photos: text inside is not read yet (no OCR). "
        "The platform will say so; it will not invent evidence.\n"
        "- My Workspace has two parts. The optional cloud account keeps "
        "the same workspace on phone and laptop. The local workspace is "
        "only on this device/browser and can be lost when the app restarts; "
        "do not store private or patient data there.\n"
        "- No Evidence → No Claim. No Valid Reason → No Verdict. A PASS "
        "means locked criteria were met; it does not prove a hypothesis "
        "is true. No discovery or business success is guaranteed.\n")
    st.button("← Back to Home", key="help_back_home",
              on_click=goto, args=("Home",))


def main():
    if st is None:
        raise SystemExit("Streamlit is not installed. Run: pip install -r requirements.txt")
    st.set_page_config(page_title="ProblemVerdict", layout="wide")
    st.markdown(
        "<style>"
        "[data-testid='stMetricValue']{font-size:1.6rem}"
        "div[data-testid='stMarkdownContainer']{overflow-wrap:anywhere}"
        "@media (max-width:640px){"
        "[data-testid='stMetricValue']{font-size:1.3rem}"
        "h1{font-size:1.7rem!important}h2{font-size:1.35rem!important}"
        "h3{font-size:1.15rem!important}"
        ".stButton>button{width:100%;min-height:44px}"
        "div[data-testid='stHorizontalBlock']{flex-wrap:wrap}}"
        "</style>", unsafe_allow_html=True)
    st.sidebar.title("ProblemVerdict")
    st.sidebar.caption("Problem → Evidence → Hypothesis → Test")
    with st.sidebar.expander("Data file settings (advanced)"):
        csv_name = st.text_input("Register data file",
                                 os.path.basename(DEFAULT_CSV))
        failure_name = st.text_input("Failure Memory data file",
                                     os.path.basename(DEFAULT_FAILURE_MEMORY))
        test_log_name = st.text_input("Test log data file",
                                      os.path.basename(DEFAULT_TEST_LOG))
        opportunities_name = st.text_input(
            "Opportunity ranking data file",
            os.path.basename(DEFAULT_OPPORTUNITIES))
        confidence_name = st.text_input(
            "Confidence claims data file",
            os.path.basename(DEFAULT_CONFIDENCE_CLAIMS))
        domain_mapping_name = st.text_input(
            "Domain mapping data file",
            os.path.basename(DEFAULT_DOMAIN_MAPPING))
        csv_path = csv_name if os.path.dirname(csv_name) else os.path.join(
            os.path.dirname(DEFAULT_CSV), csv_name)
        failure_path = failure_name if os.path.dirname(failure_name) else os.path.join(
            os.path.dirname(DEFAULT_FAILURE_MEMORY), failure_name)
        test_log_path = test_log_name if os.path.dirname(test_log_name) else os.path.join(
            os.path.dirname(DEFAULT_TEST_LOG), test_log_name)
        opportunities_path = opportunities_name if os.path.dirname(
            opportunities_name) else os.path.join(
            os.path.dirname(DEFAULT_OPPORTUNITIES), opportunities_name)
        confidence_path = confidence_name if os.path.dirname(
            confidence_name) else os.path.join(
            os.path.dirname(DEFAULT_CONFIDENCE_CLAIMS), confidence_name)
        domain_mapping_path = domain_mapping_name if os.path.dirname(
            domain_mapping_name) else os.path.join(
            os.path.dirname(DEFAULT_DOMAIN_MAPPING), domain_mapping_name)
    domain_mapping, domain_mapping_note = load_domain_mapping(
        domain_mapping_path)
    try:
        rows = load_rows(csv_path)
    except OSError as exc:
        st.error("Register data was not found — the dashboard only "
                 "reads data, it does not invent it.")
        return
    if st.session_state.get("screen") not in SCREENS:
        st.session_state["screen"] = "Home"
    screen = st.sidebar.radio("Screen", SCREENS, key="screen")
    st.sidebar.caption("Start on Home: search a problem or upload a file. "
                       "Sign in in My Workspace to keep the same workspace "
                       "on phone and laptop.")
    if screen == "Home":
        screen_home(rows, domain_mapping, domain_mapping_note)
    elif screen == "My Workspace":
        screen_workspace()
    elif screen == "Help":
        screen_help()
    elif screen == "Problems List":
        screen_list(rows, domain_mapping, domain_mapping_note)
    elif screen == "Problem Detail":
        screen_detail(rows, domain_mapping, domain_mapping_note)
    elif screen == "Opportunity Ranking":
        screen_opportunities(opportunities_path, domain_mapping,
                             domain_mapping_note, rows)
    elif screen == "Confidence Claims":
        screen_confidence_claims(confidence_path)
    else:
        screen_failure_memory(rows, failure_path, test_log_path)


if __name__ == "__main__":
    main()
