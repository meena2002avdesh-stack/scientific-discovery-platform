"""P0-4 v3 regression + fresh adversarial tests (isolated copy only).

Covers the 9 findings from the second adversarial QA, including the
two owner policies: identity-free counts/status lists cannot prove
independent sources, and file hashing is restricted to an approved
root (SDP_HASH_ROOT env, else the isolated project root)."""
import hashlib
import importlib.util
import json
import math
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


repro = load("repro_p04v3", "engines/reproducibility/reproducibility.py")
conf = load("conf_p04v3", "engines/confidence_engine/confidence_engine.py")

PASS_CRIT = {"metric": "m", "operator": ">=", "threshold": 0.05,
             "result_value": 0.1, "passed": True}
FAIL_CRIT = {"metric": "a", "operator": ">=", "threshold": 1,
             "result_value": 0, "passed": False}
NULL_CRIT = {"metric": "b", "operator": ">=", "threshold": 1,
             "result_value": None, "passed": None}


def make_spec(tmp_path, criteria=None, raw=None, **over):
    spec = {"id": over.pop("id", "v3-1"), "problem": "P",
            "hypothesis": "H", "test_date": "2026-12-29",
            "data_source": {"name": "d", "files": [], "sha256": {}},
            "code": {"path": "", "command": "x"},
            "locked_criteria": criteria if criteria is not None
            else [dict(PASS_CRIT)]}
    spec.update(over)
    p = tmp_path / "spec.json"
    p.write_text(raw if raw is not None else json.dumps(spec),
                 encoding="utf-8")
    return p


def add(tmp_path, p):
    log = tmp_path / "log.jsonl"
    rc = repro.cmd_add(SimpleNamespace(spec=str(p), log=str(log)))
    recs = [json.loads(x) for x in log.read_text().splitlines()] \
        if log.exists() else []
    return rc, recs


def strong(**over):
    item = {"claim": "c", "source_type": "public_evidence",
            "source_present": True, "citation_status": "verified",
            "citations": [{"status": "verified", "doi": "10.1/a"},
                          {"status": "verified", "doi": "10.1/b"}],
            "independent_sources": 2, "data_type": "real",
            "test_status": "passed", "reproduced": True,
            "conflicts": False}
    item.update(over)
    return item


def label(**over):
    return conf.assess_claim(strong(**over))["label"]


# 1. Known FAIL never hidden ------------------------------------------
def test_fail_plus_null_plus_reason_is_fail():
    assert repro.verdict_of([FAIL_CRIT, NULL_CRIT], "test", "gate") == "FAIL"


def test_fail_plus_null_no_reason_is_fail():
    assert repro.verdict_of([NULL_CRIT, FAIL_CRIT], "test", "") == "FAIL"


def test_pipeline_fail_plus_null_stopped_early():
    assert repro.verdict_of([FAIL_CRIT, NULL_CRIT],
                            "pipeline_run", "gate") == "STOPPED_EARLY"


def test_pipeline_pass_plus_null_refused():
    with pytest.raises(ValueError):
        repro.verdict_of([PASS_CRIT, NULL_CRIT], "pipeline_run", "gate")


def test_cmd_add_fail_plus_null_recorded_as_fail(tmp_path):
    rc, recs = add(tmp_path, make_spec(
        tmp_path, [dict(FAIL_CRIT), dict(NULL_CRIT)],
        inconclusive_reason="second gate not met"))
    assert rc == 0 and recs[0]["verdict"] == "FAIL"


def test_cmd_add_claimed_inconclusive_hiding_fail_refused(tmp_path):
    rc, recs = add(tmp_path, make_spec(
        tmp_path, [dict(FAIL_CRIT), dict(NULL_CRIT)],
        inconclusive_reason="gate", verdict="INCONCLUSIVE"))
    assert rc == 1 and recs == []


# 2. Conflicting citation statuses ------------------------------------
@pytest.mark.parametrize("entries", [
    [{"status": "verified", "doi": "10.1/a"},
     {"status": "mismatch", "doi": "10.1/a"}],
    [{"status": "mismatch", "doi": "10.1/a"},
     {"status": "verified", "doi": "10.1/a"},
     {"status": "verified", "doi": "10.1/b"}],
    [{"status": "verified", "doi": "10.1/a"},
     {"status": "unverified", "doi": "https://doi.org/10.1/A"}],
    [{"status": "verified", "title": "One Paper"},
     {"status": "not_found", "title": "one  paper!"}],
    [{"status": "verified", "doi": "10.1/a"},
     {"status": "none", "doi": "10.1/a"}],
])
def test_conflicting_same_source_unverified(entries):
    assert label(citations=entries) == "Unverified"


