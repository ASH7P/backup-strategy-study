import argparse
import json
import os
import sys
import time

from engine import detect, manifest, rsync

STRATEGIES = ("full", "incremental", "differential")
STATE_FILE = "state.json"
LIST_FILE = "copy.list"


class BackupError(Exception):
    pass


def gen_dir(repo, gen):
    return os.path.join(repo, f"gen{gen}")


def write_json(obj, path):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="ascii") as f:
        json.dump(obj, f, indent=1)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(path):
    with open(path, encoding="ascii") as f:
        return json.load(f)


def _load_state(state_dir, strategy, gen):
    path = os.path.join(state_dir, STATE_FILE)
    if gen == 0:
        if os.path.exists(path):
            raise BackupError(f"state already exists, gen 0 was taken before: {path}")
        return None
    if not os.path.exists(path):
        raise BackupError(f"no state at {path}; gen 0 must be taken first")
    state = read_json(path)
    if state["strategy"] != strategy:
        raise BackupError(f"state belongs to strategy {state['strategy']}, not {strategy}")
    if gen != state["last_gen"] + 1:
        raise BackupError(f"expected gen {state['last_gen'] + 1}, got {gen}")
    return state


def backup(strategy, source, repo, state_dir, manifests_dir, gen):
    if strategy not in STRATEGIES:
        raise BackupError(f"unknown strategy: {strategy}")
    if gen < 0:
        raise BackupError("gen must be >= 0")
    source, repo = os.path.abspath(source), os.path.abspath(repo)
    state_dir, manifests_dir = os.path.abspath(state_dir), os.path.abspath(manifests_dir)
    final_dir, work_dir = gen_dir(repo, gen), gen_dir(repo, gen) + ".partial"
    manifest_path = os.path.join(manifests_dir, f"gen{gen}.json")
    for p in (final_dir, work_dir, manifest_path):
        if os.path.lexists(p):
            raise BackupError(f"refusing to overwrite existing {p}")
    state = _load_state(state_dir, strategy, gen)
    for d in (repo, state_dir, manifests_dir):
        os.makedirs(d, exist_ok=True)

    if gen == 0 or strategy == "full":
        reference_path, parent_gen = None, None
    elif strategy == "incremental":
        reference_path, parent_gen = state["manifests"][str(gen - 1)], gen - 1
    else:
        reference_path, parent_gen = state["manifests"]["0"], 0
    base_gen = gen if (gen == 0 or strategy == "full") else 0

    t0 = time.perf_counter()
    current = manifest.scan(source)
    reference = manifest.load(reference_path) if reference_path else None
    result = detect.compare(reference, current)
    manifest.write(current, manifest_path)
    scan_seconds = time.perf_counter() - t0

    os.mkdir(work_dir)
    data_dir = os.path.join(work_dir, "data")
    os.mkdir(data_dir)
    list_path = os.path.join(work_dir, LIST_FILE)
    t1 = time.perf_counter()
    rsync.write_list(result["copy"], list_path)
    rsync.run(rsync.BACKUP_FLAGS, list_path, source, data_dir)
    os.sync()
    transfer_seconds = time.perf_counter() - t1

    entries = current["entries"]
    copied_files = [p for p in result["copy"] if entries[p]["type"] == "file"]
    meta = {
        "strategy": strategy,
        "gen": gen,
        "base_gen": base_gen,
        "parent_gen": parent_gen,
        "source": source,
        "manifest": manifest_path,
        "reference_manifest": reference_path,
        "copied": result["copy"],
        "deletions": result["deletions"],
        "detection": result["summary"],
        "scan_seconds": scan_seconds,
        "transfer_seconds": transfer_seconds,
        "bytes_copied": sum(entries[p]["size_bytes"] for p in copied_files),
        "file_count_copied": len(copied_files),
    }
    write_json(meta, os.path.join(work_dir, "meta.json"))
    os.rename(work_dir, final_dir)

    new_state = {"strategy": strategy, "last_gen": gen,
                 "manifests": dict(state["manifests"]) if state else {}}
    new_state["manifests"][str(gen)] = manifest_path
    write_json(new_state, os.path.join(state_dir, STATE_FILE))

    stats = {k: v for k, v in meta.items() if k not in ("copied", "deletions")}
    stats["deletion_count"] = len(meta["deletions"])
    stats["repo_gen_dir"] = final_dir
    return stats


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m engine.backup")
    p.add_argument("--strategy", required=True, choices=STRATEGIES)
    p.add_argument("--source", required=True)
    p.add_argument("--repo", required=True)
    p.add_argument("--state", required=True)
    p.add_argument("--manifests", required=True)
    p.add_argument("--gen", required=True, type=int)
    a = p.parse_args(argv)
    try:
        stats = backup(a.strategy, a.source, a.repo, a.state, a.manifests, a.gen)
    except (BackupError, manifest.UnsupportedFileType, rsync.RsyncError, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(json.dumps(stats))
    return 0


if __name__ == "__main__":
    sys.exit(main())
