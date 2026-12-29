#!/usr/bin/env python3
"""Reproducibility Engine (lightweight version) — test log + Failure Memory.

Keeps a sealed record of every test: data source, code, date,
locked criteria and result. Failed tests go into Failure Memory so
that the same mistake is not repeated. Changing criteria after the
result is not possible in this system — records are append-only, an
old record is never edited; a correction creates a new record.

Python standard library only. No money, no external messages.
It does not touch the register CSV at all.

Commands:
  add SPEC.json     add a new test record (see examples/ for the spec format)
  list              list all records
  show ID           show one record in full
  recall "TEXT"     show prior records matching a problem/hypothesis
                    (failure recall: check this BEFORE locking a new test)
  failure-memory    build the failed-records report (MD + JSON)
  verify            re-check the hashes of code/data files and the record hash chain
  verify-chain      check only the record hash chain (tamper evidence)

Hash chain (added 28 Dec 2026): every NEW record carries
previous_record_hash and record_hash, where
record_hash = SHA256(canonical_json({"record": record,
"previous_hash": previous_record_hash})) and canonical_json is
json.dumps(..., sort_keys=True, separators=(",", ":"),
ensure_ascii=False) encoded as UTF-8. The "record" hashed excludes
the two hash fields themselves (previous_hash is supplied separately).
Records written before the chain existed are legacy history and are
never rewritten: they may only appear as a prefix, and the first
chained record's previous_record_hash is
"legacy-checkpoint:<sha256 of the exact legacy log lines, each
terminated by a newline>", so editing or deleting a legacy record is
detected once the chain has started. An empty log starts from
"genesis:" + 64 zeros. Honest limit: a hash chain is tamper
EVIDENCE, not full security — someone with file access could rewrite
the whole chain, or truncate the last record(s), and recompute
hashes. Signed checkpoints or an external trusted hash backup are
still needed later.

Record type: if the spec has no "record_type", it is treated as
"test" (verdict PASS/FAIL, failures go to Failure Memory). Each
pipeline run is recorded with type "pipeline_run" (verdict
COMPLETED / STOPPED_EARLY) — a pipeline stopping is not a scientific
failure, so it does not go into Failure Memory. A test whose data
gate was not met is recorded with "inconclusive_reason" in the spec
and verdict INCONCLUSIVE — never as FAIL, and it does not enter
Failure Memory as a failure.
"""
import argparse
import hashlib
import json
import math
import os
import platform
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEFAULT_LOG = HERE / "output" / "test_log.jsonl"
DEFAULT_FM_PREFIX = HERE / "output" / "failure_memory"


def _reject_json_constant(name):
    raise ValueError(f"non-finite JSON constant {name!r} is not allowed")


def _strict_parse_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"non-finite JSON number {text!r} is not allowed")
    return value


def _strict_parse_int(text):
    # Reject integers too large to be a finite measurement / safe JSON
    # value here (also avoids huge-int conversion crashes downstream).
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