# 3. Overflow / duplicate keys / strict serialization ------------------
@pytest.mark.parametrize("raw", ['{"x":1e999}', '{"x":-1e999}',
                                 '{"x":NaN}', '{"x":Infinity}',
                                 '{"a":1,"a":2}',
                                 '{"a":{"b":1,"b":2}}'])
def test_strict_json_rejects(raw):
    for mod in (repro, conf):
        with pytest.raises(ValueError):
            mod.strict_json_loads(raw)


def test_strict_dumps_never_emits_infinity():
    for mod in (repro, conf):
        with pytest.raises(ValueError):
            mod.strict_json_dumps({"x": math.inf})
        with pytest.raises(ValueError):
            mod.strict_json_dumps({"x": math.nan})


def test_overflow_in_evidence_refused_no_log_poison(tmp_path):
    raw = json.dumps({"id": "x", "problem": "P", "hypothesis": "H",
                      "test_date": "2026-12-29",
                      "data_source": {"name": "d", "files": [],
                                      "sha256": {}},
                      "code": {"path": "", "command": "x"},
                      "locked_criteria": [dict(PASS_CRIT)],
                      "evidence": {"score": 0.1}}).replace(
                          '"score": 0.1', '"score": 1e999')
    rc, recs = add(tmp_path, make_spec(tmp_path, raw=raw))
    assert rc == 1 and recs == []


# 4. Malformed citation representations --------------------------------
@pytest.mark.parametrize("over", [
    {"citation_statuses": ["verified", ""]},
    {"citation_statuses": ["verified", None]},
    {"citation_statuses": "verified"},
    {"citations": {"status": "verified"}},
    {"citations": [{}]},
    {"citations": [{"doi": "10.1/a"}]},
    {"citations": [{"status": "", "doi": "10.1/a"}]},
    {"citations": [123]},
    {"citation_counts": [("verified", 2)]},
    {"citation_counts": {"verified": True}},
    {"citation_counts": {"verified": 2.0}},
    {"citation_counts": {"verified": 0}},
    {"citation_counts": {"verified": -2}},
    {"citation_counts": {"mystery": 0}},
    {"citation_status": ""},
    {"citation_status": 123},
])
def test_malformed_citation_representation_unverified(over):
    assert label(**over) == "Unverified"


# 5. Identity normalization / dedupe -----------------------------------
@pytest.mark.parametrize("entries", [
    [{"status": "verified", "doi": "10.1/A"},
     {"status": "verified", "doi": "https://doi.org/10.1/a"}],
    [{"status": "verified", "doi": "doi:10.1/a."},
     {"status": "verified", "doi": "10.1/a"}],
    [{"status": "verified", "title": "A  Paper!"},
     {"status": "verified", "title": "a paper"}],
    [{"status": "verified", "id": "X-1"},
     {"status": "verified", "source": "x 1"}],
    [{"status": "verified", "doi": "10.1/a", "title": "One"},
     {"status": "verified", "doi": "10.1/b", "title": "One"}],
    [{"status": "verified", "doi": "10.1/a", "title": "One"},
     {"status": "verified", "title": "One"}],
])
def test_same_source_variants_not_two_sources(entries):
    assert label(citations=entries) != "Verified"


def test_two_distinct_identifiable_sources_verified():
    assert label() == "Verified"


# 6. Owner policy: identity-free evidence cannot prove sources ---------
def test_counts_alone_not_verified():
    assert label(citations=[], citation_counts={"verified": 5},
                 independent_sources=5) != "Verified"


def test_bare_status_list_not_verified():
    assert label(citations=[],
                 citation_statuses=["verified", "verified"]) != "Verified"


def test_identity_free_entries_not_verified():
    assert label(citations=[{"status": "verified"},
                            {"status": "verified"}]) != "Verified"


def test_one_identifiable_plus_counts_not_verified():
    assert label(citations=[{"status": "verified", "doi": "10.1/a"}],
                 citation_counts={"verified": 9},
                 independent_sources=9) != "Verified"


# 7. Owner policy: approved hash root ----------------------------------
def test_declared_file_inside_approved_root_verified(tmp_path, monkeypatch):
    monkeypatch.setenv("SDP_HASH_ROOT", str(tmp_path))
    data = tmp_path / "data.csv"
    data.write_text("a,b\n", encoding="utf-8")
    digest = hashlib.sha256(data.read_bytes()).hexdigest()
    rc, recs = add(tmp_path, make_spec(tmp_path, data_source={
        "name": "d", "files": [str(data)], "sha256": {"data.csv": digest}}))
    assert rc == 0
    assert recs[0]["data_source"]["hash_verification"][0]["status"] \
        == "verified against file bytes"


