# Decision log

Decisions taken after the handoff documents were written. They clarify or extend those
documents; they do not change file counts, budgets, percentages or pinned commits.
Add new entries at the end of the relevant section: date, decision, reason.

## Environment

- **2026-12-05 — DATA_ROOT is `/home/azureuser/backup-study`.** The VM user is `azureuser`;
  `/home/kali` does not exist and could not be created without root. Wherever the handoff
  says `/home/kali`, read `/home/azureuser`.
- **2026-12-05 — `config.yaml` lives at the repository root.** A copy is placed in DATA_ROOT
  when data is generated.
- **2026-12-05 — Python dependencies are installed in per-role virtual environments**
  (e.g. `~/code/gen/.venv`). `python3-venv` and `python3-pip` were installed once with sudo
  for this purpose; no further sudo use beyond `drop_caches.sh`.
- **2026-12-06 — `/usr/local/bin/drop_caches.sh` is installed** (root-owned: `sync`, then
  `echo 3 > /proc/sys/vm/drop_caches`) and tested.
- **2026-12-06 — The VM OS disk was resized from 30 GB (P4) to 64 GB Premium SSD (P6)** before
  any timed run, because the datasets left only 11 GB free.
  Do not change the disk size or type once timed runs start: the tier sets the baseline
  IOPS/throughput. P6 also has credit-based bursting (up to 3,500 IOPS / 170 MB/s), so long
  sustained runs can slow down when credits run out; the runner should repeat runs and
  record this.
- **2026-12-06 — `scratch/` under DATA_ROOT belongs to the generator** (small-scale tests,
  reproducibility copies). Its contents are disposable, except `scratch/repo_sources/`, which
  the validator needs for the Git cross-check of the repository datasets.

## Dataset generation

- **Timestamps.** V0 mtime = `project.selection_date` at 00:00 UTC; Vk = V0 + k days;
  the D3 concentration branches = V0 + 10 days. Exact values are in each
  `generation_metadata/<dataset>/generation_info.json` (`mtime_ns`).
- **Directory mtimes.** A directory takes the version timestamp when an entry inside it is
  added, deleted or renamed in that transition; otherwise it keeps its previous mtime.
  Content changes to a file do not change its directory's mtime. The container directories
  `datasets/<name>/` and `datasets/mixed/concentration/` carry the V0 timestamp.
- **Extensions across size groups.** Each size group receives extensions in proportion to
  the extension counts, with seeded random jitter of up to ±5% per cell (at least ±1);
  row and column totals are exact. Actual tables: `generation_info.json` → `tables`.
- **Shared size boundaries.** When one group's maximum equals another group's minimum
  (e.g. 8,192 and 12,288 bytes in small_files), that exact size belongs to the upper group.
- **Repository modifications.** Zero-byte files and symlinks are never selected (their
  content cannot change at the same size). A modification rewrites a region of the file in
  place, keeping its size.
- **Metadata names.** `generation_metadata/` and `validation_reports/` use the dataset folder
  names: `document_heavy`, `small_files`, `mixed`, `django_6_1_4`, `spring_boot_4_2_0`.
  The IDs D1–D5 are recorded inside the files.
- **2026-12-06 — Footprints are approximate.** Every cumulative footprint is within the spec
  tolerance, but not centred on the target (e.g. spring_boot V1 = 4.83%, document_heavy
  V1 = 4.95%). The datasets are kept as generated. Analysis must use
  `footprint_actual_cumulative_bytes` from `generation_metadata/<dataset>/changes/*.json`
  and describe the levels as approximately 5%, 15% and 30%.
- **Fixture labels.** `added`, `deleted`, `modified`, `renamed`, `metadata_only`,
  `unchanged`; format in `scripts/FIXTURE_SCHEMA.md`.

## Engine

