import os
import shutil
from pathlib import Path

from .common import (REPO_TOLERANCE_FRACTION, StopCondition, apply_dir_metadata, depth_of, fraction_of,
                     is_synthetic, parent_of, rng_for, round_half_up, seed_bytes)
from .content import mutate_bytes, write_bytes, write_file


def transitions(cfg):
    v = cfg["versioning"]["versions"]
    return list(zip(v[:-1], v[1:]))


def structural_counts(cfg, n_files):
    pt = cfg["structural_changes"]["per_transition"]
    return {"add": fraction_of(pt["additions_fraction"], n_files),
            "delete": fraction_of(pt["deletions_fraction"], n_files),
            "rename": fraction_of(pt["renames_fraction"], n_files)}


def plan_structural(cfg, key, ds_id, v0_state, protected):
    steps = [b for _, b in transitions(cfg)]
    sc = cfg["structural_changes"]
    if key not in sc["applies_to"]:
        return {v: {"delete": [], "rename": []} for v in steps}, {"add": 0, "delete": 0, "rename": 0}
    files = sorted(p for p, e in v0_state.items() if e["type"] == "file")
    counts = structural_counts(cfg, len(files))
    if sc["additions_equal_deletions"] and counts["add"] != counts["delete"]:
        raise StopCondition(f"{key}: additions {counts['add']} != deletions {counts['delete']}")
    eligible = [p for p in files if p not in protected]
    rng_for(cfg, ds_id, "", "structural_selection").shuffle(eligible)
    per = counts["delete"] + counts["rename"]
    if per * len(steps) > len(eligible):
        raise StopCondition(f"{key}: not enough unprotected files for disjoint structural operations")
    plan, pos = {}, 0
    for v in steps:
        dels = eligible[pos:pos + counts["delete"]]
        pos += counts["delete"]
        rens = eligible[pos:pos + counts["rename"]]
        pos += counts["rename"]
        plan[v] = {"delete": dels, "rename": rens}
    return plan, counts


def footprint_targets(cfg, key, v0_total):
    vc = cfg["versioning"]
    if is_synthetic(cfg, key):
        tol = vc["synthetic_footprint_tolerance_bytes"]
    else:
        tol = max(vc["repository_footprint_tolerance_bytes"], round_half_up(REPO_TOLERANCE_FRACTION * v0_total))
    targets = {v: fraction_of(frac, v0_total) for v, frac in vc["footprint_levels"].items()}
    return targets, tol


def select_modifications(cfg, key, ds_id, v0_state, excluded):
    files = {p: e for p, e in v0_state.items() if e["type"] == "file"}
    v0_total = sum(e["size"] for e in files.values())
    targets, tol = footprint_targets(cfg, key, v0_total)
    pool = sorted(p for p, e in files.items() if p not in excluded and e["size"] > 0)
    rng_for(cfg, ds_id, "", "footprint_selection").shuffle(pool)
    selections, cum, used = {}, 0, set()
    for _, v in transitions(cfg):
        lo, hi = targets[v] - tol, targets[v] + tol
        chosen = []
        for p in pool:
            if cum >= lo:
                break
            if p in used:
                continue
            size = files[p]["size"]
            if cum + size <= hi:
                chosen.append(p)
                used.add(p)
                cum += size
        if not lo <= cum <= hi:
            raise StopCondition(f"{key} {v}: footprint {cum} cannot be brought within {targets[v]} +/- {tol}")
        selections[v] = chosen
    return selections, targets, tol, v0_total


class Namer:
    def __init__(self, prefix, start, taken):
        self.prefix, self.idx, self.taken = prefix, start, taken

    def new(self, parent, ext):
        while True:
            self.idx += 1
            path = f"{parent}/{self.prefix}_{self.idx:06d}{ext}" if parent else f"{self.prefix}_{self.idx:06d}{ext}"
            if path not in self.taken:
                self.taken.add(path)
                return path


