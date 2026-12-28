# Unified AI Scientific Discovery Platform

**Live dashboard:** https://scientific-discovery-platform-dpw5qyqfbaqevgzcedvwbs.streamlit.app

One platform that helps you move from a scientific problem to a testable
idea, with evidence and honest confidence labels at every step:

**Problem → Evidence → Existing Technology → Research Gap → Hypothesis →
₹0 Test → Result recorded**

Every claim carries a confidence label — **Verified / Partial /
Hypothesis / Unverified** — and every recorded test result, PASS or FAIL,
stays visible in Failure Memory. Failed results are never hidden, and
test criteria are locked before a run.

## Who it is for

Students, researchers, engineers and organisations who want research
claims with sources and honest confidence labels, not unsupported
promises. The dashboard is read-only: it shows the evidence register,
recorded tests, opportunity proposals and confidence claims. It does not
give medical, safety or operational advice.

## Honest status (28 December 2026)

- 100 scientific problems screened across the original 25 domains, each
  with evidence, existing technology, limitations, a research gap, a
  hypothesis, a ₹0 test design and a 7-criteria score.
- Confidence is **Partial** for all 100 problems. Screening is not proof.
- First real-data pilot **PASS**: Semiconductor SECOM defect prediction,
  AUC 0.5150 → 0.6223 (margin +0.1073) against criteria locked in
  advance. A scarcity test also passed: AUC 0.5621 → 0.6280
  (margin +0.0660). SECOM is 2008 anonymised data, so modern-fab
  performance is unproven.
- One recorded **FAIL** remains visible: the Space Debris dry run
  (enrichment 1.65×, AUC 0.496). Weights were not changed after the
  result.
- 41 problem names are adopted final Platform Version 1 names, clearly
  labelled in the dashboard; they are not recovered original names.
- User proof is pending and business demand / willingness to pay is
  **Unverified**. A high score is a signal for attention, not proof of
  demand, income or a working solution. There is no guarantee of any
  discovery or business success.

## What is in this repository

| File | Purpose |
|---|---|
| `app.py` | Streamlit dashboard (6 screens, read-only) |
| `master_evidence_register.csv` | 100-problem evidence register |
| `domain_mapping.json` | Mapping to the original 25 domains |
| `failure_memory.json` | Recorded failures (never hidden) |
| `test_log.jsonl` | Append-only recorded test and pipeline results |
| `opportunities.json` | Opportunity Ranking proposals (Hypothesis) |
| `confidence_report_claims.json` / `confidence_report.json` | Confidence-labelled claims with reasons and sources |
| `requirements.txt` | Python dependency (Streamlit) |

Historical test records are append-only history and are never rewritten.
Where an early record was written in Hinglish, the dashboard shows an
English display translation and labels the section as historical.

## Run locally

```bash
pip install -r requirements.txt
streamlit run app.py
```

Keep the data files in the same folder as `app.py`. The dashboard only
reads data; it never modifies the register or the test log. If a data
file is missing, the affected screen says so honestly instead of
inventing data.

## Screens

1. **Home** — purpose, honest status, counts, top-scoring problems, and a
   guided demo path.
2. **Problems List** — search and filter all 100 problems.
3. **Problem Detail** — evidence, limitations, gap, hypothesis, ₹0 test,
   sources and the seven criteria for one problem.
4. **Failure Memory** — recorded FAIL and PASS tests with locked
   criteria, plus pipeline run records.
5. **Opportunity Ranking** — focus proposals, all labelled Hypothesis,
   with claim sources.
6. **Confidence Claims** — every claim with its label, reason and source.
