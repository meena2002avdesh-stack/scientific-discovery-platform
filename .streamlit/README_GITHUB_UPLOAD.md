# ProblemVerdict — Live Deploy Package (GitHub / Streamlit Cloud Upload Steps)

Tagline: Problem → Evidence → Hypothesis → Test

Prepared 28 December 2026; renamed to ProblemVerdict 29 December 2026. **Not deployed yet.** Upload only after
Avdesh's explicit approval.

## What is in this package (flat layout, repository root)

All files sit beside `app.py`, which is how the app resolves its data
paths on Streamlit Cloud (`_resolve_path` checks the same folder first):

- `app.py`, `upload_feature.py`, `workspace_feature.py` — the platform
- `requirements.txt` — streamlit, pypdf
- `.streamlit/config.toml` — `maxUploadSize = 200`, `maxMessageSize = 250` (200 MB upload limit, owner decision 29 Dec 2026)
- `master_evidence_register.csv` — 100 problems, all Partial
- `domain_mapping.json` — original 25 domains mapping
- `failure_memory.json` / `failure_memory.md` — 11 records, 2 FAIL
- `test_log.jsonl` — 11 recorded runs (append-only history, do not edit)
- `opportunities.json` — Opportunity Ranking screen data
- `confidence_report.json`, `confidence_report_claims.json` — Confidence
  Claims screen data
- `MANIFEST_SHA256.txt` — hash of every file above; verify before upload

## Upload steps (GitHub web, no command line needed)

1. Back up the current repository state first (download the repo ZIP
   from GitHub: Code → Download ZIP). Keep it safe.
2. Verify this package: extract it in a separate folder and check
   `MANIFEST_SHA256.txt` hashes match. On mismatch, stop — do not upload.
3. Open the repository `scientific-discovery-platform` on GitHub.
4. Add file → Upload files. Drag in every file from this package,
   including the `.streamlit` folder. GitHub will show which files
   replace existing ones — that is expected for `app.py` and the data
   files; nothing should be deleted.
5. Commit with a clear message, e.g.
   `Live update Dec 28: upload, relative search, workspace, 2 FAIL memory`.
6. Streamlit Cloud redeploys automatically from the repository.
   Wait for the deploy to finish, then open the live URL and verify:
   Home search "climat changing problam for farmer" returns the farmers
   climate problem; Path B upload accepts a small file; Failure Memory
   shows 2 FAIL; Problems List shows 100.
7. If anything is wrong, restore from the backup ZIP (step 1) and
   report the exact error. Do not edit data files on GitHub by hand.

## Honest limits on Streamlit Cloud

- **My Workspace is local-only and ephemeral on Cloud.** It writes to
  the server's temporary disk; saved notes/tests can disappear when the
  app restarts, and there is no account or password. It is a personal
  scratch space, not cloud storage. The same applies to the uploads log.
- Upload limit is 200 MB per file (`.streamlit/config.toml` plus the
  check inside `upload_feature.py`).
- The register, Failure Memory, and test log are read-only in the app;
  new real test records are added through the controlled sync procedure,
  never by editing files on the live site.
- Confidence labels stay honest: register Partial, opportunity ranking
  Hypothesis, willingness to pay Unverified.

## Autonomous workflow (28 December 2026, evening)
New file `autonomous_workflow.py` must be uploaded beside `app.py`,
with `sample_trd_breakdown.csv` and `sample_secom_like.csv`
(synthetic samples for checking). After redeploy, verify: upload
`sample_trd_breakdown.csv` in Path B and confirm the autonomous
section shows patterns, locked criteria fingerprint, recall check
and a PASS/FAIL/INCONCLUSIVE verdict. This package is prepared only;
deployment still needs Avdesh's explicit approval.

## Cloud account / Supabase (28 December 2026, night)
New files beside app.py: `cloud_workspace.py`, `supabase_schema.sql`.
My Workspace gains an OPTIONAL sign-in section; local workspace is
unchanged. Before/after upload, the owner must: (1) run
supabase_schema.sql in Supabase Dashboard -> SQL Editor, (2) add
SUPABASE_URL and SUPABASE_ANON_KEY in Streamlit Cloud -> app Settings ->
Secrets (never in GitHub or chat; never the service_role key or database
password). Without Secrets the app honestly shows local workspace only.
Deployment still needs Avdesh's explicit approval.


## Large upload stuck on Wi-Fi (29 Dec 2026)
Our 73.1 MB PPTX did not finish uploading on the live site in 14 minutes, even on Wi-Fi. GitHub web upload selected 21 files while this package has 22: the hidden `.streamlit` folder is easily missed in the file picker, so the live widget still showed the 200 MB default instead of our 100 MB config. Create it manually on GitHub if needed: Add file -> Create new file -> name `.streamlit/config.toml` -> paste `[server]` then `maxUploadSize = 100` and `maxMessageSize = 200` -> Commit. That fixes the displayed limit, not large-file transfer reliability. Guidance: under 20 MB usually works, 20-50 MB slow, over 50 MB may stick; compress pictures, export PDF, split the file, or use the in-app text-only search. Robust large-file route is direct-to-Supabase-Storage upload (design in LARGE_UPLOAD_WIFI_INVESTIGATION_DEC29.md), not yet built.