class Writer:
    def __init__(self, cfg, ds_id, synthetic):
        self.cfg, self.ds_id, self.synthetic = cfg, ds_id, synthetic

    def modify(self, rel, src, dst, entry, role, mtime):
        seed = seed_bytes(self.cfg, self.ds_id, rel, role)
        if self.synthetic:
            return write_file(dst, Path(rel).suffix, entry["size"], seed, entry["mode"], mtime)
        data = Path(src).read_bytes()
        new = mutate_bytes(data, seed)
        if len(new) != len(data):
            raise StopCondition(f"{rel}: mutation changed the size")
        return write_bytes(dst, new, entry["mode"], mtime)

    def add(self, rel, dst, size, role, mtime):
        return write_file(dst, Path(rel).suffix, size, seed_bytes(self.cfg, self.ds_id, rel, role), 0o644, mtime)


def _copy(src, dst, entry):
    shutil.copyfile(src, dst, follow_symlinks=False)
    os.chmod(dst, entry["mode"])
    os.utime(dst, ns=(entry["mtime_ns"], entry["mtime_ns"]))


def build_snapshot(prev_dir, new_dir, prev_state, mtime, writer, role, modify=(), deletes=(), renames=(), adds=()):
    new_dir.mkdir(parents=True)
    dirs = sorted((p for p, e in prev_state.items() if e["type"] == "directory" and p), key=lambda p: (depth_of(p), p))
    for d in dirs:
        (new_dir / d).mkdir()
    deleted, moved, modified = set(deletes), dict(renames), set(modify)
    new_state, ops = {}, []
    for p in sorted(prev_state):
        e = prev_state[p]
        if e["type"] == "directory" or p in deleted:
            continue
        dst = moved.get(p, p)
        src_full, dst_full = prev_dir / p, new_dir / dst
        if e["type"] == "symlink":
            os.symlink(e["target"], dst_full)
            os.utime(dst_full, ns=(e["mtime_ns"], e["mtime_ns"]), follow_symlinks=False)
            new_state[dst] = dict(e)
        elif p in modified:
            sha = writer.modify(p, src_full, dst_full, e, role, mtime)
            if sha == e["sha256"]:
                raise StopCondition(f"{p}: modification did not change SHA-256")
            new_state[dst] = {**e, "sha256": sha, "mtime_ns": mtime}
            ops.append({"op": "modify", "path": p, "size_bytes": e["size"],
                        "sha256_before": e["sha256"], "sha256_after": sha})
        else:
            _copy(src_full, dst_full, e)
            new_state[dst] = dict(e)
    for src, dst in renames:
        e = prev_state[src]
        ops.append({"op": "rename", "source": src, "destination": dst, "size_bytes": e["size"], "sha256": e["sha256"]})
    for a in adds:
        gone = prev_state[a["paired_delete"]]
        sha = writer.add(a["path"], new_dir / a["path"], a["size"], f"add:{role}", mtime)
        if sha == gone["sha256"]:
            raise StopCondition(f"{a['path']}: added content duplicates the deleted file")
        new_state[a["path"]] = {"type": "file", "size": a["size"], "sha256": sha, "mode": 0o644, "mtime_ns": mtime}
        ops.append({"op": "add", "path": a["path"], "size_bytes": a["size"], "sha256_after": sha,
                    "paired_delete_path": a["paired_delete"]})
        ops.append({"op": "delete", "path": a["paired_delete"], "size_bytes": gone["size"],
                    "sha256_before": gone["sha256"], "paired_add_path": a["path"]})
    touched = {parent_of(p) for p in deleted} | {parent_of(a["path"]) for a in adds}
    touched |= {parent_of(s) for s, _ in renames} | {parent_of(d) for _, d in renames}
    for d in [""] + dirs:
        new_state[d] = {**prev_state[d], "mtime_ns": mtime if d in touched else prev_state[d]["mtime_ns"]}
    apply_dir_metadata(new_dir, new_state)
    return new_state, ops, sorted(touched)