def test_absolute_outside_root_not_opened(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setenv("SDP_HASH_ROOT", str(root))
    secret = tmp_path / "secret.txt"
    secret.write_text("s", encoding="utf-8")
    rc, recs = add(tmp_path, make_spec(tmp_path, data_source={
        "name": "d", "files": [str(secret)], "sha256": {}}))
    assert rc == 0
    entry = recs[0]["data_source"]["files"][0]
    assert entry["sha256"] is None and entry["exists"] is False


def test_symlink_escape_not_followed(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setenv("SDP_HASH_ROOT", str(root))
    secret = tmp_path / "secret.txt"
    secret.write_text("s", encoding="utf-8")
    link = root / "link.txt"
    try:
        link.symlink_to(secret)
    except OSError:
        pytest.skip("symlink unavailable")
    rc, recs = add(tmp_path, make_spec(tmp_path, data_source={
        "name": "d", "files": [str(link)], "sha256": {}}))
    assert rc == 0 and recs[0]["data_source"]["files"][0]["sha256"] is None


def test_traversal_and_code_path_outside_root_not_hashed(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setenv("SDP_HASH_ROOT", str(root))
    secret = tmp_path / "secret.txt"
    secret.write_text("s", encoding="utf-8")
    rc, recs = add(tmp_path, make_spec(
        tmp_path,
        data_source={"name": "d", "files": ["../secret.txt"],
                     "sha256": {}},
        code={"path": str(secret), "command": "x"}))
    assert rc == 0
    assert recs[0]["data_source"]["files"][0]["sha256"] is None
    assert recs[0]["code"]["file"]["sha256"] is None


def test_basename_claim_other_directory_not_verified(tmp_path, monkeypatch):
    monkeypatch.setenv("SDP_HASH_ROOT", str(tmp_path))
    data = tmp_path / "data.csv"
    data.write_text("a", encoding="utf-8")
    digest = hashlib.sha256(b"a").hexdigest()
    rc, recs = add(tmp_path, make_spec(tmp_path, data_source={
        "name": "d", "files": [str(data)],
        "sha256": {"/etc/data.csv": digest}}))
    assert rc == 0
    assert "NOT verified" in \
        recs[0]["data_source"]["hash_verification"][0]["status"]


# 8. Malformed inputs: controlled errors --------------------------------
@pytest.mark.parametrize("bad", [10 ** 400, -(10 ** 400), "0.1", True,
                                 [], {}, math.nan, math.inf])
def test_malformed_result_clean_valueerror(bad):
    with pytest.raises(ValueError):
        repro.evaluate_criterion(dict(PASS_CRIT, result_value=bad))


@pytest.mark.parametrize("op", [[">="], {"x": 1}, None, 5, ""])
def test_malformed_operator_clean_valueerror(op):
    with pytest.raises(ValueError):
        repro.evaluate_criterion(dict(PASS_CRIT, operator=op))


@pytest.mark.parametrize("over", [
    {"data_source": "x"},
    {"code": "x"},
    {"data_source": {"name": "d", "files": "abc", "sha256": {}}},
    {"data_source": {"name": "d", "files": [123], "sha256": {}}},
    {"plan_lock": "x"},
    {"plan_lock": {"plan_core": [], "fingerprint_sha256": "a" * 64}},
    {"plan_lock": {"plan_core": {"criteria": "x"},
                   "fingerprint_sha256": "a" * 64}},
    {"inconclusive_reason": 123},
    {"evidence": []},
])
def test_malformed_spec_clean_refusal(tmp_path, over):
    rc, recs = add(tmp_path, make_spec(tmp_path, **over))
    assert rc == 1 and recs == []


def test_nonstring_claim_clean_error():
    with pytest.raises(ValueError):
        conf.assess_claim(strong(claim=123))


def test_non_dict_claim_clean_error():
    with pytest.raises(ValueError):
        conf.assess_claim(["not", "a", "dict"])


# 9. Strict booleans -----------------------------------------------------
@pytest.mark.parametrize("over", [
    {"source_present": "false"}, {"source_present": "true"},
    {"source_present": 1}, {"reproduced": "false"},
    {"reproduced": "true"}, {"conflicts": "false"},
    {"conflicts": 0},
])
def test_non_bool_flags_never_verified(over):
    assert label(**over) == "Unverified"


def test_real_false_conflicts_still_verified():
    assert label(conflicts=False) == "Verified"


@pytest.mark.parametrize("n", ["2", True, 2.0, -1])
def test_independent_sources_strict_int(n):
    assert label(independent_sources=n) != "Verified"
