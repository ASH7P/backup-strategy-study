import argparse
import json
import os
import sys
import time

from engine import manifest, rsync
from engine.backup import LIST_FILE, STRATEGIES, gen_dir, read_json


class RecoveryError(Exception):
    pass


def chain(strategy, gen):
    if strategy == "full":
        return [gen]
    if strategy == "incremental":
        return list(range(gen + 1))
    return [0] if gen == 0 else [0, gen]


def _depth(path):
    return -1 if path == "." else path.count("/")


def _apply_deletions(target, deletions):
    for d in deletions:
        if d["type"] != "directory":
            os.unlink(os.path.join(target, d["path"]))
    dirs = sorted((d["path"] for d in deletions if d["type"] == "directory"),
                  key=lambda p: (-_depth(p), p))
    for p in dirs:
        os.rmdir(os.path.join(target, p))


def _prepare_target(target):
    if os.path.lexists(target):
        if os.path.islink(target) or not os.path.isdir(target):
            raise RecoveryError(f"target is not a directory: {target}")
        if os.listdir(target):
            raise RecoveryError(f"target is not empty: {target}")
    else:
        os.makedirs(target)


def restore(strategy, repo, gen, target):
    if strategy not in STRATEGIES:
        raise RecoveryError(f"unknown strategy: {strategy}")
    repo, target = os.path.abspath(repo), os.path.abspath(target)

    t0 = time.perf_counter()
    plan = []
    for g in chain(strategy, gen):
        d = gen_dir(repo, g)
        meta_path = os.path.join(d, "meta.json")
        if not os.path.isfile(meta_path):
            raise RecoveryError(f"generation {g} not found in {repo}")
        meta = read_json(meta_path)
        if meta["strategy"] != strategy or meta["gen"] != g:
            raise RecoveryError(f"{meta_path} is {meta['strategy']} gen {meta['gen']}, "
                                f"expected {strategy} gen {g}")
        plan.append((g, d, meta))
    target_manifest = manifest.load(plan[-1][2]["manifest"])
    _prepare_target(target)
    scan_seconds = time.perf_counter() - t0

    t1 = time.perf_counter()
    for g, d, meta in plan:
        _apply_deletions(target, meta["deletions"])
        rsync.run(rsync.RESTORE_FLAGS, os.path.join(d, LIST_FILE), os.path.join(d, "data"), target)
    entries = target_manifest["entries"]
    os.chmod(target, entries["."]["mode"])
    for p in sorted((p for p, e in entries.items() if e["type"] == "directory"),
                    key=lambda p: (-_depth(p), p)):
        mt = entries[p]["mtime_ns"]
        os.utime(target if p == "." else os.path.join(target, p), ns=(mt, mt))
    os.sync()
    transfer_seconds = time.perf_counter() - t1

    return {
        "strategy": strategy,
        "gen": gen,
        "chain": [g for g, _, _ in plan],
        "chain_depth": len(plan),
        "target": target,
        "scan_seconds": scan_seconds,
        "transfer_seconds": transfer_seconds,
        "bytes_copied": sum(m["bytes_copied"] for _, _, m in plan),
        "file_count_copied": sum(m["file_count_copied"] for _, _, m in plan),
        "deletions_applied": sum(len(m["deletions"]) for _, _, m in plan),
    }


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m engine.recovery")
    p.add_argument("--strategy", required=True, choices=STRATEGIES)
    p.add_argument("--repo", required=True)
    p.add_argument("--gen", required=True, type=int)
    p.add_argument("--target", required=True)
    a = p.parse_args(argv)
    try:
        stats = restore(a.strategy, a.repo, a.gen, a.target)
    except (RecoveryError, rsync.RsyncError, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(json.dumps(stats))
    return 0


if __name__ == "__main__":
    sys.exit(main())