def sha256_of(path: Path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


HASH_ROOT_ENV = "SDP_HASH_ROOT"
LOCAL_MODE_ENV = "PV_LOCAL_MODE"

_WINDOWS_DRIVE_ROOT = re.compile(r"^[A-Za-z]:[\\/]*$")
_WINDOWS_DRIVE_RELATIVE = re.compile(r"^[A-Za-z]:")


def approved_hash_root():
    """Approved root for dataset/code file hashing (owner policy, v4).

    Only files whose fully resolved path (symlinks resolved) lies
    inside this root are opened or hashed. Default: this engine's
    project root. SDP_HASH_ROOT may override it ONLY in local mode
    (PV_LOCAL_MODE=1, single-user operator machine); in multi-user /
    public mode (PV_LOCAL_MODE unset or != "1") setting SDP_HASH_ROOT
    is rejected, so environment configuration can never broaden the
    root beyond the default project root. Even in local mode the
    configured root must be an absolute, existing directory and must
    not be a filesystem/drive root, the home directory, or any
    broader parent of home. Relative, drive-relative (C:foo),
    nonexistent, and non-directory values are rejected with a
    controlled ValueError. A path declared in a spec is never by
    itself authorization to read arbitrary host files."""
    configured = os.environ.get(HASH_ROOT_ENV, "").strip()
    if not configured:
        return ROOT.resolve()
    if os.environ.get(LOCAL_MODE_ENV) != "1":
        raise ValueError(
            f"{HASH_ROOT_ENV} may only be set in local mode "
            f"({LOCAL_MODE_ENV}=1); in multi-user mode the approved "
            "hash root is fixed to the project root")
    if _WINDOWS_DRIVE_ROOT.match(configured):
        raise ValueError(
            f"{HASH_ROOT_ENV} must not be a filesystem/drive root: "
            f"{configured!r}")
    if _WINDOWS_DRIVE_RELATIVE.match(configured) and os.name != "nt":
        raise ValueError(
            f"{HASH_ROOT_ENV} must be an absolute path on this "
            f"platform: {configured!r}")
    candidate = Path(configured)
    if not candidate.is_absolute():
        raise ValueError(
            f"{HASH_ROOT_ENV} must be an absolute path: {configured!r}")
    root = candidate.resolve()
    if root == Path(root.anchor):
        raise ValueError(
            f"{HASH_ROOT_ENV} must not be a filesystem/drive root: "
            f"{configured!r}")
    home = Path.home().resolve()
    if root == home or root in home.parents:
        raise ValueError(
            f"{HASH_ROOT_ENV} must not be the home directory or a "
            f"broader parent directory: {configured!r}")
    if not root.is_dir():
        raise ValueError(
            f"{HASH_ROOT_ENV} must be an existing directory: "
            f"{configured!r}")
    return root


def _resolve_under_hash_root(rel_or_abs):
    if not isinstance(rel_or_abs, str) or not rel_or_abs.strip():
        raise ValueError("file path must be a non-empty string")
    root = approved_hash_root()
    candidate = Path(rel_or_abs)
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve()
    if resolved != root and root not in resolved.parents:
        return None
    return resolved


def file_entry(rel_or_abs: str):
    """Record for a file inside the approved hash root: path, size,
    sha256. Files outside the root (including symlink escapes and
    absolute paths elsewhere) are not opened; that is recorded
    honestly with sha256=None."""
    resolved = _resolve_under_hash_root(rel_or_abs)
    if resolved is None:
        return {"path": rel_or_abs, "exists": False, "size_bytes": None,
                "sha256": None,
                "note": "Outside approved hash root "
                        f"({HASH_ROOT_ENV} or project root); "
                        "file was not opened"}
    if resolved.is_file():
        return {"path": rel_or_abs, "exists": True,
                "size_bytes": resolved.stat().st_size,
                "sha256": sha256_of(resolved)}
    return {"path": rel_or_abs, "exists": False, "size_bytes": None,
            "sha256": None, "note": "File not found at the time of recording"}


def load_log(log_path: Path):
    if not log_path.is_file():
        return []
    records = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            records.append(strict_json_loads(line))
    return records


def load_log_raw(log_path: Path):
    """(records, raw_lines) with raw_lines aligned to records.
    Raw lines are kept exactly as stored (only the newline removed),
    because the legacy checkpoint hashes the stored bytes."""
    if not log_path.is_file():
        return [], []
    records, raw_lines = [], []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(strict_json_loads(line))
            raw_lines.append(line)
    return records, raw_lines


# --- Hash chain: tamper evidence for the append-only log ----------------
GENESIS_HASH = "genesis:" + "0" * 64
CHAIN_FIELDS = ("previous_record_hash", "record_hash")


def canonical_json_bytes(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def compute_record_hash(record, previous_hash):
    """SHA256(canonical_json({"record": record,
    "previous_hash": previous_hash})). The hashed record excludes the
    two hash fields; previous_hash is supplied separately."""
    body = {k: v for k, v in record.items() if k not in CHAIN_FIELDS}
    return hashlib.sha256(canonical_json_bytes(
        {"record": body, "previous_hash": previous_hash})).hexdigest()


def legacy_checkpoint_hash(raw_legacy_lines):
    """Checkpoint over pre-chain history: SHA-256 of the exact stored
    legacy lines, each terminated by a newline."""
    data = "".join(line + "\n" for line in raw_legacy_lines)
    return "legacy-checkpoint:" + hashlib.sha256(
        data.encode("utf-8")).hexdigest()


def next_previous_hash(records, raw_lines):
    """previous_record_hash for a record appended after `records`."""
    if not records:
        return GENESIS_HASH
    last = records[-1]
    if last.get("record_hash"):
        return last["record_hash"]
    return legacy_checkpoint_hash(raw_lines)


def verify_chain(records, raw_lines):
    """Check the whole chain. Returns (ok, messages).
    Legacy (pre-chain) records are allowed only as a prefix and are
    covered by the first chained record's legacy checkpoint. Editing
    or deleting any record at or before the last chained record
    causes a mismatch. Truncating records after the last chained
    record, or rewriting and rehashing the whole file, is NOT
    detectable by a hash chain alone."""
    messages = []
    legacy_raw = []
    seen_chained = False
    prev_hash = None
    chained = 0
    for i, (r, raw) in enumerate(zip(records, raw_lines)):
        if not isinstance(r, dict):
            messages.append(
                f"CHAIN BROKEN at record {i + 1}: not an object.")
            return False, messages
        has_prev = "previous_record_hash" in r
        has_hash = "record_hash" in r
        if not has_prev and not has_hash:
            if seen_chained:
                messages.append(
                    f"CHAIN BROKEN at record {i + 1} ({r.get('id')}): "
                    "record without hash fields after chained records "
                    "(legacy records may only be a prefix).")
                return False, messages
            legacy_raw.append(raw)
            continue
        if has_prev != has_hash:
            messages.append(
                f"CHAIN BROKEN at record {i + 1} ({r.get('id')}): "
                "only one of previous_record_hash/record_hash present.")
            return False, messages
        if not seen_chained:
            expected_prev = (legacy_checkpoint_hash(legacy_raw)
                             if legacy_raw else GENESIS_HASH)
            seen_chained = True
        else:
            expected_prev = prev_hash
        if r["previous_record_hash"] != expected_prev:
            messages.append(
                f"CHAIN BROKEN at record {i + 1} ({r.get('id')}): "
                "previous_record_hash mismatch — an earlier record "
                "was edited, deleted, or inserted, or the legacy "
                "history changed after the chain started.")
            messages.append(f"  stored previous:   {r['previous_record_hash']}")
            messages.append(f"  expected previous: {expected_prev}")
            return False, messages
        recomputed = compute_record_hash(r, r["previous_record_hash"])
        if recomputed != r["record_hash"]:
            messages.append(
                f"CHAIN BROKEN at record {i + 1} ({r.get('id')}): "
                "record_hash mismatch — this record's content was "
                "edited after it was recorded.")
            messages.append(f"  stored record_hash:     {r['record_hash']}")
            messages.append(f"  recomputed record_hash: {recomputed}")
            return False, messages
        prev_hash = r["record_hash"]
        chained += 1
    if chained == 0:
        messages.append(
            f"Hash chain not started yet: {len(records)} legacy "
            "record(s), none chained. They are history and will be "
            "covered by the legacy checkpoint in the first chained "
            "record; until then edits to them are not detectable "
            "by the chain.")
    else:
        messages.append(
            f"Hash chain OK: {chained} chained record(s) verified"
            + (f", covering {len(legacy_raw)} legacy record(s) via "
               "the legacy checkpoint." if legacy_raw else "."))
        messages.append(f"Chain head record_hash: {prev_hash}")
    return True, messages


def cmd_verify_chain(args):
    records, raw_lines = load_log_raw(Path(args.log))
    ok, messages = verify_chain(records, raw_lines)
    for m in messages:
        print(m)
    return 0 if ok else 1


OPERATORS = {
    ">=": lambda v, t: v >= t,
    "<=": lambda v, t: v <= t,
    ">": lambda v, t: v > t,
    "<": lambda v, t: v < t,
    "==": lambda v, t: v == t,
    "!=": lambda v, t: v != t,
}


def _is_number(x):
    # bool is not a measurement; NaN/Infinity are not finite results;
    # huge ints must be a clean rejection, not an OverflowError.
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return False
    if isinstance(x, int):
        return x.bit_length() <= 1024
    return math.isfinite(x)


def evaluate_criterion(c):
    """Recompute one criterion from operator/threshold/result_value.
    Caller-supplied 'passed' is never trusted. Returns True/False, or
    None when result_value is None (data gate not met). Raises
    ValueError on malformed criteria."""
    if not isinstance(c, dict):
        raise ValueError(f"criterion is not an object: {c!r}")
    op = c.get("operator")
    if not isinstance(op, str) or op not in OPERATORS:
        raise ValueError(f"operator '{op}' is not valid "
                         f"(one of {sorted(OPERATORS)})")
    if not _is_number(c.get("threshold")):
        raise ValueError(f"threshold is not a finite number: {c.get('threshold')!r}")
    value = c.get("result_value")
    if value is None:
        return None
    if not _is_number(value):
        raise ValueError(f"result_value is not a finite number: {value!r}")
    return bool(OPERATORS[op](value, c["threshold"]))


def criteria_fingerprint(criteria):
    """SHA-256 over the locked part of the criteria only
    (metric/operator/threshold), canonical JSON."""
    if not isinstance(criteria, list):
        raise ValueError("criteria must be a list")
    core = []
    for c in criteria:
        if not isinstance(c, dict):
            raise ValueError(f"criterion is not an object: {c!r}")
        if not isinstance(c.get("metric"), str) or not c["metric"]:
            raise ValueError("criterion metric must be a non-empty string")
        if not isinstance(c.get("operator"), str) \
                or c["operator"] not in OPERATORS:
            raise ValueError(f"operator {c.get('operator')!r} is not valid")
        if not _is_number(c.get("threshold")):
            raise ValueError(
                f"threshold is not a finite number: {c.get('threshold')!r}")
        core.append({"metric": c["metric"], "operator": c["operator"],
                     "threshold": c["threshold"]})
    return hashlib.sha256(canonical_json_bytes(core)).hexdigest()


def verdict_of(criteria, record_type="test", inconclusive_reason=""):
    """Verdict recomputed from operator/threshold/result_value; the
    stored 'passed' flag is never trusted.

    Rules (v3): a known FAIL is never hidden. If any criterion
    recomputes to False the verdict is FAIL (STOPPED_EARLY for a
    pipeline run), even if another criterion is null and an
    inconclusive_reason is supplied. INCONCLUSIVE is only for a
    test record where no criterion failed, at least one
    result_value is null (data gate not met) and a reason is
    recorded. A reason with every result non-null is refused, and
    pipeline runs cannot be INCONCLUSIVE."""
    if inconclusive_reason is None:
        inconclusive_reason = ""
    if not isinstance(inconclusive_reason, str):
        raise ValueError("inconclusive_reason must be a string")
    reason = inconclusive_reason.strip()
    if record_type not in ("test", "pipeline_run"):
        raise ValueError(f"record_type {record_type!r} is not allowed")
    if not isinstance(criteria, list):
        raise ValueError("criteria must be a list")
    if not criteria:
        return "UNDECIDED (no criteria recorded)"
    results = [evaluate_criterion(c) for c in criteria]
    if any(r is False for r in results):
        return "STOPPED_EARLY" if record_type == "pipeline_run" else "FAIL"
    if any(r is None for r in results):
        if record_type == "pipeline_run":
            raise ValueError(
                "pipeline_run criteria with result_value=null cannot "
                "be INCONCLUSIVE; record the completed criteria or "
                "do not record the run")
        if not reason:
            raise ValueError(
                "result_value=null needs an inconclusive_reason "
                "(which data gate was not met)")
        return "INCONCLUSIVE"
    if reason:
        raise ValueError(
            "inconclusive_reason given but every result_value is "
            "non-null: INCONCLUSIVE is only for a data gate not met "
            "(result_value=null); non-null results decide PASS/FAIL")
    return "COMPLETED" if record_type == "pipeline_run" else "PASS"


# --- G1: failure recall -------------------------------------------------
# Search prior records by problem/hypothesis text so an old FAIL (or PASS)
# is shown BEFORE a new test on the same hypothesis is locked or run.
RECALL_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "with", "by",
    "for", "is", "are", "be", "will", "than", "then", "that", "this",
    "it", "as", "at", "from", "into", "under", "over", "per", "via",
}


def recall_tokens(text):
    return {t for t in re.findall(r"[a-z0-9]+", (text if isinstance(text, str) else "").lower())
            if len(t) > 2 and t not in RECALL_STOPWORDS}


def recall_matches(records, query, min_shared=3, min_score=0.12,
                   tests_only=True):
    """Prior records whose problem+hypothesis shares content tokens with
    the query. Returns [(score, shared_tokens, record)] best first.
    Exact hypothesis text always matches (score 1.0). Pipeline runs are
    excluded by default: they are not scientific test results."""
    q = recall_tokens(query)
    if not q:
        return []
    out = []
    for r in records:
        if tests_only and r.get("record_type", "test") != "test":
            continue
        hyp = r.get("hypothesis", "").strip().lower()
        exact = bool(hyp) and hyp in (query or "").strip().lower()
        shared = q & recall_tokens(r.get("problem", "") + " "
                                   + r.get("hypothesis", ""))
        score = 1.0 if exact else len(shared) / len(q)
        if exact or (len(shared) >= min_shared and score >= min_score):
            out.append((score, sorted(shared), r))
    out.sort(key=lambda x: (x[0], x[2].get("test_date", "")), reverse=True)
    return out


def format_recall(matches, query):
    lines = []
    if not matches:
        lines.append("Failure recall: no prior record matches this "
                     "problem/hypothesis.")
        return lines
    lines.append(f"Failure recall: {len(matches)} prior record(s) match "
                 "this problem/hypothesis — read them BEFORE locking "
                 "or running a new test:")
    for score, shared, r in matches:
        lines.append(f"  [{r['verdict']}] {r['id']} ({r['test_date']}) "
                     f"match={score:.2f} shared={','.join(shared)}")
        lines.append(f"    Problem: {r['problem']}")
        lines.append(f"    Hypothesis: {r['hypothesis']}")
        ds = r.get("data_source") or {}
        if ds.get("name") or ds.get("version"):
            lines.append(f"    Dataset: {ds.get('name', '')} "
                         f"version: {ds.get('version', '')}")
        for fname, digest in (ds.get("sha256") or {}).items():
            lines.append(f"    Dataset SHA-256 {fname}: {digest}")
        exp = r.get("experiment") or {}
        if exp.get("configuration"):
            lines.append("    Configuration: "
                         + strict_json_dumps(exp["configuration"],
                                      ensure_ascii=False))
        if exp.get("command"):
            lines.append("    Command: " + " ".join(exp["command"]))
        if (r.get("plan_lock") or {}).get("fingerprint_sha256"):
            lines.append("    Locked plan fingerprint: "
                         + r["plan_lock"]["fingerprint_sha256"]
                         + f" (locked {r['plan_lock'].get('locked_on', '')})")
        for c in r.get("locked_criteria", []):
            mark = ("PASS" if c.get("passed") is True else
                    "FAIL" if c.get("passed") is False else "—")
            lines.append(f"    - {c['metric']}: result {c['result_value']} "
                         f"(required {c['operator']} {c['threshold']}) — {mark}")
        if r.get("result_summary"):
            lines.append(f"    Summary: {r['result_summary']}")
    fails = [r for _, _, r in matches if r["verdict"] == "FAIL"]
    if fails:
        lines.append("WARNING: this hypothesis (or a close one) has FAILED "
                     "before — see the FAIL record(s) above. Do not repeat "
                     "it unchanged and do not change the criteria to hide it.")
    return lines


def cmd_recall(args):
    records = load_log(Path(args.log))
    query = " ".join(args.text)
    matches = recall_matches(records, query)
    if args.json:
        print(strict_json_dumps(
            [{"score": round(s, 4), "shared_tokens": shared,
              "id": r["id"], "verdict": r["verdict"],
              "test_date": r["test_date"], "problem": r["problem"],
              "hypothesis": r["hypothesis"],
              "locked_criteria": r.get("locked_criteria", []),
              "result_summary": r.get("result_summary", "")}
             for s, shared, r in matches], ensure_ascii=False, indent=2))
    else:
        print("\n".join(format_recall(matches, query)))
    return 0


def cmd_add(args):
    try:
        return _cmd_add(args)
    except (ValueError, TypeError, AttributeError, OverflowError,
            OSError) as exc:
        # Malformed input is a controlled refusal, never a crash.
        print(f"Error: invalid spec: {exc}")
        return 1


def _cmd_add(args):
    try:
        spec = strict_json_loads(Path(args.spec).read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        print(f"Error: spec is not strict JSON: {exc}")
        return 1
    if not isinstance(spec, dict):
        print("Error: spec must be a JSON object.")
        return 1
    required = ["id", "problem", "hypothesis", "test_date",
                "data_source", "code", "locked_criteria"]
    missing = [k for k in required if k not in spec]
    if missing:
        print(f"Error: spec is missing these fields: {missing}")
        return 1
    for key in ("id", "problem", "hypothesis", "test_date"):
        if not isinstance(spec[key], str) or not spec[key].strip():
            print(f"Error: spec field '{key}' must be a non-empty string.")
            return 1
    if not isinstance(spec["data_source"], dict):
        print("Error: data_source must be an object.")
        return 1
    if not isinstance(spec["code"], dict):
        print("Error: code must be an object.")
        return 1
    for key in ("verdict", "inconclusive_reason", "result_summary",
                "notes", "record_type"):
        if key in spec and spec[key] is not None \
                and not isinstance(spec[key], str):
            print(f"Error: spec field '{key}' must be a string.")
            return 1
    if "claims_not_made" in spec and (
            not isinstance(spec["claims_not_made"], list)
            or not all(isinstance(x, str)
                       for x in spec["claims_not_made"])):
        print("Error: claims_not_made must be a list of strings.")
        return 1
    for key in ("experiment", "evidence"):
        if key in spec and not isinstance(spec[key], dict):
            print(f"Error: spec field '{key}' must be an object.")
            return 1

    log_path = Path(args.log)
    existing, existing_raw = load_log_raw(log_path)
    chain_ok, chain_messages = verify_chain(existing, existing_raw)
    if not chain_ok:
        print("Error: the existing log's hash chain is broken; "
              "refusing to append to a tampered log.")
        for m in chain_messages:
            print(m)
        return 1
    if not all(isinstance(r, dict) and isinstance(r.get("id"), str)
               for r in existing):
        print("Error: existing log contains a malformed record; "
              "refusing to append.")
        return 1
    if any(r["id"] == spec["id"] for r in existing):
        print(f"Error: id '{spec['id']}' is already recorded. "
              "Old records are never edited — use a new id for a new test.")
        return 1

    inconclusive_reason = (spec.get("inconclusive_reason") or "").strip()
    if spec.get("verdict") == "INCONCLUSIVE" and not inconclusive_reason:
        print("Error: verdict INCONCLUSIVE needs an 'inconclusive_reason' "
              "(which data gate was not met). It is never recorded as FAIL.")
        return 1

    # P0-4: recompute every criterion; never trust supplied 'passed'.
    raw_criteria = spec["locked_criteria"]
    if not isinstance(raw_criteria, list) or not raw_criteria:
        print("Error: locked_criteria must be a non-empty list — "
              "no criteria, no verdict.")
        return 1
    # Precompute so a known FAIL is never hidden by a null criterion.
    _precomputed = []
    for _c in raw_criteria:
        if isinstance(_c, dict) and all(
                k in _c for k in ("metric", "operator", "threshold",
                                  "result_value")):
            try:
                _precomputed.append(evaluate_criterion(_c))
            except ValueError:
                _precomputed.append("invalid")
        else:
            _precomputed.append("invalid")
    _has_known_fail = any(r is False for r in _precomputed)
    criteria = []
    for c in raw_criteria:
        if not isinstance(c, dict):
            print(f"Error: criterion is not an object: {c!r}")
            return 1
        for k in ("metric", "operator", "threshold", "result_value"):
            if k not in c:
                print(f"Error: '{k}' is missing from criteria: {c}")
                return 1
        try:
            recomputed = evaluate_criterion(c)
        except ValueError as exc:
            print(f"Error: criterion '{c.get('metric')}': {exc}")
            return 1
        if recomputed is None and not inconclusive_reason \
                and not _has_known_fail:
            print("Error: a criterion with result_value=null is only "
                  "allowed for an INCONCLUSIVE record with an "
                  "inconclusive_reason.")
            return 1
        if "passed" in c and c["passed"] is not recomputed:
            print(f"Error: criterion '{c['metric']}' claims "
                  f"passed={c['passed']!r} but {c['result_value']} "
                  f"{c['operator']} {c['threshold']} recomputes to "
                  f"{recomputed}. Refusing to record a false verdict.")
            return 1
        normalized = dict(c)
        normalized["passed"] = recomputed
        criteria.append(normalized)

    if inconclusive_reason and all(c["result_value"] is not None
                                   for c in criteria):
        print("Error: inconclusive_reason given but every "
              "result_value is non-null. INCONCLUSIVE is only for a "
              "data gate not met (result_value=null); non-null "
              "results decide PASS/FAIL.")
        return 1

    record_type = spec.get("record_type", "test")
    if record_type not in ("test", "pipeline_run"):
        print(f"Error: record_type '{record_type}' is not allowed "
              "(test or pipeline_run).")
        return 1
    if inconclusive_reason and record_type != "test" \
            and not _has_known_fail:
        print("Error: INCONCLUSIVE is only for record_type 'test'.")
        return 1

    verdict = verdict_of(criteria, record_type, inconclusive_reason)
    claimed_verdict = spec.get("verdict")
    if claimed_verdict and claimed_verdict != verdict:
        print(f"Error: spec claims verdict {claimed_verdict!r} but the "
              f"locked criteria recompute to {verdict!r}. Refusing.")
        return 1

    # P0-4: locked-plan / criteria fingerprint verification.
    if "plan_lock" in spec and spec["plan_lock"] is not None \
            and not isinstance(spec["plan_lock"], dict):
        print("Error: plan_lock must be an object.")
        return 1
    plan_lock = dict(spec.get("plan_lock") or {})
    plan_lock_verification = "not supplied"
    supplied_cfp = (spec.get("criteria_fingerprint")
                    or plan_lock.get("criteria_fingerprint"))
    if supplied_cfp:
        if not isinstance(supplied_cfp, str) \
                or supplied_cfp != criteria_fingerprint(criteria):
            print("Error: criteria fingerprint mismatch — the locked "
                  "criteria (metric/operator/threshold) were changed "
                  "after locking. Refusing.")
            return 1
        plan_lock_verification = "criteria fingerprint verified"
    core = plan_lock.get("plan_core")
    if core is None:
        core = plan_lock.get("core")
    if core is not None:
        if not isinstance(core, dict) or not core:
            print("Error: plan_core must be a non-empty object.")
            return 1
        if not isinstance(core.get("criteria"), list) \
                or not core["criteria"]:
            print("Error: plan_core.criteria must be a non-empty list.")
            return 1
        actual_fp = hashlib.sha256(
            canonical_json_bytes(core)).hexdigest()
        stored_fp = plan_lock.get("fingerprint_sha256")
        if not (isinstance(stored_fp, str) and len(stored_fp) == 64
                and all(ch in "0123456789abcdef" for ch in stored_fp)):
            print("Error: plan_core supplied without a valid stored "
                  "fingerprint_sha256 (64-char hex); locked-plan "
                  "fingerprint cannot be reported as verified. "
                  "Refusing.")
            return 1
        if stored_fp != actual_fp:
            print("Error: locked-plan fingerprint mismatch — the plan "
                  "was changed after locking. Refusing.")
            return 1
        locked = core.get("criteria") or []
        if criteria_fingerprint(locked) != criteria_fingerprint(criteria):
            print("Error: spec criteria differ from the locked plan "
                  "criteria (tampered threshold/operator/metric). "
                  "Refusing.")
            return 1
        plan_lock_verification = "locked-plan fingerprint verified"
    elif plan_lock.get("fingerprint_sha256"):
        # Fingerprint present but no plan core to recompute from:
        # record honestly that it could not be verified here.
        plan_lock_verification = ("fingerprint supplied but plan core "
                                  "not supplied — NOT verified")

    # P0-4: dataset SHA-256 verification against actual bytes when
    # the file path is available; mismatch is refused.
    ds = spec["data_source"]
    claimed_hashes = ds.get("sha256") or {}
    if not isinstance(claimed_hashes, dict):
        print("Error: data_source.sha256 must be {filename: sha256}.")
        return 1
    declared_files = ds.get("files", [])
    if not isinstance(declared_files, list) or not all(
            isinstance(f, str) and f.strip() for f in declared_files):
        print("Error: data_source.files must be a list of "
              "non-empty path strings.")
        return 1
    for key in ("name", "url", "access", "licence", "version"):
        if key in ds and ds[key] is not None \
                and not isinstance(ds[key], str):
            print(f"Error: data_source.{key} must be a string.")
            return 1
    file_entries = [file_entry(f) for f in declared_files]
    hash_verification = []
    for name, digest in claimed_hashes.items():
        if not (isinstance(digest, str) and len(digest) == 64 and
                all(ch in "0123456789abcdef" for ch in digest.lower())):
            print(f"Error: data_source.sha256['{name}'] is not a "
                  "64-character SHA-256 hex digest.")
            return 1
        # Only files explicitly declared in data_source.files are
        # opened/hashed. A sha256 key naming some other path must
        # never become a filesystem hash oracle.
        if not isinstance(name, str) or not name.strip():
            print("Error: data_source.sha256 keys must be "
                  "non-empty strings.")
            return 1
        exact = [e for e in file_entries if e["path"] == name]
        # A bare basename claim may match one declared file with that
        # basename. A claim naming another directory (e.g.
        # /etc/data.csv) must never be verified against a declared
        # same-basename file elsewhere.
        is_bare_basename = Path(name).name == name
        by_name = [e for e in file_entries
                   if Path(e["path"]).name == name] \
            if is_bare_basename else []
        entry = exact[0] if exact else (by_name[0]
                                        if len(by_name) == 1 else None)
        if entry is None or not entry["exists"]:
            hash_verification.append(
                {"file": name, "status": "not declared in "
                 "data_source.files or not available — claimed hash "
                 "NOT verified; file was not opened"})
        elif entry["sha256"].lower() != digest.lower():
            print(f"Error: dataset SHA-256 mismatch for '{name}': "
                  f"claimed {digest}, actual file bytes hash to "
                  f"{entry['sha256']}. Refusing.")
            return 1
        else:
            hash_verification.append(
                {"file": name, "status": "verified against file bytes"})

    code_path = spec["code"].get("path", "")
    code_command = spec["code"].get("command", "")
    if not isinstance(code_path, str) \
            or not isinstance(code_command, str):
        print("Error: code.path and code.command must be strings.")
        return 1
    record = {
        "id": spec["id"],
        "record_type": record_type,
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
        "problem": spec["problem"],
        "hypothesis": spec["hypothesis"],
        "test_date": spec["test_date"],
        "data_source": {
            "name": spec["data_source"].get("name", ""),
            "url": spec["data_source"].get("url", ""),
            "access": spec["data_source"].get("access", ""),
            "licence": spec["data_source"].get("licence", ""),
            "version": spec["data_source"].get("version", ""),
            "sha256": spec["data_source"].get("sha256", {}),
            "files": file_entries,
            "hash_verification": hash_verification,
        },
        "code": {
            "path": code_path,
            "command": code_command,
            "file": file_entry(code_path) if code_path else None,
            "python_version_recorded": platform.python_version(),
        },
        "locked_criteria": criteria,
        "verdict": verdict,
        "inconclusive_reason": inconclusive_reason,
        "result_summary": spec.get("result_summary", ""),
        "claims_not_made": spec.get("claims_not_made", []),
        "notes": spec.get("notes", ""),
        # Optional provenance blocks, preserved verbatim when supplied:
        # locked-plan fingerprint/date, experiment configuration and
        # citation evidence for the claim being tested.
        "plan_lock": plan_lock,
        "plan_lock_verification": plan_lock_verification,
        "experiment": spec.get("experiment", {}),
        "evidence": spec.get("evidence", {}),
        "hash_chain_version": 1,
    }
    # Hash chain: link to the previous record (or to the legacy
    # checkpoint / genesis for the first chained record).
    record["previous_record_hash"] = next_previous_hash(
        existing, existing_raw)
    record["record_hash"] = compute_record_hash(
        record, record["previous_record_hash"])

    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(strict_json_dumps(record, ensure_ascii=False) + "\n")
    print(f"Record added: {record['id']} — verdict {record['verdict']}")
    print(f"Hash chain: previous={record['previous_record_hash']} "
          f"record_hash={record['record_hash']}")
    if record["verdict"] == "FAIL":
        print("This failure will go into Failure Memory. The criteria will not be changed.")
    if record["verdict"] == "INCONCLUSIVE":
        print("Data gate not met — recorded as INCONCLUSIVE, not FAIL. "
              "It does not enter Failure Memory as a failure.")
    return 0


def cmd_list(args):
    records = load_log(Path(args.log))
    if not records:
        print("Test log is empty. Add a record with 'add' first.")
        return 0
    for r in records:
        print(f"{r['id']:36s} {r['test_date']}  {r['verdict']:14s}  "
              f"[{r.get('record_type', 'test')}] {r['problem']}")
    tests = [r for r in records if r.get("record_type", "test") == "test"]
    runs = [r for r in records if r.get("record_type") == "pipeline_run"]
    print(f"\nTotal {len(records)} records: {len(tests)} test "
          f"({sum(1 for r in tests if r['verdict'] == 'FAIL')} fail, "
          f"{sum(1 for r in tests if r['verdict'] == 'PASS')} pass, "
          f"{sum(1 for r in tests if r['verdict'] == 'INCONCLUSIVE')} "
          "inconclusive), "
          f"{len(runs)} pipeline run "
          f"({sum(1 for r in runs if r['verdict'] == 'COMPLETED')} completed, "
          f"{sum(1 for r in runs if r['verdict'] == 'STOPPED_EARLY')} "
          "stopped early).")
    return 0


def cmd_show(args):
    for r in load_log(Path(args.log)):
        if r["id"] == args.id:
            print(strict_json_dumps(r, ensure_ascii=False, indent=2))
            return 0
    print(f"No record found for id '{args.id}'.")
    return 1


def cmd_failure_memory(args):
    records = load_log(Path(args.log))
    # Only scientific test failures. A pipeline run stopping is not a failure.
    fails = [r for r in records if r["verdict"] == "FAIL"
             and r.get("record_type", "test") == "test"]
    prefix = Path(args.out)
    prefix.parent.mkdir(parents=True, exist_ok=True)

    payload = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "total_records": len(records),
        "failure_count": len(fails),
        "failures": fails,
        "note": ("Failure Memory: failed tests will always stay here. "
                 "Changing criteria after seeing the result is cheating; a new "
                 "hypothesis will be pre-registered separately and then tested."),
    }
    Path(str(prefix) + ".json").write_text(
        strict_json_dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = ["# Failure Memory", "",
             "Record of failed tests — so that the same mistake is not repeated.",
             "Changing criteria after seeing the result is cheating; a new hypothesis",
             "will be pre-registered separately and then tested.", "",
             f"Total records: {len(records)} | Failed: {len(fails)}", ""]
    for r in fails:
        lines += [f"## {r['id']} — {r['problem']}", "",
                  f"- **Test date:** {r['test_date']}",
                  f"- **Hypothesis:** {r['hypothesis']}",
                  f"- **Data source:** {r['data_source']['name']} "
                  f"({r['data_source']['url']})",
                  f"- **Code:** `{r['code']['path']}` — `{r['code']['command']}`",
                  "- **Locked criteria and result:**"]
        for c in r["locked_criteria"]:
            mark = ("PASS" if c["passed"] is True else
                    "FAIL" if c["passed"] is False else "INCONCLUSIVE")
            lines.append(f"  - {c['metric']}: result {c['result_value']} "
                         f"(required {c['operator']} {c['threshold']}) — {mark}")
        lines += [f"- **Verdict:** {r['verdict']}",
                  f"- **Summary:** {r['result_summary']}"]
        if r["claims_not_made"]:
            lines.append("- **Claims not made:** "
                         + "; ".join(r["claims_not_made"]))
        if r["notes"]:
            lines.append(f"- **Note:** {r['notes']}")
        lines.append("")
    Path(str(prefix) + ".md").write_text("\n".join(lines), encoding="utf-8")
    print(f"Failure Memory created: {prefix}.md and {prefix}.json "
          f"({len(fails)} failure records)")
    return 0


def cmd_verify(args):
    records, raw_lines = load_log_raw(Path(args.log))
    problems = 0
    chain_ok, chain_messages = verify_chain(records, raw_lines)
    for m in chain_messages:
        print(m)
    if not chain_ok:
        problems += 1
    for r in records:
        entries = list(r["data_source"].get("files", []))
        if r["code"].get("file"):
            entries.append(r["code"]["file"])
        for e in entries:
            if not e.get("exists"):
                print(f"{r['id']}: {e['path']} — was already missing at the time of recording")
                continue
            now = file_entry(e["path"])
            if not now["exists"]:
                print(f"{r['id']}: {e['path']} — NOW MISSING (it was present in the record)")
                problems += 1
            elif now["sha256"] != e["sha256"]:
                print(f"{r['id']}: {e['path']} — HASH CHANGED "
                      "(file changed after the record was made)")
                problems += 1
            else:
                print(f"{r['id']}: {e['path']} — hash unchanged, OK")
    if problems:
        print(f"\nDifferences found ({problems}) — this must be recorded honestly.")
        return 1
    print("\nAll file hashes match the records.")
    return 0


def main():
    ap = argparse.ArgumentParser(
        description="Reproducibility Engine (lightweight) — test log + Failure Memory")
    ap.add_argument("--log", default=str(DEFAULT_LOG),
                    help="Path to the test log JSONL")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("add", help="Add a new test record")
    p.add_argument("spec", help="Record spec JSON file (see examples/)")
    p.set_defaults(fn=cmd_add)

    p = sub.add_parser("list", help="List all records")
    p.set_defaults(fn=cmd_list)

    p = sub.add_parser("show", help="Show one record in full")
    p.add_argument("id")
    p.set_defaults(fn=cmd_show)

    p = sub.add_parser("recall", help="Show prior test records matching a "
                       "problem/hypothesis (check before locking a new test)")
    p.add_argument("text", nargs="+", help="Problem and/or hypothesis text")
    p.add_argument("--json", action="store_true", help="Machine-readable output")
    p.set_defaults(fn=cmd_recall)

    p = sub.add_parser("failure-memory", help="Build the failed-records report")
    p.add_argument("--out", default=str(DEFAULT_FM_PREFIX),
                   help="Output prefix (.md and .json will be created)")
    p.set_defaults(fn=cmd_failure_memory)

    p = sub.add_parser("verify", help="Check the hashes of code/data files "
                       "and the record hash chain")
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser("verify-chain", help="Check only the record hash "
                       "chain (tamper evidence)")
    p.set_defaults(fn=cmd_verify_chain)

    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
