import argparse
import json
import os
import shutil
import subprocess
import sys

from engine.tests.dataset_check import compare_trees
from verify.tree import compare


def log(**kw):
    print(json.dumps(kw), flush=True)


def engine(module, **args):
    cmd = [sys.executable, "-m", module]
    for k, v in args.items():
        cmd += [f"--{k}", str(v)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode:
        raise SystemExit(f"{module} failed: {p.stderr.strip()}")
    return json.loads(p.stdout)


def agree(target, expected, label):
    mine, theirs = compare(target, expected), compare_trees(target, expected)
    log(check=label, verify_pass=mine["pass"], verify_counts=mine["counts"],
        dataset_check_ok=theirs["ok"], missing=theirs["missing"], extra=theirs["extra"],
        differ=theirs["differ"])
    return mine, theirs


def mutate(target):
    files = sorted(os.path.join(d, f) for d, _, fs in os.walk(target) for f in fs
                   if os.path.isfile(os.path.join(d, f)) and not os.path.islink(os.path.join(d, f))
                   and os.path.getsize(os.path.join(d, f)) > 0)
    victim = files[len(files) // 2]
    st = os.stat(victim)
    with open(victim, "r+b") as f:
        b = f.read(1)
        f.seek(0)
        f.write(bytes([b[0] ^ 0xFF]))
    os.utime(victim, ns=(st.st_atime_ns, st.st_mtime_ns))
    sub = sorted(d for d, _, _ in os.walk(target) if d != target)[0]
    st = os.stat(sub)
    os.utime(sub, ns=(st.st_atime_ns, st.st_mtime_ns + 1))
    os.chmod(files[0], os.stat(files[0]).st_mode ^ 0o100)
    rel = lambda p: os.path.relpath(p, target)
    return {"content": rel(victim), "mtime": rel(sub), "mode": rel(files[0])}


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m verify.tests.real_restore_check")
    p.add_argument("--data-root", default="/home/azureuser/backup-study")
    p.add_argument("--dataset", default="django_6_1_4")
    p.add_argument("--strategy", default="incremental")
    a = p.parse_args(argv)
    base = os.path.join(a.data_root, "work", "verify_check")
    if os.path.lexists(base):
        raise SystemExit(f"remove leftovers first: {base}")
    src = os.path.join(a.data_root, "datasets", a.dataset)
    w = {k: os.path.join(base, k) for k in ("live", "repo", "state", "manifests", "restore")}
    failures = 0
    for k in range(4):
        os.makedirs(w["live"], exist_ok=True)
        subprocess.run(["rsync", "-a", "--delete", "--checksum",
                        os.path.join(src, f"V{k}", ""), w["live"] + "/"], check=True)
        engine("engine.backup", strategy=a.strategy, source=w["live"], repo=w["repo"],
               state=w["state"], manifests=w["manifests"], gen=k)
    for k in range(4):
        target = os.path.join(w["restore"], f"gen{k}")
        engine("engine.recovery", strategy=a.strategy, repo=w["repo"], gen=k, target=target)
        mine, theirs = agree(target, os.path.join(src, f"V{k}"), f"gen{k}")
        failures += not (mine["pass"] and theirs["ok"])
        if k < 3:
            shutil.rmtree(target)
    target = os.path.join(w["restore"], "gen3")
    changed = mutate(target)
    log(mutated=changed)
    mine, theirs = agree(target, os.path.join(src, "V3"), "gen3_mutated")
    want = {c: [p] for c, p in changed.items()}
    got = {c: mine["examples"][c] for c in want}
    ok = (not mine["pass"] and not theirs["ok"] and got == want
          and sorted(theirs["differ"]) == sorted(changed.values())
          and mine["failures"] == 3)
    failures += not ok
    log(check="mutation_detected", ok=ok)
    if failures == 0:
        shutil.rmtree(base)
    log(step="done", failures=failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
