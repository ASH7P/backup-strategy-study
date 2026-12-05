import argparse
import json
import os
import shutil
import sys
import time

from engine import backup, detect, manifest, recovery
from engine.tests.test_backup_restore import advance_live, snapshot

STRATEGIES = ("full", "incremental", "differential")
VERSIONS = ("V0", "V1", "V2", "V3")


def log(**kw):
    print(json.dumps(kw), flush=True)


def expected_from_log(path):
    with open(path) as f:
        d = json.load(f)
    exp = set()
    for o in d["operations"]:
        if o["op"] == "rename":
            exp.add(("renamed", "file", o["destination"], o["source"]))
        else:
            exp.add(({"add": "added", "delete": "deleted", "modify": "modified"}[o["op"]],
                     "file", o["path"], None))
    for p in d["directories_mtime_updated"]:
        exp.add(("metadata_only", "directory", p, None))
    return exp


def compare_trees(restored, original):
    got, exp = snapshot(restored), snapshot(original)
    missing = sorted(set(exp) - set(got))
    extra = sorted(set(got) - set(exp))
    differ = sorted(p for p in set(exp) & set(got) if exp[p] != got[p])
    return {"entries": len(exp), "missing": missing[:20], "extra": extra[:20],
            "differ": differ[:20], "ok": not (missing or extra or differ)}


def remove(path):
    if os.path.lexists(path):
        shutil.rmtree(path)
        log(step="removed", path=path)


def run(data_root, dataset, strategies, cleanup=False):
    src = os.path.join(data_root, "datasets", dataset)
    work = os.path.join(data_root, "work")
    live = os.path.join(work, "live", dataset)
    failures = 0
    for s in strategies:
        before = failures
        repo = os.path.join(work, "repo", s, dataset)
        state = os.path.join(work, "state", s, dataset)
        manifests = os.path.join(work, "manifests", s, dataset)
        for k, v in enumerate(VERSIONS):
            t = time.perf_counter()
            os.makedirs(live, exist_ok=True)
            advance_live(os.path.join(src, v), live)
            log(step="advance_live", strategy=s, version=v, seconds=time.perf_counter() - t)
            st = backup.backup(s, live, repo, state, manifests, k)
            log(step="backup", **st)
        for k, v in enumerate(VERSIONS):
            target = os.path.join(work, "restore", s, dataset, f"gen{k}")
            r = recovery.restore(s, repo, k, target)
            log(step="restore", **r)
            cmp = compare_trees(target, os.path.join(src, v))
            failures += not cmp["ok"]
            log(step="verify", strategy=s, gen=k, **cmp)
            shutil.rmtree(target)
        if s == "incremental":
            for k in range(1, len(VERSIONS)):
                res = detect.compare(manifest.load(os.path.join(manifests, f"gen{k - 1}.json")),
                                     manifest.load(os.path.join(manifests, f"gen{k}.json")))
                got = {(c["change"], c["type"], c["path"], c.get("source")) for c in res["changes"]}
                exp = expected_from_log(os.path.join(
                    data_root, "generation_metadata", dataset, "changes",
                    f"{VERSIONS[k - 1]}_to_{VERSIONS[k]}.json"))
                ok = got == exp
                failures += not ok
                log(step="detect_vs_changelog", transition=f"{VERSIONS[k - 1]}->{VERSIONS[k]}",
                    ok=ok, summary=res["summary"], expected=len(exp),
                    only_engine=sorted(map(str, got - exp))[:20],
                    only_log=sorted(map(str, exp - got))[:20])
        if cleanup and failures == before:
            for p in (repo, state, manifests, os.path.join(work, "restore", s, dataset)):
                remove(p)
    if cleanup and failures == 0:
        remove(live)
    log(step="done", dataset=dataset, failures=failures)
    return failures


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m engine.tests.dataset_check")
    p.add_argument("--data-root", default="/home/azureuser/backup-study")
    p.add_argument("--dataset", required=True, nargs="+")
    p.add_argument("--strategies", nargs="+", default=list(STRATEGIES), choices=STRATEGIES)
    p.add_argument("--cleanup", action="store_true",
                   help="remove a strategy's work data once it passes, and the live copy once all pass")
    a = p.parse_args(argv)
    failures = sum(run(a.data_root, d, a.strategies, a.cleanup) for d in a.dataset)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
