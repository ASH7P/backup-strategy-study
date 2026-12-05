#!/usr/bin/env python3
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from genlib import fixture  # noqa: E402
from genlib.common import (DEFAULT_CONFIG, GENERATION_ORDER, SMALL_CONFIG, Layout, StopCondition, dataset_dirname,  # noqa: E402
                           load_config, log, read_json, resolve_root, utc_now, write_json)
from genlib.verify import compare_trees, strip_volatile, validate_dataset  # noqa: E402


def parse_args():
    ap = argparse.ArgumentParser(description="Generation-state validator (no operational manifests)")
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--scale", choices=("full", "small"), default="full")
    ap.add_argument("--out-root", type=Path)
    ap.add_argument("--dataset", action="append", default=[])
    ap.add_argument("--all", action="store_true", help="validate every generated dataset")
    ap.add_argument("--fixture", action="store_true")
    ap.add_argument("--compare", type=Path, metavar="OTHER_ROOT",
                    help="reproducibility: compare the selected datasets with the same datasets under OTHER_ROOT")
    return ap.parse_args()


def compare(cfg, layout, other, key):
    other_layout = Layout(cfg, other)
    name = dataset_dirname(cfg, key)
    diffs, n = compare_trees(layout.datasets / name, other_layout.datasets / name)
    meta_diffs = []
    for path in sorted((layout.metadata / name).rglob("*.json")):
        rel = path.relative_to(layout.metadata / name)
        twin = other_layout.metadata / name / rel
        if not twin.exists() or strip_volatile(read_json(path)) != strip_volatile(read_json(twin)):
            meta_diffs.append(str(rel))
    return {"dataset": name, "entries_compared": n, "tree_differences": diffs[:50], "tree_difference_count": len(diffs),
            "metadata_differences": meta_diffs, "status": "pass" if not diffs and not meta_diffs else "fail"}


def main():
    args = parse_args()
    main_cfg = load_config(args.config)
    small = args.scale == "small"
    cfg = load_config(SMALL_CONFIG) if small else main_cfg
    layout = Layout(cfg, resolve_root(main_cfg, args.out_root, small))
    keys = [k for k in GENERATION_ORDER if k in cfg["datasets"] and (layout.datasets / dataset_dirname(cfg, k)).exists()] \
        if args.all else args.dataset
    if not (keys or args.fixture):
        print("nothing to validate")
        return 2
    results = {}
    try:
        if args.fixture:
            root = layout.fixtures / fixture.NAME
            problems = fixture.verify_fixture(root, read_json(root / "expected_changes.json"))
            results["fixture"] = "pass" if not problems else "fail"
            write_json(layout.validation / "integration_fixture.json",
                       {"subject": fixture.NAME, "status": results["fixture"], "problems": problems,
                        "run": {"validated_at": utc_now()}})
            log(f"fixture: {results['fixture']} {problems or ''}")
        for key in keys:
            name = dataset_dirname(cfg, key)
            if args.compare:
                rep = compare(cfg, layout, args.compare, key)
                rep["run"] = {"validated_at": utc_now(), "roots": [str(layout.root), str(args.compare)]}
                write_json(layout.validation / f"reproducibility_{name}.json", rep)
                log(f"{key}: reproducibility {rep['status']} ({rep['entries_compared']} entries, "
                    f"{rep['tree_difference_count']} tree diffs, metadata diffs {rep['metadata_differences']})")
                results[f"reproducibility/{name}"] = rep["status"]
                continue
            report = validate_dataset(cfg, key, layout.datasets / name, layout.metadata / name, layout.repo_clone(cfg, key))
            rep = report.to_dict()
            rep["run"] = {"validated_at": utc_now(), "target": f"{cfg['output']['datasets_dir']}/{name}"}
            write_json(layout.validation / f"{name}.json", rep)
            results[name] = rep["status"]
            log(f"{key}: {rep['status']} ({rep['checks_run']} checks, {len(rep['failed'])} failed, "
                f"{len(rep['warnings'])} warnings)")
            for c in rep["failed"] + rep["warnings"]:
                print(f"    {c['level']}: {c['check']}: {c['detail']}")
    except StopCondition as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 2
    summary_path = layout.validation / "summary.json"
    summary = read_json(summary_path) if summary_path.exists() else {"results": {}}
    summary["results"].update(results)
    summary["run"] = {"updated_at": utc_now()}
    write_json(summary_path, summary)
    return 0 if all(v == "pass" for v in results.values()) else 2


if __name__ == "__main__":
    sys.exit(main())
