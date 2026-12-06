# Experiments session brief — verifier, runner, failure tests

You build the independent verifier, the timed experiment runner and the failure tests, and
you operate the timed runs on the VM. Read first: `CLAUDE.md`, `docs/decisions.md`
(all of it), `docs/briefs/planning.md` (engine interface and observed costs),
`docs/briefs/engine.md`, Phase 1 sections "Storage technology, verification and fair
comparison", "Recovery chain and integrity testing" and "Repeatable experimentation".

## Scope
- `verify/`  — independent tree comparison (restored tree vs frozen snapshot)
- `runner/`  — timed experiment loop, results files, failure tests, environment record
- tests for both under `verify/tests/` and `runner/tests/`
Branch: `exp/<topic>`. Writes on the VM: `work/` (live, repo, state, manifests, restore,
failure) and `results/`. Not in scope: changing `engine/`, `scripts/`, datasets, or analysis.
If the engine misbehaves, stop and report; do not patch it.

## 1. Verifier (`verify/`)
`python3 -m verify --restored DIR --expected DIR [--json OUT]` → exit 0 if identical, 1 if not.
- Must not import `engine` or read anything under `work/manifests`, `work/state` or
  `generation_metadata`. Its own walker (`os.lstat`, `os.readlink`, `hashlib.sha256`,
  streamed), never following symlinks.
- Compares, for every entry including the root `"."`: presence, type, SHA-256 (files),
  mode bits, mtime_ns (files, directories, root, symlinks), symlink target.
- Output JSON: `pass`, `entries_expected`, `entries_restored`, counts per failure class
  (`missing`, `unexpected`, `type`, `content`, `mode`, `mtime`, `target`), up to 20 example
  paths per class, `seconds` (verification time, never part of T_r).
- Tests: build small trees and confirm each failure class is caught, and that two identical
  trees pass; confirm it agrees with `engine/tests/dataset_check.py` on one real restore.

## 2. Timed runner (`runner/`)
`python3 -m runner run --config runner/experiment.yaml` (heavy job: lock + tmux + disk check).

Agreed parameters (decisions.md, 2026-12-06):
- **5 repetitions** per dataset; **all three strategies' repositories exist together** for the
  dataset in progress, and each repetition runs the strategies in a **seeded random order**
  (seed from `(42, dataset, rep)`, recorded in every row).
- **Every restore of gens 0–3 is timed and every restore is verified** (verification untimed).
- Datasets in a fixed order: django_6_1_4, spring_boot_4_2_0, document_heavy, mixed,
  small_files; then the concentration runs.

Loop per dataset and repetition:
1. Delete this dataset's previous `work/{repo,state,manifests}/<S>/<d>` for all S
   (runner-owned cleanup, logged). Disk check; abort if < 5 GB would remain.
2. For k = 0..3: advance the live directory to `datasets/<d>/Vk/` with
   `rsync -a --delete --checksum` (untimed; record its seconds as `live_advance_seconds`);
   in repetition 1 also run the verifier on live vs Vk and abort on failure. Then, for each
   strategy in this repetition's order: `sudo /usr/local/bin/drop_caches.sh`, run
   `python3 -m engine.backup ... --gen k`, store its JSON, then measure the repository size
   (untimed).
3. For k = 0..3, for each strategy in the same order: create an empty
   `work/restore/<S>/<d>/gen<k>`, drop caches, run `python3 -m engine.recovery`, store its
   JSON, run the verifier against `datasets/<d>/Vk/`, store its JSON, delete the target.
   One restore target exists at a time.

Concentration runs (dataset `mixed`, branches `few_large`, `many_small`): same loop with
two steps, gen 0 = `datasets/mixed/V0`, gen 1 = `datasets/mixed/concentration/<branch>`,
5 repetitions, all three strategies, all restores timed and verified.

Measurements:
- Times are the engine's own `scan_seconds` and `transfer_seconds` (subprocess start-up is
  excluded by construction); also record wall-clock start/end per operation.