- **2026-12-06 — Manifests are written to a `--manifests DIR` argument of `engine.backup`**
  (`work/manifests/<strategy>/<dataset>/gen<k>.json`); `meta.json` records the path of the
  generation's own manifest, so `engine.recovery` keeps the CLI in the engine brief and finds
  the manifest it needs for the final directory-mtime pass.
- **2026-12-06 — A rename is a deleted file and an added file sharing a SHA-256 that occurs
  exactly once in each of the two manifests.** Size, mode and mtime are not required to match.
  It is a label only; the destination is copied in full.
- **2026-12-06 — A path whose type changes (e.g. file to directory) is a deletion of the old
  type plus an addition of the new one.** The generated datasets contain no such case; the
  engine's own test fixture covers it.
- **2026-12-06 — Every backup of every strategy computes SHA-256 for all regular files,**
  including Full generations 1–3, so the scan step is identical across strategies. It is
  timed in `scan_seconds`, separately from `transfer_seconds`; both are part of T_b in J(s).
- **2026-12-06 — The manifest includes the scanned root as entry `"."`.** In every dataset
  snapshot and both fixture versions the root is mode 0755 with mtime 2026-12-05T00:00:00Z
  and never changes. `expected_changes.json` does not list the root, so comparisons against
  it skip `"."`. The verifier compares root attributes as well.

- **2026-12-06 — Restores copy with `rsync -a --whole-file -I --files-from=LIST`,** identical
  for all strategies; backups keep `rsync -a --whole-file --files-from=LIST`. Without `-I`
  rsync's size+mtime quick check can skip a file whose content differs from the one already
  restored by an earlier generation (reproduced on the VM). A Full restore writes into an empty
  directory, so `-I` has no effect there.
- **2026-12-06 — rsync file lists write every path as `./<path>`** (rsync ignores list lines
  starting with `#` or `;`), never list the root `.` (it expands to all top-level entries), and
  paths containing a newline are refused.

- **2026-12-06 — Backup and restore call `sync` before stopping `transfer_seconds`,** so the
  timed transfer includes writing the data to disk, not only copying it into the page cache
  (a 1 GB Full gen 0 took 6.5 s versus 0.6 s for the same copy right after, without it).

## Experiments and analysis

