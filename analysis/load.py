import json
from pathlib import Path

import pandas as pd

STRATEGIES = ["full", "incremental", "differential"]
DATASETS = ["document_heavy", "small_files", "mixed", "django_6_1_4", "spring_boot_4_2_0"]
BRANCHES = ["few_large", "many_small"]
MAIN_GENS = [0, 1, 2, 3]
BRANCH_GENS = [0, 1]
REPS = [1, 2, 3, 4, 5]
FOOTPRINT_LABELS = {1: "≈5%", 2: "≈15%", 3: "≈30%"}


def load_results(results_dir):
    results_dir = Path(results_dir)
    df = pd.read_csv(results_dir / "results.csv", dtype={"order_seed": str})
    df["verify_pass"] = df["verify_pass"].map({True: True, False: False, "True": True, "False": False})
    for col in ["repo_bytes_apparent", "repo_bytes_allocated", "manifests_bytes_apparent", "manifests_bytes_allocated"]:
        df[col] = pd.to_numeric(df[col])
    df["S_apparent"] = df["repo_bytes_apparent"] + df["manifests_bytes_apparent"]
    df["S_allocated"] = df["repo_bytes_allocated"] + df["manifests_bytes_allocated"]
    df["ts_start"] = pd.to_datetime(df["ts_start"], utc=True)
    df["ts_end"] = pd.to_datetime(df["ts_end"], utc=True)
    failures = pd.read_csv(results_dir / "failures.csv", dtype=str, keep_default_na=False)
    env = json.loads((results_dir / "env.json").read_text())
    return df, failures, env


def load_metadata(metadata_dir):
    metadata_dir = Path(metadata_dir)
    info, footprints = {}, []
    for name in DATASETS:
        gi = json.loads((metadata_dir / name / "generation_info.json").read_text())
        v0 = gi["snapshots"]["V0"]
        info[name] = {
            "dataset_id": gi["dataset_id"],
            "D": gi["footprint"]["v0_total_bytes"],
            "v0_files": v0["regular_file_count"],
            "v0_dirs": v0["directory_count_excluding_root"],
            "v0_symlinks": v0.get("symlink_count", 0),
        }
        changes = metadata_dir / name / "changes"
        for k in (1, 2, 3):
            c = json.loads((changes / f"V{k - 1}_to_V{k}.json").read_text())
            footprints.append(_footprint_row(name, "main", k, c))
        for branch in BRANCHES:
            f = changes / f"concentration_{branch}.json"
            if f.exists():
                footprints.append(_footprint_row(name, branch, 1, json.loads(f.read_text())))
    return info, pd.DataFrame(footprints)


def _footprint_row(dataset, branch, gen, c):
    return {
        "dataset": dataset,
        "branch": branch,
        "gen": gen,
        "footprint_target_cumulative_bytes": c["footprint_target_cumulative_bytes"],
        "footprint_actual_cumulative_bytes": c["footprint_actual_cumulative_bytes"],
        "footprint_newly_selected_bytes": c["footprint_newly_selected_bytes"],
    }


def expected_keys():
    keys = []
    for d in DATASETS:
        for r in REPS:
            for s in STRATEGIES:
                for op in ("backup", "restore"):
                    for g in MAIN_GENS:
                        keys.append((d, "main", r, s, op, g))
    for b in BRANCHES:
        for r in REPS:
            for s in STRATEGIES:
                for op in ("backup", "restore"):
                    for g in BRANCH_GENS:
                        keys.append(("mixed", b, r, s, op, g))
    return keys


KEY = ["dataset", "branch", "rep", "strategy", "op", "gen"]


def check(df):
    expected = pd.DataFrame(expected_keys(), columns=KEY)
    present = df[KEY].copy()
    dup = present[present.duplicated(keep=False)]
    merged = expected.merge(present.drop_duplicates(), how="outer", on=KEY, indicator=True)
    missing = merged[merged["_merge"] == "left_only"][KEY]
    unexpected = merged[merged["_merge"] == "right_only"][KEY]
    restores = df[df["op"] == "restore"]
    not_verified = restores[restores["verify_pass"] != True]
    no_cache_drop = df[df["cache_dropped"] != True]

    counts = (
        expected.groupby(["dataset", "branch", "op"]).size().rename("expected").to_frame()
        .join(present.groupby(["dataset", "branch", "op"]).size().rename("present"), how="outer")
        .fillna(0).astype(int).reset_index()
    )
    vp = restores.groupby(["dataset", "branch"])["verify_pass"].agg(
        restores="size", verified=lambda s: int((s == True).sum())
    ).reset_index()
    counts = counts.merge(vp.assign(op="restore"), how="left", on=["dataset", "branch", "op"])
    counts["missing"] = counts["expected"] - counts["present"]

    summary = {
        "rows": int(len(df)),
        "rows_expected": int(len(expected)),
        "missing": int(len(missing)),
        "unexpected": int(len(unexpected)),
        "duplicates": int(len(dup)),
        "restores": int(len(restores)),
        "restores_verified": int((restores["verify_pass"] == True).sum()),
        "rows_without_cache_drop": int(len(no_cache_drop)),
        "run_ids": sorted(df["run_id"].unique().tolist()),
        "complete": bool(len(missing) == 0 and len(unexpected) == 0 and len(dup) == 0 and len(not_verified) == 0),
    }
    detail = {
        "missing": missing.to_dict("records"),
        "unexpected": unexpected.to_dict("records"),
        "duplicates": dup.to_dict("records"),
        "not_verified": not_verified[KEY].to_dict("records"),
    }
    return summary, counts, detail