- Repository size after each backup: apparent bytes (`du -sb --apparent-size` equivalent in
  Python, summing regular-file sizes and including `meta.json`) and allocated bytes
  (`st_blocks * 512`). Both cumulative for the strategy's repo.
- `results/env.json` once per run: kernel, CPU, RAM, Python, rsync, git commit of the repo,
  disk type/size from decisions.md, start/end timestamps.

Robustness:
- **Resumable.** A unit = (dataset or branch, repetition). Completed units are recorded in
  `results/progress.json`; a restart skips them and redoes an interrupted unit from step 1.
- Never overwrite `results/results.csv`; append rows, each with a unique `run_id` + `seq`.
- Burst credits (decisions.md): keep the global `seq` and timestamps so the analysis can plot
  identical operations against time; do not add artificial sleeps.

## 3. Results format
`results/results.csv`, one row per operation:

| column | meaning |
|---|---|
| run_id, seq | run identifier (UTC timestamp) and global operation counter |
| ts_start, ts_end | UTC ISO timestamps |
| dataset, branch | dataset folder name; `main`, `few_large` or `many_small` |
| rep, strategy, order_pos, order_seed | repetition 1–5, strategy, its position 1–3 in this rep, seed |
| op, gen, chain_depth | `backup` or `restore`; generation; restore chain length (blank for backup) |
| scan_seconds, transfer_seconds, total_seconds | engine-reported; total = scan + transfer |
| bytes_copied, file_count_copied, deletion_count | engine-reported |
| repo_bytes_apparent, repo_bytes_allocated | cumulative repo size after a backup (blank for restore) |
| added, deleted, modified, renamed, metadata_only | detection counts (backup rows) |
| live_advance_seconds | untimed transition before this generation (first backup row of the gen) |
| verify_pass, verify_failures, verify_seconds | restore rows only |
| cache_dropped | true/false |
| notes | free text, e.g. retries |

Raw JSON: `results/raw/<run_id>/<dataset>/<branch>/rep<r>/<strategy>_<op>_gen<k>[_verify].json`.

## 4. Failure tests (untimed; Phase 1 RQ3)
`python3 -m runner failures` after the timed runs, on **document_heavy** and **django_6_1_4**,
each strategy, using a fresh set of gens 0–3 built for this purpose under `work/failure/`
(never the timed repositories). For every scenario restore every recovery point 0–3 and
verify it; record a matrix `results/failures.csv`:
dataset, strategy, scenario, gen, restore_exit, verify_pass, failure_counts, notes.

| id | scenario | how |
|---|---|---|
| F1 | missing intermediate set | delete repo gen 1 |
| F2 | missing base set | delete repo gen 0 |
| F3 | corrupted backup payload | flip bytes in one file stored in gen 1 (size and mtime unchanged) |
| F4 | silent source corruption | before backing up gen 3, overwrite bytes of one unmodified live file keeping size and mtime; back up; then restore gens 2 and 3 |

Expected shape (to be confirmed by the run, not assumed): F1 breaks incremental gens ≥ 1 but
only gen 1 for full/differential; F2 breaks all incremental/differential points but only
full gen 0; F3 restores with exit 0 but the verifier fails the affected points (shows why
SHA-256 verification is needed); F4 is detected by SHA-256 scanning although size+mtime are
unchanged, gen 3 contains the corrupted file and gen 2 still restores the clean one.
Report the actual matrix; do not edit expectations to fit.

## 5. Order of work
1. Verifier + its tests (small trees, then one real restore). PR.
2. Runner on the engine's 4-version fixture with 2 repetitions (fast, no lock). PR.
3. Timed dry run: django_6_1_4 only, 1 repetition, full loop with cache drops; report
   timings and total wall time; wait for approval.
4. Full timed run (all datasets, 5 reps, then concentration) in tmux under the lock.
   Estimated 8–10 h; report progress from the log when asked.
5. Failure tests. Copy `results/` to the user's machine is done by the user (`scp -r`).
