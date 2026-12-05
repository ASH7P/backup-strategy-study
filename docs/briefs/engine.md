# Engine session brief

You build the manifest/change-detection engine, the three backup policies and the
recovery engine. Read the root `CLAUDE.md`, this brief, handoff §10 (manifest schema and
copying contract) and §11 (layout). Read Phase 1 sections "Storage technology,
verification and fair comparison" and "Proposed experiment and research gap" for intent.

## Scope
- `engine/manifest.py` — scan a directory → manifest (handoff §10 schema)
- `engine/detect.py`   — compare two manifests → change classification
- `engine/backup.py`   — Full / Incremental / Differential backup
- `engine/recovery.py` — restore any generation into an empty directory
- `engine/tests/`      — fixture builder + tests
Branch: `engine/<topic>`. Not in scope: dataset generation, the experiment runner
(repetitions, cache drops, transitions), independent verification, optimization.

## Design decisions (agreed — do not change without asking)
1. **Data-agnostic.** The engine takes a source path and a state directory. It knows
   nothing about datasets, versions (V0–V3), sizes or ground-truth logs.
2. **Single live directory.** The engine always scans `work/live/<dataset>/`. The runner
   (not the engine) advances it between backups with
   `rsync -a --delete --checksum datasets/<d>/Vk/ work/live/<d>/`, untimed, followed by a
   cache drop. For your own tests you may emulate this step in a test helper.
3. **Independent detection.** Compare the new scan with a reference manifest:
   Incremental → last backup's manifest; Differential → gen-0 full manifest;
   Full → no comparison. Never read `generation_metadata/**/changes/*.json` or
   `expected_changes.json` to decide what changed — tests compare against them afterwards.
4. **SHA-256 detection.** The manifest needs sha256 for every regular file; renames are
   matched by a unique unchanged hash (duplicate hashes → delete + add). Types: file,
   directory (including empty), symlink. Never follow symlinks; record targets. Track
   mode and mtime_ns. Refuse unsupported types (sockets, devices, FIFOs) with a clear error.
5. **Copy rule.** Copy a path if its type, content, mode, mtime_ns or symlink target
   differs from the reference; a missing path becomes a deletion record. "rename" and
   "metadata_only" are reported labels for validation only — they never become
   pointer/move records (that would be deduplication, which is out of scope).
6. **Copy engine.** Identical for all policies: `rsync -a --whole-file --files-from=LIST`.
   With `--files-from`, `-a` does NOT recurse: list directories explicitly (needed for
   empty dirs and their modes). No compression, no dedup, no hard-linked fulls.
7. **Restore.** Into an empty directory only. Replay in order — Full: gen k;
   Incremental: gen 0, inc 1..k; Differential: gen 0, diff k. Apply each generation's
   deletions: files/symlinks first, then directories deepest-first. Final pass resets
   directory mtimes from the target generation's manifest.
8. **Verification is not the engine's job** and must not depend on its manifests:
   restored trees are compared against frozen `datasets/<d>/Vk/` by an independent
   verifier. Your tests may hash both trees directly.
9. **Timing.** Each call returns `scan_seconds` and `transfer_seconds` separately
   (`time.perf_counter`). Repetitions and cache drops belong to the runner.

## Layout (under DATA_ROOT, outside dataset roots)
```
work/live/<dataset>/                                 # the scanned directory
work/state/<strategy>/<dataset>/                     # engine state (last manifest etc.)
work/manifests/<strategy>/<dataset>/gen<k>.json
work/repo/<strategy>/<dataset>/gen<k>/data/          # copied payload
work/repo/<strategy>/<dataset>/gen<k>/meta.json
work/restore/<strategy>/<dataset>/gen<k>/            # one active target at a time
```
`meta.json`: strategy, gen, base_gen, parent_gen, reference_manifest, copied paths,
deletions [{path, type}], detection summary (added / modified / renamed / metadata_only /
deleted), scan_seconds, transfer_seconds, bytes_copied, file_count_copied.

Proposed `results.csv` columns (owned by the future runner; confirm before relying on it):
dataset, branch, strategy, gen, rep, op (backup|restore), scan_seconds, transfer_seconds,
total_seconds, bytes_copied, repo_bytes_cumulative, chain_depth, verify_pass, notes

## CLI
```
python3 -m engine.backup   --strategy {full,incremental,differential} --source DIR --repo DIR --state DIR --gen K
python3 -m engine.recovery --strategy {full,incremental,differential} --repo DIR --gen K --target EMPTY_DIR
```
Exit 0 on success; print one JSON stats object to stdout. Refuse a non-empty target.
Do not overwrite an existing generation silently.

## Testing
1. **Own 4-version fixture** (start here — no dependency on the generator):
   `engine/tests/make_fixture.py` builds ~20 files on the VM (generated, not committed)
   with: nested dirs, a name with spaces, an empty file, an empty dir, a symlink,
   modification of the same file in two versions, deletion of a whole subtree, a rename,
   re-creation of a previously deleted path, a same-size modification, a
   permission-only change. All 12 checks must pass: 3 strategies × gens 0–3, restore then
   hash-compare against the fixture version.
2. **Data team fixture** when available:
   `/home/azureuser/backup-study/integration_fixtures/manifest_change_detection_edge_cases/`
   — `detect.py` on V0→V1 must match `expected_changes.json`
   (schema in `scripts/FIXTURE_SCHEMA.md`).
3. Then one real run on `document_heavy` (heavy job: lock + tmux + disk check) before
   anything larger.

Build order: manifest → detect → full backup + restore → incremental → differential → tests.
