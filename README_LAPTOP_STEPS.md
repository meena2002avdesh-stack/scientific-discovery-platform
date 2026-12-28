# Scientific Discovery Platform — Laptop Steps (28 December 2026)

Purpose: Problem -> Evidence -> Existing Technology -> Research Gap ->
Hypothesis -> Test -> Result recorded. This is not a student revision app.

## What changed in this package
1. Problem detail now displays "Mapping type: Nearest" in English.
   The stored domain-mapping record is unchanged; this is display only.
2. Current Failure Memory (total 11, FAIL 2) and test log (11 records)
   are included for synchronization. The dashboard reads the copies
   next to app.py first, so they must be copied into
   ScientificDiscoveryPlatform\output, not only into the engine folder.
3. SYNC_PROCEDURE_DEC28.md gives the full two-computer procedure:
   backup, separate extract, manifest hash verify, mismatch = stop and
   do not overwrite, then verify-chain / list / recall.

## Install / synchronize
1. Back up the whole ScientificDiscoveryPlatform folder first.
2. Extract this zip into a NEW folder. Do not extract over the project.
3. Verify every MANIFEST_SHA256.txt line with Get-FileHash.
   Any mismatch: stop, do not copy anything.
4. If the laptop already has more than 11 records or an unknown record
   ID, stop. Do not overwrite newer history.
5. From the extracted folder in PowerShell:
   Copy-Item app.py, domain_mapping.json, failure_memory.json, failure_memory.md, test_log.jsonl ..\ScientificDiscoveryPlatform\output\ -Force
   New-Item -ItemType Directory -Force ..\ScientificDiscoveryPlatform\engines\reproducibility\output | Out-Null
   Copy-Item engines\reproducibility\reproducibility.py ..\ScientificDiscoveryPlatform\engines\reproducibility\ -Force
   Copy-Item engines\reproducibility\output\failure_memory.json, engines\reproducibility\output\failure_memory.md, engines\reproducibility\output\test_log.jsonl ..\ScientificDiscoveryPlatform\engines\reproducibility\output\ -Force
   upload_feature.py, workspace_feature.py, requirements.txt and
   .streamlit are included only if missing on the laptop.
6. Hash the copied files and compare with MANIFEST_SHA256.txt.

## Verify (save all outputs)
From ScientificDiscoveryPlatform:
   python engines\reproducibility\reproducibility.py verify-chain
   python engines\reproducibility\reproducibility.py list
   python engines\reproducibility\reproducibility.py recall "Semiconductor Manufacturing Defects and Yield Prediction On UCI SECOM, a model retrained with the validation period included beats the static model"
Expected: chain not started yet with 11 legacy records; total 11
records with 2 FAIL; SECOM FAIL first with dataset version, three
hashes, 50/25/25 configuration and WARNING.
Then in output run: streamlit run app.py
Confirm Failure Memory total 11 / FAIL 2, search
"climat changing problam for farmer", open detail and confirm
"Mapping type: Nearest". Upload sample_evidence.txt (maximum 100 MB).

## Honest limits
- No register, database or history record was changed by this package.
- Hash chain is implemented but not started in the official log.
- Workspace is local only. Evidence lines are Partial. No OCR yet.
- GitHub/Streamlit deployment is NOT done; approval is still needed.
