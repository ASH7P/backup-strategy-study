import json
import math

import numpy as np
import pandas as pd

from .load import BRANCHES, DATASETS, FOOTPRINT_LABELS, STRATEGIES
from .stats import CV_THRESHOLD, describe

TIME_METRICS = ["total_seconds", "scan_seconds", "transfer_seconds"]
DESC_METRICS = TIME_METRICS + ["bytes_copied", "file_count_copied", "S_apparent", "S_allocated", "verify_seconds"]


def _order(df):
    cols = {}
    if "dataset" in df:
        cols["dataset"] = DATASETS
    if "branch" in df:
        cols["branch"] = ["main"] + BRANCHES
    if "strategy" in df:
        cols["strategy"] = STRATEGIES
    if "op" in df:
        cols["op"] = ["backup", "restore"]
    df = df.copy()
    for c, cats in cols.items():
        df[c] = pd.Categorical(df[c], categories=cats, ordered=True)
    sort = [c for c in ["dataset", "branch", "strategy", "op", "gen", "metric"] if c in df]
    df = df.sort_values(sort, kind="stable")
    for c in cols:
        df[c] = df[c].astype(str)
    return df.reset_index(drop=True)


def descriptive(df):
    t = describe(df, ["dataset", "branch", "strategy", "op", "gen"], DESC_METRICS)
    return _order(t)


def cv_flags(desc):
    t = desc[(desc["metric"].isin(TIME_METRICS)) & (desc["cv_flag"])]
    return t[["dataset", "branch", "strategy", "op", "gen", "metric", "n", "mean", "median", "sd", "cv", "min", "max"]].reset_index(drop=True)


def rq1_backup(df, footprints):
    b = df[(df["op"] == "backup") & (df["branch"] == "main")]
    rows = []
    for (d, s, g), x in b.groupby(["dataset", "strategy", "gen"]):
        r = {
            "dataset": d, "strategy": s, "gen": g,
            "footprint_level": FOOTPRINT_LABELS.get(g, "V0"),
            "n": len(x),
            "total_median": x["total_seconds"].median(), "total_mean": x["total_seconds"].mean(),
            "scan_median": x["scan_seconds"].median(), "scan_mean": x["scan_seconds"].mean(),
            "transfer_median": x["transfer_seconds"].median(), "transfer_mean": x["transfer_seconds"].mean(),
            "bytes_copied_median": x["bytes_copied"].median(),
            "files_copied_median": x["file_count_copied"].median(),
            "deletions_median": x["deletion_count"].median(),
        }
        for c in ["added", "deleted", "modified", "renamed", "metadata_only"]:
            r[f"{c}_median"] = x[c].median()
        rows.append(r)
    t = pd.DataFrame(rows).merge(
        footprints[footprints["branch"] == "main"].drop(columns="branch"), how="left", on=["dataset", "gen"]
    )
    t["scan_share_median"] = t["scan_median"] / t["total_median"]
    t["copied_over_footprint_cumulative"] = t["bytes_copied_median"] / t["footprint_actual_cumulative_bytes"]
    t["copied_over_footprint_new"] = t["bytes_copied_median"] / t["footprint_newly_selected_bytes"]
    return _order(t)


def repo_size(df, info):
    b = df[(df["op"] == "backup") & (df["branch"] == "main")]
    rows = []
    for (d, s, g), x in b.groupby(["dataset", "strategy", "gen"]):
        D = info[d]["D"]
        sa, sl = x["S_apparent"].median(), x["S_allocated"].median()
        rows.append({
            "dataset": d, "strategy": s, "gen": g, "n": len(x),
            "distinct_S_apparent": x["S_apparent"].nunique(),
            "repo_apparent": x["repo_bytes_apparent"].median(),
            "manifests_apparent": x["manifests_bytes_apparent"].median(),
            "S_apparent": sa, "S_apparent_over_D": sa / D,
            "repo_allocated": x["repo_bytes_allocated"].median(),
            "manifests_allocated": x["manifests_bytes_allocated"].median(),
            "S_allocated": sl, "S_allocated_over_D": sl / D,
            "allocated_over_apparent": sl / sa,
        })
    return _order(pd.DataFrame(rows))


