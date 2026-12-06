# Analysis session brief — tables, figures, J(s)

You turn `results/` into the tables and figures for the Phase 2 report and run the
selection model J(s). You work on the user's machine only (no VM, no SSH) on a copy of
`results/` and `generation_metadata/` the user provides. You do not write report prose.

Read first: `CLAUDE.md`, `docs/decisions.md`, `docs/briefs/experiments.md` (results format),
Phase 1 "Research objectives" (RQ1–RQ4) and the J(s) definition,
`docs/Phase 2 - Updated.docx` ("Simulation Result" requirements).

## Scope
`analysis/` only. Branch: `analysis/<topic>`. Python with pandas, numpy, matplotlib
(pinned in `analysis/requirements.txt`, venv). Entry point:
`python -m analysis --results PATH/results --metadata PATH/generation_metadata --out PATH/results/analysis`
Deterministic: same inputs → identical tables and figures (fixed seeds for bootstrap).
Outputs: `tables/*.csv` + `tables/*.md`, `figures/*.png` (300 dpi) + `figures/*.pdf`,
`summary.json`. Every figure numbered and titled; every number traceable to results rows.

## Inputs and checks
- `results.csv` (one row per operation), `failures.csv`, `env.json`, raw JSON if needed.
- Footprints: `footprint_actual_cumulative_bytes` from
  `generation_metadata/<dataset>/changes/*.json` (decisions.md); label levels as
  approximately 5 / 15 / 30 %.
- Before analysing: every expected row present (5 datasets × 5 reps × 3 strategies × 4 gens
  × {backup, restore}, plus concentration), every restore `verify_pass` true. Report gaps;
  do not impute.

## Descriptive outputs (map to research questions)
Statistics per (dataset, branch, strategy, op, gen): n, mean, sd, CV, min, max, 95 % CI
(t-based). Flag CV > 10 %.
- **RQ1 backup cost:** backup time (scan / transfer split) and bytes copied vs actual
  footprint, per dataset and strategy; repository size per generation; workload comparison
  document_heavy vs small_files vs mixed vs the two repositories; concentration
  few_large vs many_small (time and bytes, same 150 MB footprint).
- **RQ2 restore cost:** restore time vs generation and chain depth per strategy.
- **RQ3 integrity:** verification pass table for all timed restores; failure-test matrix
  from `failures.csv` as a table.
- **Stability:** time vs `seq` for identical operations (e.g. Full gen 0 backups) to show any
  burst-credit drift; strategy-order effect (`order_pos`).

## J(s) — selection model (RQ4)
**All definitions and values below are PROPOSED and pending team approval.** Implement them
as parameters in `analysis/jmodel.yaml`; do not hard-code.

Per dataset, using means over repetitions of the main V0–V3 chain:
- `T_b(s)` = max over gens 1–3 of mean backup total_seconds (gen 0 is the same Full copy for
  every strategy and is reported separately; the backup window applies to each run, so the
  worst run counts).
- `T_r(s)` = max over gens 0–3 of mean restore total_seconds (worst recovery point).
- `S(s)` = `repo_bytes_apparent` after gen 3.
- Feasible only if every restore of s passed verification in every repetition and all three
  limits hold: `T_b ≤ W_max`, `T_r ≤ RTO_max`, `S ≤ S_max`.
- `J(s) = w_b·T_b/W_max + w_r·T_r/RTO_max + w_s·S/S_max`, weights ≥ 0 summing to 1;
  choose the feasible s with minimum J.

Limits are expressed relative to each dataset's own measurements so results are comparable
across dataset sizes (`D` = V0 total bytes; Full values from the same dataset):

| scenario | W_max | RTO_max | S_max | (w_b, w_r, w_s) |
|---|---|---|---|---|
| balanced | 1.0 × T_b(Full) | 1.5 × T_r(Full) | 4.0 × D | (1/3, 1/3, 1/3) |
| recovery-focused | 1.0 × T_b(Full) | 1.2 × T_r(Full) | 4.0 × D | (0.2, 0.6, 0.2) |
| storage-focused | 1.0 × T_b(Full) | 2.0 × T_r(Full) | 2.0 × D | (0.2, 0.2, 0.6) |

These are scenario assumptions, not measured organisational requirements; the report must
say so.

Outputs:
- Table: per dataset × scenario — T_b, T_r, S, normalised terms, J, feasibility, winner.
- Pareto plot per dataset: T_r vs S, marker size or label for T_b, non-dominated set marked.
- Sensitivity 1 (weights): simplex grid step 0.05 (231 weight sets) per dataset under each
  scenario's limits → ternary or triangular winner map; share of the simplex won by each s.
- Sensitivity 2 (limits): sweep S_max from 1.5 D to 4.5 D and RTO_max from 1.0 to 2.0 ×
  T_r(Full) → feasibility/winner heat map.
- Robustness: bootstrap over repetitions (2,000 resamples, seed 42) → winner frequency per
  dataset × scenario; report when the winner changes in > 10 % of resamples.

## Order of work
1. Loader + completeness checks + descriptive tables, run on a partial `results.csv`
   (the dry run) as soon as it exists.
2. RQ1–RQ3 figures.
3. J(s), Pareto, sensitivity, bootstrap — after the team approves `jmodel.yaml`.
4. `summary.json` with the headline numbers each table/figure is built from.
