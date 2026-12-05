import hashlib
import json
import os
import random
import subprocess
import sys
import time
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = REPO_ROOT / "config.yaml"
SMALL_CONFIG = REPO_ROOT / "scripts" / "config_small.yaml"
SMALL_SUBDIR = Path("scratch") / "small"

DAY_NS = 86_400 * 10**9
RESERVE_BYTES = 5 * 10**9
BRANCH_OFFSET_DAYS = 10
REPO_TOLERANCE_FRACTION = Decimal("0.001")
EXT_JITTER = 0.05
GENERATION_ORDER = ("document_heavy", "mixed", "django", "spring_boot", "small_files")


class StopCondition(Exception):
    pass


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def load_config(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def round_half_up(value):
    return int(Decimal(value).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def fraction_of(fraction, n):
    return round_half_up(Decimal(str(fraction)) * n)


def seed_bytes(cfg, dataset_id, relpath, role):
    msg = f"{cfg['project']['seed']}|{dataset_id}|{relpath}|{role}".encode("utf-8", "surrogateescape")
    return hashlib.sha256(msg).digest()


def rng_for(cfg, dataset_id, relpath, role):
    return random.Random(int.from_bytes(seed_bytes(cfg, dataset_id, relpath, role), "big"))


def base_epoch_ns(cfg):
    d = datetime.strptime(cfg["project"]["selection_date"], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(d.timestamp()) * 10**9


def mtime_for(cfg, label):
    versions = cfg["versioning"]["versions"]
    offset = versions.index(label) if label in versions else BRANCH_OFFSET_DAYS
    return base_epoch_ns(cfg) + offset * DAY_NS


def is_synthetic(cfg, key):
    return cfg["datasets"][key]["kind"] == "synthetic"


def dataset_dirname(cfg, key):
    ds = cfg["datasets"][key]
    if ds["kind"] == "synthetic":
        return key
    return f"{key}_{ds['release_tag'].lstrip('v').replace('.', '_')}"


def concentration_branches(cfg, key):
    ds = cfg["datasets"][key]
    return list(ds.get("concentration_experiment", {}).get("branches", {}))


class Layout:
    def __init__(self, cfg, root):
        out = cfg["output"]
        self.root = Path(root)
        self.datasets = self.root / out["datasets_dir"]
        self.metadata = self.root / out["metadata_dir"]
        self.validation = self.root / out["validation_dir"]
        self.fixtures = self.root / out["fixtures_dir"]
        self.scratch = self.root / "scratch"

    def repo_clone(self, cfg, key):
        return self.scratch / "repo_sources" / dataset_dirname(cfg, key)


def resolve_root(main_cfg, out_root, small):
    if out_root:
        return Path(out_root)
    base = Path(main_cfg["project"]["base_dir"])
    return base / SMALL_SUBDIR if small else base


def parent_of(path):
    return path.rsplit("/", 1)[0] if "/" in path else ""


def depth_of(path):
    return path.count("/") + 1 if path else 0


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def scan_tree(root, hashes=True):
    import stat

    root = Path(root)
    st = os.lstat(root)
    out = {"": {"type": "directory", "mode": stat.S_IMODE(st.st_mode), "mtime_ns": st.st_mtime_ns}}
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
        for name in dirnames + filenames:
            full = os.path.join(dirpath, name)
            rel = f"{rel_dir}/{name}" if rel_dir else name
            st = os.lstat(full)
            mode = stat.S_IMODE(st.st_mode)
            if stat.S_ISDIR(st.st_mode):
                out[rel] = {"type": "directory", "mode": mode, "mtime_ns": st.st_mtime_ns}
            elif stat.S_ISLNK(st.st_mode):
                out[rel] = {"type": "symlink", "mode": mode, "mtime_ns": st.st_mtime_ns,
                            "target": os.readlink(full)}
            elif stat.S_ISREG(st.st_mode):
                out[rel] = {"type": "file", "mode": mode, "mtime_ns": st.st_mtime_ns, "size": st.st_size,
                            "sha256": sha256_file(full) if hashes else None,
                            "nlink": st.st_nlink, "blocks": st.st_blocks}
            else:
                raise StopCondition(f"unsupported file type at {full}")
    return out


def tree_digest(entries):
    h = hashlib.sha256()
    for path in sorted(entries):
        e = entries[path]
        fields = [path, e["type"], oct(e["mode"]), str(e["mtime_ns"]), str(e.get("size", "")),
                  e.get("sha256") or "", e.get("target") or ""]
        h.update("\0".join(fields).encode("utf-8", "surrogateescape") + b"\n")
    return h.hexdigest()


def apply_dir_metadata(root, state):
    dirs = [p for p, e in state.items() if e["type"] == "directory"]
    for p in sorted(dirs, key=lambda p: (-depth_of(p), p)):
        full = Path(root) / p if p else Path(root)
        os.chmod(full, state[p]["mode"])
        os.utime(full, ns=(state[p]["mtime_ns"], state[p]["mtime_ns"]))


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def free_bytes(path):
    p = Path(path)
    while not p.exists():
        p = p.parent
    st = os.statvfs(p)
    return st.f_bavail * st.f_frsize


def disk_preflight(path, need_bytes):
    free = free_bytes(path)
    if free - need_bytes < RESERVE_BYTES:
        raise StopCondition(
            f"disk preflight: {free / 1e9:.2f} GB free, operation needs up to {need_bytes / 1e9:.2f} GB, "
            f"which would leave less than {RESERVE_BYTES / 1e9:.0f} GB")
    return free


def _first_line(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.splitlines()[0].strip()
    except (OSError, subprocess.CalledProcessError, IndexError):
        return None


def tool_versions():
    return {"python": sys.version.split()[0], "pyyaml": yaml.__version__,
            "git": _first_line(["git", "--version"]), "rsync": _first_line(["rsync", "--version"])}


def code_revision():
    rev = _first_line(["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"])
    dirty = subprocess.run(["git", "-C", str(REPO_ROOT), "status", "--porcelain", "--untracked-files=no"],
                           capture_output=True, text=True).stdout.strip()
    return {"commit": rev, "dirty": bool(dirty)}


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
