# Planning brief — verifier, runner, analysis

Goal: decide how the remaining components are built and split, and write one brief per
component (`docs/briefs/verify.md`, `runner.md`, `analysis.md`) plus the list of decisions the
team must approve. Planning only: no code, no runs on the VM.

Read first: `CLAUDE.md`, `docs/decisions.md`, `docs/briefs/engine.md`, Phase 1 ("Storage
technology, verification and fair comparison", "Research objectives", J(s)), handoff §12–13,
`docs/Phase 2 - Updated.docx` (report requirements: reproducible, tabulated, plotted).

## State on 2026-12-06
- Five datasets generated, validated and frozen; `mixed` also has two concentration branches
  (`datasets/mixed/concentration/{few_large,many_small}`, each derived from V0).
- Engine merged (`engine/`). Correctness, not timing, was checked on the VM:
  60/60 restores (5 datasets x 3 strategies x gens 0–3) and 12/12 for the concentration
  branches match the frozen snapshots (paths, types, modes, mtimes incl. directories and root,
  SHA-256, symlink targets); incremental detection matches every generator change log exactly.
- `work/` and `results/` are empty. About 43 GB free on the 64 GB P6 disk.

## Engine interface the runner drives
```
python3 -m engine.backup   --strategy S --source work/live/<d> --repo work/repo/<S>/<d> \
                           --state work/state/<S>/<d> --manifests work/manifests/<S>/<d> --gen K
python3 -m engine.recovery --strategy S --repo work/repo/<S>/<d> --gen K --target EMPTY_DIR
```
- One JSON object on stdout; exit 2 with a message on stderr on refusal or error.
- Backup stats: strategy, gen, base_gen, parent_gen, manifest, reference_manifest, detection
  (added/deleted/modified/renamed/metadata_only/unchanged), scan_seconds, transfer_seconds,
  bytes_copied, file_count_copied, deletion_count, repo_gen_dir.
- Restore stats: strategy, gen, chain, chain_depth, scan_seconds, transfer_seconds,
  bytes_copied, file_count_copied, deletions_applied.
- `scan_seconds` includes SHA-256 of every file for every strategy; `transfer_seconds` ends after
  `sync`. Neither includes advancing the live directory or dropping caches.
- Generations are strictly sequential per strategy and dataset; nothing is overwritten. A new
  repetition needs fresh repo/state/manifests directories (or deleting the previous ones).
- The live directory is advanced by the runner, untimed:
  `rsync -a --delete --checksum datasets/<d>/Vk/ work/live/<d>/`, then
  `sudo /usr/local/bin/drop_caches.sh`.
- `engine/tests/dataset_check.py` is a working, untimed version of this loop (no cache drops,
  no repetitions; `--concentration` runs V0 then each branch, PR #5). Its tree comparison shows what the verifier must check, but the verifier must
  be its own code under `verify/` and must not read engine manifests.

## Observed costs (one pass, warm cache, with sync; not results)
| dataset | 12 backups | 12 restores | 4 live advances |
|---|---|---|---|
| django_6_1_4 | 18 s | 23 s | 8 s |
| spring_boot_4_2_0 | 43 s | 55 s | 15 s |
| mixed | 96 s | 268 s | 150 s |
| small_files | 345 s | 493 s | 312 s |

One correctness pass over four datasets, including hashing both trees for every restore, took
about 40 minutes. Cold caches will be slower. A Full repository holds about 4 GB per 1 GB dataset;
handoff §13 allows only one strategy repository and one restore target at a time.

## Decisions the team must take (put them in the briefs as questions, not answers)
1. Ownership: which session builds verify/, runner/, analysis/; CLAUDE.md role table update.
2. Repetitions per timed operation; run order (fixed or shuffled) given P6 burst credits.
3. Which restores are timed (all gens 0–3 per strategy or a subset) and whether every timed
   restore is also verified.
4. Concentration branches in the timed runs and how (suggested: V0 as gen 0, branch as gen 1).
5. `results.csv` columns (engine brief proposal is unconfirmed) and where raw JSON is kept.
6. Metadata the verifier compares beyond content (suggested: mode, mtime incl. directories and
   root, symlink targets) and its output format.
7. J(s) inputs: W_max, RTO_max, S_max per scenario, weight sets for sensitivity, and which
   measure of T_b / T_r (per-gen, mean, worst case) and S(s) (cumulative repo bytes) enter it.
8. Analysis outputs required by the Phase 2 report: tables, plots, Pareto view; footprints use
   `footprint_actual_cumulative_bytes` (decisions.md).

Deadline: 20 December 2026.
