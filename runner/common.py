import datetime
import hashlib
import json
import os
import platform
import random
import shutil
import stat
import subprocess
import sys

import yaml

CODE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STRATEGIES = ("full", "incremental", "differential")


class Abort(Exception):
    pass


def utc():
    return datetime.datetime.now(datetime.timezone.utc)


def iso(t):
    return t.isoformat(timespec="microseconds").replace("+00:00", "Z")


def log(**kw):
    print(json.dumps({"ts": iso(utc()), **kw}), flush=True)


def write_json(obj, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="ascii") as f:
        json.dump(obj, f, indent=1)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="ascii") as f:
        return json.load(f)


def load_config(path):
    with open(path) as f:
        cfg = yaml.safe_load(f)
    cfg.setdefault("strategies", list(STRATEGIES))
    cfg.setdefault("seed", 42)
    cfg.setdefault("min_free_gb", 5)
    cfg.setdefault("space_factor", 9)
    cfg.setdefault("drop_caches_cmd", ["sudo", "-n", "/usr/local/bin/drop_caches.sh"])
    cfg.setdefault("cleanup_finished", True)
    cfg.setdefault("results_dir", "results")
    for s in cfg["strategies"]:
        if s not in STRATEGIES:
            raise ValueError(f"unknown strategy in config: {s}")
    return cfg


def order_for(seed, strategies, dataset, branch, rep):
    key = f"{seed}|{dataset}|{branch}|{rep}".encode()
    order_seed = int.from_bytes(hashlib.sha256(key).digest()[:8], "big")
    return order_seed, random.Random(order_seed).sample(list(strategies), len(strategies))


def tree_bytes(root):
    if not os.path.lexists(root):
        return 0, 0
    st = os.lstat(root)
    apparent, allocated = 0, st.st_blocks * 512
    stack = [root]
    while stack:
        with os.scandir(stack.pop()) as it:
            for de in it:
                st = de.stat(follow_symlinks=False)
                allocated += st.st_blocks * 512
                if stat.S_ISREG(st.st_mode):
                    apparent += st.st_size
                elif stat.S_ISDIR(st.st_mode):
                    stack.append(de.path)
    return apparent, allocated


def remove(path):
    if os.path.lexists(path):
        shutil.rmtree(path)
        log(step="removed", path=path)


def run_module(module, **args):
    cmd = [sys.executable, "-m", module]
    for k, v in args.items():
        cmd += [f"--{k}", str(v)]
    t0 = utc()
    p = subprocess.run(cmd, cwd=CODE_ROOT, capture_output=True, text=True)
    return p, t0, utc()


def engine(module, **args):
    p, t0, t1 = run_module(module, **args)
    if p.returncode:
        raise Abort(f"{module} exit {p.returncode}: {p.stderr.strip()}")
    return json.loads(p.stdout), t0, t1


def verify(restored, expected, out):
    os.makedirs(os.path.dirname(out), exist_ok=True)
    p, _, _ = run_module("verify", restored=restored, expected=expected, json=out)
    result = read_json(out) if p.returncode in (0, 1) else None
    if result is None:
        raise Abort(f"verify exit {p.returncode}: {p.stderr.strip()}")
    return result


def advance_live(src, live):
    os.makedirs(live, exist_ok=True)
    p = subprocess.run(["rsync", "-a", "--delete", "--checksum",
                        os.path.join(src, ""), os.path.join(live, "")],
                       capture_output=True, text=True)
    if p.returncode:
        raise Abort(f"rsync live advance exit {p.returncode}: {p.stderr.strip()}")


def drop_caches(cmd):
    if not cmd:
        return False
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode:
        raise Abort(f"cache drop failed ({p.returncode}): {p.stderr.strip()}")
    return True


def _first(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, cwd=CODE_ROOT).stdout.strip()
    except OSError as e:
        return f"error: {e}"


def _proc(path, key):
    try:
        with open(path) as f:
            for line in f:
                if line.startswith(key):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return None


def environment(cfg, data_root):
    u = os.uname()
    du = shutil.disk_usage(data_root)
    return {
        "kernel": f"{u.sysname} {u.release} {u.version}",
        "machine": u.machine,
        "hostname": u.nodename,
        "platform": platform.platform(),
        "cpu_model": _proc("/proc/cpuinfo", "model name"),
        "cpu_count": os.cpu_count(),
        "mem_total": _proc("/proc/meminfo", "MemTotal"),
        "python": sys.version,
        "rsync": _first(["rsync", "--version"]).splitlines()[0],
        "git_commit": _first(["git", "rev-parse", "HEAD"]),
        "git_branch": _first(["git", "rev-parse", "--abbrev-ref", "HEAD"]),
        "git_dirty": bool(_first(["git", "status", "--porcelain"])),
        "disk": cfg.get("disk"),
        "disk_total_bytes": du.total,
        "disk_free_bytes_at_start": du.free,
        "config": cfg,
    }
