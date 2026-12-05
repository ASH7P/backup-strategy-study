import os
import shutil

from .common import StopCondition, apply_dir_metadata, mtime_for, scan_tree, write_json
from .content import write_bytes

NAME = "manifest_change_detection_edge_cases"

CSV_V0 = b"id,item,quantity\n1,alpha,10\n2,beta,20\n3,gamma,30\n"
CSV_V1 = b"id,item,quantity\n1,alpha,10\n2,beta,21\n3,gamma,30\n"

V0_FILES = {
    "control.txt": (b"Unchanged control file.\n", 0o644),
    "data/modify_same_size.csv": (CSV_V0, 0o644),
    "data/perm_only.sh": (b"#!/bin/sh\necho permission-only change\n", 0o644),
    "data/touch_only.txt": (b"Timestamp-only change.\n", 0o644),
    "docs/rename_src.md": (b"# Renamed document\n\nContent is unique within the fixture.\n", 0o644),
    "docs/delete_me.txt": (b"This file is deleted in V1.\n", 0o644),
    "links/target_a.txt": (b"Symlink target A.\n", 0o644),
    "links/target_b.txt": (b"Symlink target B.\n", 0o644),
}
DIRS = ("data", "docs", "links")
ADDED_FILE = ("docs/added.txt", b"This file is added in V1.\n")
EMPTY_DIR = "docs/empty_dir"
LINK = ("links/current", "target_a.txt", "target_b.txt")
RENAME = ("docs/rename_src.md", "docs/rename_dst.md")


def _build_v0(root, t0):
    state = {"": {"type": "directory", "mode": 0o755, "mtime_ns": t0}}
    root.mkdir(parents=True)
    for d in DIRS:
        (root / d).mkdir()
        state[d] = {"type": "directory", "mode": 0o755, "mtime_ns": t0}
    for rel, (data, mode) in V0_FILES.items():
        write_bytes(root / rel, data, mode, t0)
    os.symlink(LINK[1], root / LINK[0])
    os.utime(root / LINK[0], ns=(t0, t0), follow_symlinks=False)
    apply_dir_metadata(root, state)


def _build_v1(root, t0, t1):
    state = {"": {"type": "directory", "mode": 0o755, "mtime_ns": t0},
             "data": {"type": "directory", "mode": 0o755, "mtime_ns": t0},
             "docs": {"type": "directory", "mode": 0o755, "mtime_ns": t1},
             "links": {"type": "directory", "mode": 0o755, "mtime_ns": t1},
             EMPTY_DIR: {"type": "directory", "mode": 0o755, "mtime_ns": t1}}
    root.mkdir(parents=True)
    for d in DIRS + (EMPTY_DIR,):
        (root / d).mkdir()
    for rel, (data, mode) in V0_FILES.items():
        if rel == "docs/delete_me.txt":
            continue
        dst = RENAME[1] if rel == RENAME[0] else rel
        if rel == "data/modify_same_size.csv":
            write_bytes(root / dst, CSV_V1, mode, t1)
        elif rel == "data/perm_only.sh":
            write_bytes(root / dst, data, 0o755, t0)
        elif rel == "data/touch_only.txt":
            write_bytes(root / dst, data, mode, t1)
        else:
            write_bytes(root / dst, data, mode, t0)
    write_bytes(root / ADDED_FILE[0], ADDED_FILE[1], 0o644, t1)
    os.symlink(LINK[2], root / LINK[0])
    os.utime(root / LINK[0], ns=(t1, t1), follow_symlinks=False)
    apply_dir_metadata(root, state)


def _attrs(e):
    keys = {"file": ("size", "sha256", "mode", "mtime_ns"), "directory": ("mode", "mtime_ns"),
            "symlink": ("target", "mode", "mtime_ns")}[e["type"]]
    return {("size_bytes" if k == "size" else k): e[k] for k in keys}


def _changed_fields(a, b):
    keys = ("size", "sha256", "target", "mode", "mtime_ns")
    return [("size_bytes" if k == "size" else k) for k in keys if a.get(k) != b.get(k)]


