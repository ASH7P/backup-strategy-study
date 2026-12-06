import argparse
import json
import math
import sys
from pathlib import Path

from . import figures, jmodel, report, tables
from .load import DATASETS, STRATEGIES, check, load_metadata, load_results


def _clean(o):
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if hasattr(o, "item"):
        o = o.item()
    if isinstance(o, float) and math.isnan(o):
        return None
    return o


def _records(df, cols):
    return df[cols].to_dict("records")


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m analysis")
    p.add_argument("--results", required=True)
    p.add_argument("--metadata", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--jmodel", default=None)
    a = p.parse_args(argv)

    out = Path(a.out)
    tdir, fdir = out / "tables", out / "figures"
    df, failures, env = load_results(a.results)
    info, footprints = load_metadata(a.metadata)

    chk, counts, detail = check(df)
    t = {}
    t["t01_completeness"] = (counts, "Table 1. Expected vs present rows and verified restores")
    desc = tables.descriptive(df)
    t["t02_descriptive"] = (desc, "Table 2. Descriptive statistics per dataset, branch, strategy, operation and generation")
    flags = tables.cv_flags(desc)
    t["t03_cv_flags"] = (flags, f"Table 3. Time measurements with CV > {tables.CV_THRESHOLD:.0%} (no rows dropped)")
    t04 = tables.rq1_backup(df, footprints)
    t["t04_rq1_backup"] = (t04, "Table 4. Backup time, bytes copied and actual footprint per generation (main chain)")
    t05 = tables.repo_size(df, info)
    t["t05_storage"] = (t05, "Table 5. Cumulative storage S = repository + manifests after each backup, apparent and allocated")
    t06 = tables.workload(df, info)
    t["t06_workload"] = (t06, "Table 6. Workload characteristics and backup/restore times per dataset (medians)")
    t07 = tables.concentration(df, footprints)
    t["t07_concentration"] = (t07, "Table 7. Concentration runs on mixed: few_large vs many_small, gen 1")
    t08 = tables.rq2_restore(df)
    t["t08_rq2_restore"] = (t08, "Table 8. Restore time per recovery point and chain depth (main chain)")
    t09 = tables.rq3_verification(df)
    t["t09_rq3_verification"] = (t09, "Table 9. Verification of all timed restores")
    t10 = tables.failure_matrix(failures)
    t["t10_failure_matrix"] = (t10, "Table 10. Failure-test matrix: outcome per recovery point (untimed)")
    t11 = tables.failure_counts(failures)
    t["t11_failure_counts"] = (t11, "Table 11. Failure-test outcomes counted over recovery points 0–3")
    t12 = tables.stability(df)
    t["t12_stability"] = (t12, "Table 12. Identical gen-0 operations over the run (drift check)")
    t13 = tables.order_effect(df)
    t["t13_order_effect"] = (t13, "Table 13. Strategy-order effect: time relative to the median of the same operation")
    t14 = tables.environment(env)
    t["t14_environment"] = (t14, "Table 14. Experiment environment (results/env.json)")
    cfg = jmodel.load_config(a.jmodel)
    jm = jmodel.run(df, failures, cfg)
    primary = cfg["across_reps"]["primary"]
    stats_txt = ", ".join([primary] + cfg["across_reps"]["sensitivity"])
    t["t15_j_scores"] = (jm["point"], f"Table 15. J(s) per dataset, scenario and strategy; normalised by Full; statistic per generation: {stats_txt}")
    t["t16_j_winners"] = (jm["winners"], "Table 16. J(s) winners with bootstrap winner frequency (2,000 paired resamples of repetitions, seed 42)")
    t["t17_j_with_failures"] = (jm["tradeoff"], f"Table 17. J(s) ({primary}) next to failure-test outcomes (recovery points lost of 4; not part of J)")
    t["t18_simplex_shares"] = (jm["simplex_shares"], f"Table 18. Share of the weight simplex won by each strategy (231 weight sets, {primary})")
    t["t19_simplex_cells"] = (jm["simplex_cells"], "Table 19. Weight simplex: J and winner per weight set")
    t["t20_limit_thresholds"] = (jm["thresholds"], "Table 20. Smallest RTO and S multipliers (relative to Full) at which each strategy is feasible; exact ratios")
    t["t21_limit_sweep"] = (jm["sweep"], "Table 21. Limit sweep: feasible set and winner per cell")
    long_tables = {"t19_simplex_cells", "t21_limit_sweep"}
    for name, (frame, title) in t.items():
        tables.write(frame, tdir, name, title, markdown=name not in long_tables)

    rel = tables.relative_to_group(df)
    figures.backup_time_split(df, info, fdir, 1)
    figures.bytes_vs_footprint(t04, info, fdir, 2)
    figures.repo_size(t05, info, fdir, 3)
    figures.workload(t06, t04, info, fdir, 4)
    figures.concentration(t07, fdir, 5)
    figures.restore_vs_gen(df, info, fdir, 6)
    figures.restore_vs_depth(t08, info, fdir, 7)
    figures.failure_matrix(t10, fdir, 8)
    figures.stability(rel, fdir, 9)
    figures.order_effect(rel, fdir, 10)
    figures.j_scores(jm["point"], jm["winners"], info, primary, fdir, 11)
    figures.pareto(jm["point"], info, primary, fdir, 12)
    figures.simplex(jm["simplex_cells"], jm["simplex_shares"], cfg["scenarios"], info, fdir, 13)
    for k, sc in enumerate(cfg["scenarios"]):
        figures.limit_sweep(jm["sweep"], jm["thresholds"], sc, info, fdir, 14 + k)

    report.build(df, info, {"t04": t04, "t05": t05, "t06": t06, "t07": t07, "t08": t08, "t10": t10}, rel, jm, cfg,
                 out / "report")

    gen3 = t05[t05["gen"] == 3]
    summary = {
        "inputs": {"results": str(Path(a.results)), "metadata": str(Path(a.metadata)), "run_ids": chk["run_ids"]},
        "completeness": {**chk, "detail": detail, "source": "t01_completeness"},
        "cv_flags": {
            "threshold": tables.CV_THRESHOLD,
            "time_groups_total": int(desc[desc["metric"] == "total_seconds"].shape[0]),
            "flagged_total_seconds": int((flags["metric"] == "total_seconds").sum()),
            "flagged_any_time_metric": int(len(flags)),
            "total_seconds": _records(flags[flags["metric"] == "total_seconds"],
                                      ["dataset", "branch", "strategy", "op", "gen", "median", "mean", "cv"]),
            "source": "t03_cv_flags",
        },
        "rq1_backup_worst_gen1_3": {
            d: {s: {
                "median_s": float(t04[(t04["dataset"] == d) & (t04["strategy"] == s) & (t04["gen"] > 0)]["total_median"].max()),
                "mean_s": float(t04[(t04["dataset"] == d) & (t04["strategy"] == s) & (t04["gen"] > 0)]["total_mean"].max()),
            } for s in STRATEGIES} for d in DATASETS
        } | {"source": "t04_rq1_backup"},
        "rq1_storage_gen3": {
            d: {s: _records(gen3[(gen3["dataset"] == d) & (gen3["strategy"] == s)],
                            ["S_apparent", "S_apparent_over_D", "S_allocated", "S_allocated_over_D",
                             "allocated_over_apparent"])[0] for s in STRATEGIES} for d in DATASETS
        } | {"source": "t05_storage"},
        "rq1_concentration": _records(t07, ["branch", "strategy", "op", "total_median", "total_mean",
                                            "bytes_copied_median", "files_copied_median"])
        + [{"source": "t07_concentration"}],
        "rq2_restore_worst_gen0_3": {
            d: {s: {
                "median_s": float(t08[(t08["dataset"] == d) & (t08["strategy"] == s)]["total_median"].max()),
                "mean_s": float(t08[(t08["dataset"] == d) & (t08["strategy"] == s)]["total_mean"].max()),
                "gen3_over_full": float(t08[(t08["dataset"] == d) & (t08["strategy"] == s) & (t08["gen"] == 3)]["total_median_over_full"].iloc[0]),
            } for s in STRATEGIES} for d in DATASETS
        } | {"source": "t08_rq2_restore"},
        "rq3_verification": {"restores": int(t09["restores"].sum()), "verified": int(t09["verified"].sum()),
                             "source": "t09_rq3_verification"},
        "rq3_failure_tests": {
            "points": int(len(failures)),
            "outcomes": {k: int(v) for k, v in t11[["PASS", "VERIFY FAIL", "RESTORE ERROR"]].sum().items()},
            "source": "t10_failure_matrix, t11_failure_counts",
        },
        "stability": _records(t12, ["dataset", "branch", "op", "cv", "spearman_seq_vs_time",
                                    "second_over_first_half_median"]) + [{"source": "t12_stability"}],
        "order_effect": _records(t13, ["op", "order_pos", "n", "median_rel", "mean_rel"]) + [{"source": "t13_order_effect"}],
        "jmodel": {
            "config": cfg,
            "winners": _records(jm["winners"], ["statistic", "dataset", "scenario", "winner", "J_full",
                                                "J_incremental", "J_differential", "winner_freq", "unstable"]),
            "unstable_cases": int(jm["winners"]["unstable"].sum()),
            "simplex_shares": _records(jm["simplex_shares"], list(jm["simplex_shares"].columns)),
            "thresholds": _records(jm["thresholds"][jm["thresholds"]["statistic"] == primary],
                                   ["dataset", "strategy", "T_b_over_full", "min_RTO_multiplier", "min_S_multiplier",
                                    "eligible"]),
            "source": "t15_j_scores, t16_j_winners, t17_j_with_failures, t18_simplex_shares, t20_limit_thresholds",
        },
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(_clean(summary), indent=1, default=str) + "\n",
                                      encoding="utf-8", newline="\n")
    print(f"rows {chk['rows']}/{chk['rows_expected']}, missing {chk['missing']}, "
          f"verified {chk['restores_verified']}/{chk['restores']}, CV flags {len(flags)}; output {out}")
    return 0 if chk["complete"] else 1


if __name__ == "__main__":
    sys.exit(main())
