#!/usr/bin/env python3
"""Personal workspace for the Unified AI Scientific Discovery Platform.

Purpose: Problem -> Evidence -> Technology -> Research Gap -> Hypothesis
-> Test -> Result recorded. Local-only workspace: my problems, my
uploads/evidence, my tests/results. No revision schedule, no mistake
record, no password, no cloud account claim. Stored in one local JSON
file (workspace_data/workspace.json). Never writes to the register,
database, test log or Failure Memory. Test records saved here are local
workspace records, not official test-log records.

Honest limits: anyone with access to this computer/folder can read it;
on Streamlit Cloud local storage is temporary. Evidence keeps its
Partial label; saving does not verify it.
"""
import json, os, uuid
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_DIR = os.path.join(BASE, "workspace_data")
WORKSPACE_FILE = os.path.join(WORKSPACE_DIR, "workspace.json")
VERDICTS = ("PASS", "FAIL", "INCONCLUSIVE")

def _now(): return datetime.now(timezone.utc).isoformat()

def empty_workspace():
    return {"user_name": "", "created_at_utc": _now(), "problems": [],
            "evidence": [], "tests": [], "confidence": "Partial",
            "note": "Local workspace only. No password, no cloud account."}

def load_workspace(path=WORKSPACE_FILE):
    try:
        with open(path, encoding="utf-8") as fh: data = json.load(fh)
        if not isinstance(data, dict): return empty_workspace()
        base = empty_workspace()
        for k in ("user_name", "created_at_utc", "problems", "evidence", "tests"):
            if k in data: base[k] = data[k]
        # Migrate old saved notes to evidence; drop revision/mistake data.
        if isinstance(data.get("notes"), list):
            base["evidence"] = list(base["evidence"]) + data["notes"]
        for k in ("problems", "evidence", "tests"):
            if not isinstance(base[k], list): base[k] = []
        return base
    except (OSError, ValueError):
        return empty_workspace()

def save_workspace(data, path=WORKSPACE_FILE):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path

def set_user_name(data, name):
    data["user_name"] = (name or "").strip()[:80]; return data

def save_upload_evidence(data, result):
    notes = result.get("notes") or []
    entry = {"id": uuid.uuid4().hex[:12], "kind": "upload_evidence",
        "title": result.get("file_name", "Uploaded file"),
        "sha256": result.get("sha256", ""), "summary": result.get("summary", ""),
        "notes": [{"text": n.get("text",""), "confidence": n.get("confidence","Partial")} for n in notes],
        "dois": result.get("dois", []), "gap_signals": result.get("gap_signals", []),
        "left_out": result.get("left_out", ""), "confidence": "Partial",
        "saved_at_utc": _now()}
    data["evidence"].insert(0, entry); return entry

def add_problem(data, title, description=""):
    title = (title or "").strip()
    if not title: return None
    entry = {"id": uuid.uuid4().hex[:12], "title": title[:200],
        "description": (description or "").strip()[:2000],
        "confidence": "Hypothesis", "created_at_utc": _now()}
    data["problems"].insert(0, entry); return entry

def add_test_record(data, problem, hypothesis, locked_criteria, verdict,
                    dataset_name="", dataset_sha256="", result_summary=""):
    """Local test record. Locked criteria and honest verdict required."""
    problem=(problem or "").strip(); hypothesis=(hypothesis or "").strip()
    locked_criteria=(locked_criteria or "").strip(); verdict=(verdict or "").strip().upper()
    if not problem or not hypothesis or not locked_criteria: return None
    if verdict not in VERDICTS: return None
    entry = {"id": uuid.uuid4().hex[:12], "problem": problem[:200],
        "hypothesis": hypothesis[:2000], "locked_criteria": locked_criteria[:2000],
        "verdict": verdict, "dataset_name": (dataset_name or "")[:200],
        "dataset_sha256": (dataset_sha256 or "")[:128],
        "result_summary": (result_summary or "").strip()[:2000],
        "confidence": "Partial", "recorded_at_utc": _now(),
        "note": "Local workspace record only; not written to the official test log or Failure Memory."}
    data["tests"].insert(0, entry); return entry

def read_uploads_log(log_path):
    entries = []
    try:
        with open(log_path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try: entries.append(json.loads(line))
                    except ValueError: continue
    except OSError:
        return []
    return list(reversed(entries))