def expected_changes(s0, s1):
    def entry(path, change, before=None, after=None, **extra):
        e = {"path": path, "type": (after or before)["type"], "change": change, **extra}
        if before is not None and after is not None:
            e["changed_fields"] = _changed_fields(before, after)
        if before is not None:
            e["before"] = _attrs(before)
        if after is not None:
            e["after"] = _attrs(after)
        return e

    changes = [
        entry(ADDED_FILE[0], "added", after=s1[ADDED_FILE[0]]),
        entry(EMPTY_DIR, "added", after=s1[EMPTY_DIR]),
        entry("docs/delete_me.txt", "deleted", before=s0["docs/delete_me.txt"]),
        entry("data/modify_same_size.csv", "modified", s0["data/modify_same_size.csv"], s1["data/modify_same_size.csv"]),
        entry(LINK[0], "modified", s0[LINK[0]], s1[LINK[0]]),
        entry(RENAME[1], "renamed", s0[RENAME[0]], s1[RENAME[1]], source=RENAME[0]),
        entry("data/perm_only.sh", "metadata_only", s0["data/perm_only.sh"], s1["data/perm_only.sh"]),
        entry("data/touch_only.txt", "metadata_only", s0["data/touch_only.txt"], s1["data/touch_only.txt"]),
        entry("docs", "metadata_only", s0["docs"], s1["docs"]),
        entry("links", "metadata_only", s0["links"], s1["links"]),
    ]
    listed = {c["path"] for c in changes} | {RENAME[0]}
    unchanged = [{"path": p, "type": s0[p]["type"]} for p in sorted(s0) if p and p not in listed]
    summary = {k: sum(c["change"] == k for c in changes) for k in ("added", "deleted", "modified", "renamed", "metadata_only")}
    summary["unchanged"] = len(unchanged)
    return {"schema_version": 1, "fixture": NAME, "from_version": "V0", "to_version": "V1",
            "summary": summary, "changes": changes, "unchanged": unchanged}


def verify_fixture(root, expected):
    problems = []
    s0, s1 = scan_tree(root / "V0"), scan_tree(root / "V1")
    for scan in (s0, s1):
        for e in scan.values():
            e.pop("nlink", None)
            e.pop("blocks", None)
    by_path = {c["path"]: c for c in expected["changes"]}
    for p in sorted((set(s0) | set(s1)) - {""}):
        a, b = s0.get(p), s1.get(p)
        if a and b:
            fields = _changed_fields(a, b) if a["type"] == b["type"] else ["type"]
            actual = "unchanged" if not fields else (
                "metadata_only" if set(fields) <= {"mode", "mtime_ns"} else "modified")
        else:
            actual = "added" if b else "deleted"
        if p == RENAME[0]:
            ok = actual == "deleted"
        elif p == RENAME[1]:
            c = by_path[p]
            ok = (actual == "added" and a is None and s0[RENAME[0]]["sha256"] == b["sha256"]
                  and _changed_fields(s0[RENAME[0]], b) == [] and c["changed_fields"] == [])
            hashes = [e.get("sha256") for scan in (s0, s1) for e in scan.values() if e["type"] == "file"]
            ok = ok and hashes.count(b["sha256"]) == 2
        elif p in by_path:
            c = by_path[p]
            ok = c["change"] == actual and c.get("changed_fields", fields if a and b else None) == (fields if a and b else None)
            if a is not None:
                ok = ok and c.get("before") == _attrs(a)
            if b is not None:
                ok = ok and c.get("after") == _attrs(b)
        else:
            ok = actual == "unchanged" and {"path": p, "type": a["type"]} in expected["unchanged"]
        if not ok:
            problems.append(f"{p}: observed {actual}, expected entry {by_path.get(p)}")
    if s0[""] != s1[""]:
        problems.append("root directory differs between V0 and V1")
    return problems


def build(cfg, layout, discard_incomplete=False):
    final = layout.fixtures / NAME
    tmp = layout.fixtures / f".build_{NAME}"
    if final.exists():
        raise StopCondition(f"{final} already exists; remove it explicitly to regenerate")
    if tmp.exists():
        if not discard_incomplete:
            raise StopCondition(f"incomplete build {tmp} exists; rerun with --discard-incomplete-build")
        shutil.rmtree(tmp)
    t0, t1 = mtime_for(cfg, "V0"), mtime_for(cfg, "V1")
    _build_v0(tmp / "V0", t0)
    _build_v1(tmp / "V1", t0, t1)
    s0, s1 = scan_tree(tmp / "V0"), scan_tree(tmp / "V1")
    expected = expected_changes(s0, s1)
    write_json(tmp / "expected_changes.json", expected)
    problems = verify_fixture(tmp, expected)
    if problems:
        raise StopCondition("fixture self-check failed:\n" + "\n".join(problems))
    os.rename(tmp, final)
    return final, expected
