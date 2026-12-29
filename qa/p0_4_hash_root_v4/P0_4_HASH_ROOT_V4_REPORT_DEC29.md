# P0-4 v4 — Hash-Root Hardening Report (29 Dec 2026)

Isolated copy `p0_4_work_v4_dec29/` only, from v3. Original project,
database, historical logs, `experiment_runner.py` and hash chain
untouched. No integration, commit, merge or deployment. Previous
ZIPs verified unchanged: v1 `fd9241c6…dc15b`, v2 `9f45a23a…2754`,
adversarial `4ca09600…5660`, v3 `09073f02…0e01`. Protected records
unchanged: register `7cc030cc…bad1` (100 Partial), test log
`3ef62e24…d663` (11 records, 2 FAIL), Failure Memory `18ebf9cf…33c0`.

## Change (smallest safe fix, reproducibility.py only)
`approved_hash_root()` hardened; containment/symlink logic unchanged:
1. Filesystem/drive roots rejected: `/` via anchor check, Windows
   `C:\`, `C:/`, `c:` via drive-root pattern (also on Linux).
2. Home directory and every broader parent of home rejected.
3. Configured `SDP_HASH_ROOT` must be an absolute, existing
   directory; nonexistent paths and files rejected.
4. Relative, `~`, and drive-relative (`C:foo`) paths rejected.
5. Multi-user mode: `SDP_HASH_ROOT` may be set only when
   `PV_LOCAL_MODE=1` (single-user operator machine). Otherwise
   (unset/`0`/anything else) setting it raises ValueError, so
   environment configuration can never broaden the root beyond the
   default project root in public/multi-user deployment.
6. Symlink resolution and resolved-path containment preserved
   exactly as v3 (`candidate.resolve()` + root-parents check).

Empty/unset `SDP_HASH_ROOT` still uses the default project root.
All rejections are controlled ValueError, never a crash or silent
acceptance.

## Test results (Linux, run separately)
- Existing v3 suite, unchanged, run with `PV_LOCAL_MODE=1`
  (operator local mode, as those tests declare tmp-dir roots):
  **87 passed, 0 failed**.
- New v4 regression suite `tests/test_hash_root_v4.py`:
  **27 passed, 0 failed** — drive/filesystem roots (5), home and
  home-parent (2), nonexistent/file-as-root/valid root (3),
  relative/ambiguous paths (6), empty/unset default (2),
  multi-user env rejection (5), symlink escape, inside-root hash,
  traversal, symlinked root (4).
- `py_compile` clean on both engines and new tests.

## Windows test plan — UNTESTED
Not executed (no Windows machine here). On Windows verify:
`SDP_HASH_ROOT=C:\` and `D:\` rejected in local mode; `C:foo`
drive-relative rejected; home `C:\Users\<user>` and `C:\Users`
rejected; valid `C:\Users\<user>\project` accepted in local mode;
multi-user mode (PV_LOCAL_MODE unset) rejects any SDP_HASH_ROOT;
junction/symlink escaping the root not followed; UNC root
`\\server\share` behaviour checked and rejected if broad.
Classification: Windows behaviour **UNTESTED**; Linux behaviour
**VERIFIED** by the suites above.

## Limitations
- PARTIAL: in local mode an operator can still approve any
  non-home existing directory (e.g. `/tmp` or another project);
  that is the intended operator choice, bounded by rules 1-4.
- PARTIAL: `PV_LOCAL_MODE` is an operator setting; if a public
  deployment wrongly sets it to `1`, rule 5 does not protect it.
  Deployment must never set PV_LOCAL_MODE or SDP_HASH_ROOT.
- UNTESTED: Windows paths/junctions, live Supabase/UI.

Owner review only; not approval for integration.
