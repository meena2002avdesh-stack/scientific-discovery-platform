# Two-Computer Synchronization Procedure — 28 December 2026

Purpose: the same platform code, records and verification results on both
computers. File copying alone is not synchronization proof. Integrity,
hash verification and identical verification outputs are required.

## Golden rules

1. Back up the destination project before copying anything.
2. Extract every package into a new, separate folder first.
3. Verify `MANIFEST_SHA256.txt` before copying. If any hash differs,
   stop. Do not overwrite anything.
4. Never overwrite a destination test log or Failure Memory that has
   more records, a different record ID, or a newer valid record than
   the package. Stop and report the mismatch.
5. History is append-only. Never edit, delete or rewrite old records
   to make two computers agree.
6. The register, database and dashboard history are not changed by a
   record synchronization unless a separate approved step says so.
7. No dummy or test record may be added to the official log merely to
   start the hash chain. The first chained record must be a real,
   valid record.

## Current agreed state (28 December 2026)

- Test log: 11 records.
- Failure Memory: total 11, failures 2.
- FAIL IDs: `space-debris-dryrun-2026-12-23` and
  `semiconductor-secom-502525-2026-12-28`.
- Hash chain: implemented and temporary-copy tested, but the official
  log is still legacy-only. `verify-chain` must honestly say the chain
  has not started yet, with 11 legacy records.
- The dashboard reads `failure_memory.json` and `test_log.jsonl` next
  to `app.py` first. On the laptop that is
  `ScientificDiscoveryPlatform\output`. Therefore those two current
  files must be copied there; an old same-folder copy would otherwise
  hide the newer engine-output records and show only 1 FAIL.
- The reproducibility engine reads its own copies under
  `ScientificDiscoveryPlatform\engines\reproducibility\output`.
  Both locations must hold byte-identical current files.

## Synchronization steps

### 1. Back up

Copy the whole `ScientificDiscoveryPlatform` folder, or at minimum
`output\app.py`, `output\failure_memory.json`, `output\test_log.jsonl`
and `engines\reproducibility\output\`, to a dated backup folder.
Confirm the backup exists before continuing.

### 2. Extract separately and verify the manifest

Extract the zip into a new folder, for example
`Downloads\final_user_friendly_laptop_dec28_sync`. Do not extract over
the project. In that folder's PowerShell terminal, verify every file
listed in `MANIFEST_SHA256.txt` with `Get-FileHash -Algorithm SHA256`
and compare with the manifest line. Every line must match. Any
mismatch: stop, do not copy, report the file name and both hashes.

### 3. Check the destination before overwriting

Run the existing laptop commands first if the engine is present:

```powershell
cd $HOME\Downloads\ScientificDiscoveryPlatform
python engines\reproducibility\reproducibility.py list
python engines\reproducibility\reproducibility.py verify-chain
```

If the laptop shows more than 11 records, an unknown record ID, or a
valid record that the package does not contain, stop. That laptop copy
may be newer; overwriting would lose history. Report both record
counts and IDs before any copy.

### 4. Copy only the agreed files

From the extracted package folder:

```powershell
Copy-Item app.py, domain_mapping.json, failure_memory.json, failure_memory.md, test_log.jsonl ..\ScientificDiscoveryPlatform\output\ -Force
New-Item -ItemType Directory -Force ..\ScientificDiscoveryPlatform\engines\reproducibility\output | Out-Null
Copy-Item engines\reproducibility\reproducibility.py ..\ScientificDiscoveryPlatform\engines\reproducibility\ -Force
Copy-Item engines\reproducibility\output\failure_memory.json, engines\reproducibility\output\failure_memory.md, engines\reproducibility\output\test_log.jsonl ..\ScientificDiscoveryPlatform\engines\reproducibility\output\ -Force
```

`upload_feature.py`, `workspace_feature.py`, `requirements.txt` and
`.streamlit` are included in the package only if missing on the laptop.

### 5. Verify hashes after copying

Hash the copied destination files and compare them with
`MANIFEST_SHA256.txt`. In particular, these pairs must be identical:

- `output\failure_memory.json` and
  `engines\reproducibility\output\failure_memory.json`
- `output\test_log.jsonl` and
  `engines\reproducibility\output\test_log.jsonl`

### 6. Verify behaviour, in this order

From `ScientificDiscoveryPlatform`:

```powershell
python engines\reproducibility\reproducibility.py verify-chain
python engines\reproducibility\reproducibility.py list
python engines\reproducibility\reproducibility.py recall "Semiconductor Manufacturing Defects and Yield Prediction On UCI SECOM, a model retrained with the validation period included beats the static model"
```

Expected:

1. `verify-chain`: hash chain not started yet, 11 legacy records.
2. `list`: total 11 records, 5 test (2 FAIL, 3 PASS), 6 pipeline runs.
3. `recall`: the SECOM FAIL first, with dataset version, three dataset
   hashes, 50/25/25 configuration and a WARNING.

Then run the dashboard from `output` with `streamlit run app.py` and
confirm Failure Memory shows total 11 and 2 FAIL, and a problem detail
shows `Mapping type: Nearest`, not the legacy Hindi word.

Save the three command outputs and the dashboard check. Synchronization
is PASS only when manifest hashes, destination hashes, record counts,
record IDs and all three command outputs match expectations.

## Mismatch handling

- Package hash mismatch: do not copy. Download or rebuild the package.
- Destination has extra/newer records: do not overwrite. Preserve both
  copies and decide which is authoritative from record IDs and hashes.
- Same count but different hash: do not overwrite. Compare record IDs
  line by line; history must not be rewritten to force agreement.
- Dashboard shows 1 FAIL while the engine shows 2: the dashboard is
  reading a stale same-folder copy in `output`. Re-check step 4 and
  the destination hashes; do not edit the records.
- Hash-chain limits remain: deleting the last record or rewriting the
  whole chain is not detected by the chain alone. Keep a separate
  trusted checkpoint/hash backup when the first real chained record is
  added.

## Future valid records

Add a new official record on one computer only, through the
reproducibility engine, after locked criteria and a real test. Then
synchronize the updated test log and Failure Memory to the other
computer with this same manifest, hash and verification procedure.
Never add the same record independently on both computers.