- **2026-12-06 — Two further sessions:** `experiments` (owns `verify/`, `runner/`; runs the
  timed experiments and failure tests on the VM; writes `work/` and `results/`) and
  `analysis` (owns `analysis/`; runs on the user's machine on a copy of `results/`).
  Briefs: `docs/briefs/experiments.md`, `docs/briefs/analysis.md`.
- **2026-12-06 — All three strategies' repositories may exist together for the dataset in
  progress** (about 8 GB for a 1 GB dataset). This relaxes handoff §13, which was written for
  the 30 GB disk; the disk is now 64 GB. Each repetition runs the strategies in a seeded random
  order so that disk burst-credit effects do not fall on one strategy. One restore target at a
  time still applies.
- **2026-12-06 — 5 repetitions; every restore of gens 0–3 is timed and verified** (verification
  is untimed). Concentration branches run as gen 0 = mixed V0, gen 1 = branch, same protocol.
- **2026-12-06 — Failure tests (Phase 1 RQ3) are part of the plan:** missing intermediate set,
  missing base set, corrupted backup payload, silent source corruption; untimed, on
  document_heavy and django_6_1_4, on separate repositories (`work/failure/`).
- **2026-12-06 — J(s) definitions and scenario values are proposed in
  `docs/briefs/analysis.md` and pending team approval.**

- **2026-12-06 — S(s) = repository bytes + manifest bytes.** Recovery needs both the
  repository (`work/repo/<S>/<d>`) and the generation manifests (`work/manifests/<S>/<d>`).
  `results.csv` gains `manifests_bytes_apparent` and `manifests_bytes_allocated` (cumulative,
  after each backup, blank for restores); the analysis sums them with `repo_bytes_*`.
- **2026-12-06 — The timed run stops on the first engine error, verifier failure or failed
  cache drop.** No automatic retries. The unit stays incomplete in `results/progress.json` and
  its work directories are left in place for diagnosis. A unit's rows are appended to
  `results.csv` only when the unit completes; raw JSON is written as each operation finishes.
- **2026-12-06 — `results/env.json` is an object keyed by `run_id`,** one entry per start or
  resume of the runner.
- **2026-12-06 — The live copy is verified against Vk in repetition 1 only.** Every restore is
  verified against the frozen Vk, which catches a wrong live copy end to end.
- **2026-12-06 — Verification hashes both trees on every restore;** no cached snapshot hashes.
  Revisit only if the dry-run wall time is a problem.
- **2026-12-06 — Failure tests: F0 (no failure) is added as a control, and every scenario
  builds fresh gens 0–3** under `work/failure/`. F3 corrupts the first non-empty file (sorted
  path) that was modified in V0→V1 and is identical in V1, V2 and V3; F4 corrupts the first
  non-empty file (sorted path) that is identical in V2 and V3. Both are found by comparing
  hashes with the verifier's walker, and the same path is used for all strategies.
- **2026-12-06 — J(s) design is final** (replaces the proposed limits and scenario table in
  `docs/briefs/analysis.md`; parameters in `analysis/jmodel.yaml`).
  - Scenarios are defined by their weights only: balanced (⅓, ⅓, ⅓), recovery-focused
    (0.2, 0.6, 0.2), storage-focused (0.2, 0.2, 0.6).
  - W_max, RTO_max and S_max equal Full's own T_b, T_r and S on the same dataset. They are
    normalisation scales, not constraints, so Full scores J = 1.0. The only hard requirement
    is that every restore of the strategy passed verification in every repetition.
  - S(s) = repository + manifest bytes after gen 3; apparent bytes are primary, allocated
    bytes are reported as a secondary measure with the apparent/allocated gap.
  - T_b = slowest of gens 1–3 (backup); T_r = slowest of gens 0–3 (restore). Per generation
    the median across repetitions is primary; J(s) is re-run with the mean and with the 75th
    percentile as sensitivity checks. The worst generation is taken after the per-generation
    statistic; values are never pooled across generations.
  - Main V0–V3 chain only; the concentration runs are reported under RQ1 only.
  - Weight simplex: step 0.05 (231 weight sets) per dataset, share of the triangle won by
    each strategy.
  - Constraints appear only in the limit sweep: one heat map per scenario's weights over
    RTO_max = 1.0–2.0 × T_r(Full) and S_max = 0.3–1.2 × S(Full), W_max fixed at
    1.0 × T_b(Full), showing the feasible set and winner per cell; plus a threshold table of
    the smallest RTO and S multipliers at which each strategy becomes feasible.
  - Bootstrap: 2,000 resamples, seed 42, whole repetitions resampled, paired across
    strategies (same repetition indices for all three in a resample); Full's reference values
    recomputed in each resample; winner frequency reported next to every winner.
  - The failure-test matrix is presented next to the J(s) table as a measured trade-off that
    the model does not include.
  - The 75th percentile uses linear interpolation; with n = 5 repetitions it equals the
    4th-smallest value.
  - Limit sweep: grid step 0.05 on both axes for the heat maps. In every cell J is divided by
    Full's values; the cell's limits only decide feasibility. The threshold table is computed
    from the exact ratios T_r(s)/T_r(Full) and S(s)/S(Full), not from the grid.
  - Ties: J values within 1e-9 are a tie and all tied strategies are reported as winners.
    Close but untied cases are covered by the bootstrap winner frequencies.

## Status

- **2026-12-06 — All five datasets generated, validated (0 failures, 0 warnings) and
  reproduced with zero differences (handoff §12.5).** They are frozen inputs from here on.
- **2026-12-06 — The generator's implementation report (handoff §15 step 13) is deferred**
  until the whole system is finished; its inputs are in `generation_metadata/`,
  `validation_reports/` and `logs/`.
