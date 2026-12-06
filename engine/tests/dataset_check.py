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


def sequences(data_root, dataset, concentration):
    if not concentration:
        steps = [("V0", None)] + [(VERSIONS[k], f"{VERSIONS[k - 1]}_to_{VERSIONS[k]}.json")
                                  for k in range(1, len(VERSIONS))]
        return [(dataset, steps)]
    root = os.path.join(data_root, "datasets", dataset, "concentration")
    return [(f"{dataset}_{b}", [("V0", None), (f"concentration/{b}", f"concentration_{b}.json")])
            for b in sorted(os.listdir(root))]


def run(data_root, dataset, label, steps, strategies, cleanup=False):
    src = os.path.join(data_root, "datasets", dataset)
    changes = os.path.join(data_root, "generation_metadata", dataset, "changes")
    work = os.path.join(data_root, "work")
    live = os.path.join(work, "live", label)
    failures = 0
    for s in strategies:
        before = failures
        repo = os.path.join(work, "repo", s, label)
        state = os.path.join(work, "state", s, label)
        manifests = os.path.join(work, "manifests", s, label)
        for k, (snap, _) in enumerate(steps):
            t = time.perf_counter()
            os.makedirs(live, exist_ok=True)
            advance_live(os.path.join(src, snap), live)
            log(step="advance_live", dataset=label, strategy=s, snapshot=snap,
                seconds=time.perf_counter() - t)
            st = backup.backup(s, live, repo, state, manifests, k)
            log(step="backup", dataset=label, **st)
        for k, (snap, _) in enumerate(steps):
            target = os.path.join(work, "restore", s, label, f"gen{k}")
            r = recovery.restore(s, repo, k, target)
            log(step="restore", dataset=label, **r)
            cmp = compare_trees(target, os.path.join(src, snap))
            failures += not cmp["ok"]
            log(step="verify", dataset=label, strategy=s, gen=k, snapshot=snap, **cmp)
            shutil.rmtree(target)
        if s == "incremental":
            for k in range(1, len(steps)):
                res = detect.compare(manifest.load(os.path.join(manifests, f"gen{k - 1}.json")),
                                     manifest.load(os.path.join(manifests, f"gen{k}.json")))
                got = {(c["change"], c["type"], c["path"], c.get("source")) for c in res["changes"]}
                exp = expected_from_log(os.path.join(changes, steps[k][1]))
                ok = got == exp
                failures += not ok
                log(step="detect_vs_changelog", dataset=label,
                    transition=f"{steps[k - 1][0]}->{steps[k][0]}", ok=ok,
                    summary=res["summary"], expected=len(exp),
                    only_engine=sorted(map(str, got - exp))[:20],
                    only_log=sorted(map(str, exp - got))[:20])
        if cleanup and failures == before:
            for p in (repo, state, manifests, os.path.join(work, "restore", s, label)):
                remove(p)
    if cleanup and failures == 0:
        remove(live)
    log(step="done", dataset=label, failures=failures)
    return failures


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m engine.tests.dataset_check")
    p.add_argument("--data-root", default="/home/azureuser/backup-study")
    p.add_argument("--dataset", required=True, nargs="+")
    p.add_argument("--strategies", nargs="+", default=list(STRATEGIES), choices=STRATEGIES)
    p.add_argument("--cleanup", action="store_true",
                   help="remove a strategy's work data once it passes, and the live copy once all pass")
    p.add_argument("--concentration", action="store_true",
                   help="run V0 -> each datasets/<d>/concentration/<branch> instead of V0..V3")
    a = p.parse_args(argv)
    failures = 0
    for d in a.dataset:
        for label, steps in sequences(a.data_root, d, a.concentration):
            failures += run(a.data_root, d, label, steps, a.strategies, a.cleanup)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