def workload(df, info):
    main = df[df["branch"] == "main"]
    rows = []
    for d in DATASETS:
        i = info[d]
        x = main[main["dataset"] == d]
        fb = x[(x["op"] == "backup") & (x["gen"] == 0)]
        fr = x[(x["op"] == "restore") & (x["gen"] == 0)]
        r = {
            "dataset": d, "dataset_id": i["dataset_id"], "D_bytes": i["D"], "v0_files": i["v0_files"],
            "v0_dirs": i["v0_dirs"], "v0_symlinks": i["v0_symlinks"], "mean_file_bytes": i["D"] / i["v0_files"],
            "gen0_backup_n": len(fb),
            "gen0_backup_median_s": fb["total_seconds"].median(), "gen0_backup_mean_s": fb["total_seconds"].mean(),
            "gen0_backup_MBps": i["D"] / 1e6 / fb["total_seconds"].median(),
            "gen0_backup_files_per_s": i["v0_files"] / fb["total_seconds"].median(),
            "gen0_restore_median_s": fr["total_seconds"].median(), "gen0_restore_mean_s": fr["total_seconds"].mean(),
        }
        for s in STRATEGIES:
            for g in (1, 2, 3):
                y = x[(x["op"] == "backup") & (x["strategy"] == s) & (x["gen"] == g)]
                r[f"{s}_backup_gen{g}_median_s"] = y["total_seconds"].median()
            y = x[(x["op"] == "restore") & (x["strategy"] == s) & (x["gen"] == 3)]
            r[f"{s}_restore_gen3_median_s"] = y["total_seconds"].median()
        rows.append(r)
    return pd.DataFrame(rows)


def concentration(df, footprints):
    c = df[df["branch"].isin(BRANCHES) & (df["gen"] == 1)]
    rows = []
    for (b, s, op), x in c.groupby(["branch", "strategy", "op"]):
        rows.append({
            "branch": b, "strategy": s, "op": op, "gen": 1, "n": len(x),
            "total_median": x["total_seconds"].median(), "total_mean": x["total_seconds"].mean(),
            "total_cv": x["total_seconds"].std(ddof=1) / x["total_seconds"].mean(),
            "scan_median": x["scan_seconds"].median(), "transfer_median": x["transfer_seconds"].median(),
            "bytes_copied_median": x["bytes_copied"].median(), "files_copied_median": x["file_count_copied"].median(),
            "modified_median": x["modified"].median() if op == "backup" else np.nan,
        })
    t = pd.DataFrame(rows)
    fp = footprints[footprints["branch"].isin(BRANCHES)][["branch", "footprint_actual_cumulative_bytes"]]
    return _order(t.merge(fp, how="left", on="branch"))


def rq2_restore(df):
    r = df[(df["op"] == "restore") & (df["branch"] == "main")]
    rows = []
    for (d, s, g), x in r.groupby(["dataset", "strategy", "gen"]):
        rows.append({
            "dataset": d, "strategy": s, "gen": g, "chain_depth": int(x["chain_depth"].iloc[0]), "n": len(x),
            "total_median": x["total_seconds"].median(), "total_mean": x["total_seconds"].mean(),
            "total_cv": x["total_seconds"].std(ddof=1) / x["total_seconds"].mean(),
            "scan_median": x["scan_seconds"].median(), "transfer_median": x["transfer_seconds"].median(),
            "bytes_copied_median": x["bytes_copied"].median(), "files_copied_median": x["file_count_copied"].median(),
        })
    t = pd.DataFrame(rows)
    full = t[t["strategy"] == "full"].set_index(["dataset", "gen"])["total_median"]
    t["total_median_over_full"] = [row.total_median / full[(row.dataset, row.gen)] for row in t.itertuples()]
    return _order(t)


def rq3_verification(df):
    r = df[df["op"] == "restore"]
    rows = []
    for (d, b, s), x in r.groupby(["dataset", "branch", "strategy"]):
        rows.append({
            "dataset": d, "branch": b, "strategy": s, "restores": len(x),
            "verified": int((x["verify_pass"] == True).sum()),
            "verify_failures_total": int(x["verify_failures"].fillna(0).sum()),
            "verify_seconds_median": x["verify_seconds"].median(),
        })
    return _order(pd.DataFrame(rows))


def _failure_cell(row):
    if row["restore_exit"] != "0":
        return f"RESTORE ERROR (exit {row['restore_exit']})"
    if row["verify_pass"] == "True":
        return "PASS"
    counts = json.loads(row["failure_counts"] or "{}")
    detail = ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))
    return f"VERIFY FAIL ({detail})" if detail else "VERIFY FAIL"


def failure_matrix(failures):
    f = failures.copy()
    f["cell"] = f.apply(_failure_cell, axis=1)
    f["scenario_note"] = f["notes"].str.split("; ").str[0]
    m = f.pivot_table(index=["dataset", "scenario", "gen"], columns="strategy", values="cell", aggfunc="first")
    notes = f.groupby(["dataset", "scenario"])["scenario_note"].first()
    m = m.reset_index()
    m["scenario_note"] = [notes[(d, s)] for d, s in zip(m["dataset"], m["scenario"])]
    m["dataset"] = pd.Categorical(m["dataset"], categories=[d for d in DATASETS if d in set(m["dataset"])], ordered=True)
    m["gen"] = m["gen"].astype(int)
    m = m.sort_values(["dataset", "scenario", "gen"]).reset_index(drop=True)
    m["dataset"] = m["dataset"].astype(str)
    m.columns.name = None
    return m[["dataset", "scenario", "gen"] + STRATEGIES + ["scenario_note"]]


