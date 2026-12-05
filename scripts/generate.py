#!/usr/bin/env python3
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from genlib import fixture  # noqa: E402
from genlib.checkconfig import check_config  # noqa: E402
from genlib.common import (DEFAULT_CONFIG, GENERATION_ORDER, SMALL_CONFIG, Layout, StopCondition, load_config,  # noqa: E402
                           log, resolve_root, tool_versions)
from genlib.pipeline import generate_dataset  # noqa: E402


def parse_args():
    ap = argparse.ArgumentParser(description="Phase 2 dataset generator")
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--scale", choices=("full", "small"), default="full",
                    help="small uses scripts/config_small.yaml and writes under <base_dir>/scratch/small")
    ap.add_argument("--out-root", type=Path, help="override the output root (e.g. for reproducibility runs)")
    ap.add_argument("--check-config", action="store_true")
    ap.add_argument("--fixture", action="store_true", help="build the manifest/change-detection edge-case fixture")
    ap.add_argument("--dataset", action="append", default=[])
    ap.add_argument("--all", action="store_true", help="generate every dataset sequentially")
    ap.add_argument("--discard-incomplete-build", action="store_true",
                    help="remove a leftover .build_* directory from a failed run before starting")
    return ap.parse_args()


def main():
    args = parse_args()
    main_cfg = load_config(args.config)
    small = args.scale == "small"
    config_path = SMALL_CONFIG if small else args.config
    cfg = main_cfg if not small else load_config(SMALL_CONFIG)
    layout = Layout(cfg, resolve_root(main_cfg, args.out_root, small))

    checker = check_config(cfg)
    if args.check_config:
        print(f"config: {config_path}")
        print(f"output root: {layout.root}")
        for k, v in tool_versions().items():
            print(f"{k}: {v}")
        for f in checker.facts:
            print(f"  ok   {f}")
        for p in checker.problems:
            print(f"  FAIL {p}")
        print("check-config:", "PASS" if not checker.problems else f"FAIL ({len(checker.problems)} problems)")
        return 0 if not checker.problems else 2
    if checker.problems:
        print("configuration problems:\n  " + "\n  ".join(checker.problems))
        return 2

    unknown = [d for d in args.dataset if d not in cfg["datasets"]]
    if unknown:
        print(f"unknown dataset(s): {unknown}; choose from {list(cfg['datasets'])}")
        return 2
    keys = [k for k in GENERATION_ORDER if k in cfg["datasets"]] if args.all else args.dataset
    if not (args.fixture or keys):
        print("nothing to do: pass --check-config, --fixture, --dataset NAME or --all")
        return 2
    try:
        if args.fixture:
            path, expected = fixture.build(cfg, layout, args.discard_incomplete_build)
            log(f"fixture written to {path}: {expected['summary']}")
        failures = 0
        for key in keys:
            rep = generate_dataset(cfg, key, layout, config_path, args.discard_incomplete_build)
            failures += rep["status"] != "pass"
        return 0 if not failures else 2
    except StopCondition as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