def failure_counts(failures):
    f = failures.copy()
    f["outcome"] = f.apply(lambda r: _failure_cell(r).split(" (")[0], axis=1)
    t = f.groupby(["dataset", "scenario", "strategy", "outcome"]).size().rename("points").reset_index()
    t = t.pivot_table(index=["dataset", "scenario", "strategy"], columns="outcome", values="points", fill_value=0)
    t = t.reset_index()
    t.columns.name = None
    for c in ["PASS", "VERIFY FAIL", "RESTORE ERROR"]:
        if c not in t:
            t[c] = 0
    return _order(t[["dataset", "scenario", "strategy", "PASS", "VERIFY FAIL", "RESTORE ERROR"]])


def _spearman(x, y):
    return pd.Series(x).rank().corr(pd.Series(y).rank())


def stability(df):
    rows = []
    gen0 = df[df["gen"] == 0]
    for (d, b, op), x in gen0.groupby(["dataset", "branch", "op"]):
        x = x.sort_values("seq")
        half = len(x) // 2
        first, second = x["total_seconds"].iloc[:half], x["total_seconds"].iloc[-half:]
        rows.append({
            "dataset": d, "branch": b, "op": op, "gen": 0, "n": len(x),
            "seq_first": int(x["seq"].iloc[0]), "seq_last": int(x["seq"].iloc[-1]),
            "median_s": x["total_seconds"].median(), "mean_s": x["total_seconds"].mean(),
            "cv": x["total_seconds"].std(ddof=1) / x["total_seconds"].mean(),
            "spearman_seq_vs_time": _spearman(x["seq"].values, x["total_seconds"].values),
            "second_over_first_half_median": second.median() / first.median(),
            "max_over_median": x["total_seconds"].max() / x["total_seconds"].median(),
        })
    return _order(pd.DataFrame(rows))


def relative_to_group(df):
    key = ["dataset", "branch", "strategy", "op", "gen"]
    med = df.groupby(key)["total_seconds"].transform("median")
    out = df.copy()
    out["rel_to_group_median"] = df["total_seconds"] / med
    return out


def order_effect(df):
    x = relative_to_group(df)
    rows = []
    for (op, pos), g in x.groupby(["op", "order_pos"]):
        rows.append({
            "op": op, "order_pos": int(pos), "n": len(g),
            "median_rel": g["rel_to_group_median"].median(), "mean_rel": g["rel_to_group_median"].mean(),
            "p90_rel": g["rel_to_group_median"].quantile(0.9),
        })
    for pos, g in x.groupby("order_pos"):
        rows.append({
            "op": "all", "order_pos": int(pos), "n": len(g),
            "median_rel": g["rel_to_group_median"].median(), "mean_rel": g["rel_to_group_median"].mean(),
            "p90_rel": g["rel_to_group_median"].quantile(0.9),
        })
    return pd.DataFrame(rows)


def environment(env, failures_env=None):
    rows = []
    for run_id, e in env.items():
        for k in ["start", "end", "outcome", "kernel", "cpu_model", "cpu_count", "mem_total", "python", "rsync",
                  "git_commit", "git_branch", "git_dirty", "disk", "disk_total_bytes", "disk_free_bytes_at_start"]:
            if k in e:
                rows.append({"run_id": run_id, "key": k, "value": str(e[k])})
        cfg = e.get("config", {})
        for k in ["repetitions", "seed", "strategies"]:
            if k in cfg:
                rows.append({"run_id": run_id, "key": f"config.{k}", "value": json.dumps(cfg[k])})
    return pd.DataFrame(rows)


def fmt(v):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ""
    if isinstance(v, (bool, np.bool_)):
        return str(bool(v))
    if isinstance(v, (int, np.integer)):
        return f"{int(v):,}" if abs(v) >= 10000 else str(int(v))
    if isinstance(v, (float, np.floating)):
        if float(v).is_integer() and abs(v) >= 1000:
            return f"{v:,.0f}"
        if abs(v) >= 1000:
            return f"{v:,.1f}"
        return f"{v:.4g}"
    return str(v).replace("|", "\\|")


def to_markdown(df, title):
    lines = [f"**{title}**", "", "| " + " | ".join(map(str, df.columns)) + " |",
             "|" + "|".join("---" for _ in df.columns) + "|"]
    for row in df.itertuples(index=False):
        lines.append("| " + " | ".join(fmt(v) for v in row) + " |")
    return "\n".join(lines) + "\n"


def write(df, out_dir, name, title, markdown=True):
    out_dir.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_dir / f"{name}.csv", index=False, lineterminator="\n")
    if markdown:
        (out_dir / f"{name}.md").write_text(to_markdown(df, title), encoding="utf-8", newline="\n")
