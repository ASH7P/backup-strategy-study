import configparser
import csv
import hashlib
import io
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

from .common import (EXT_JITTER, concentration_branches, depth_of, is_synthetic, mtime_for, parent_of, read_json,
                     scan_tree, tree_digest)
from .versions import footprint_targets, structural_counts, transitions

COMPARED = ("type", "mode", "mtime_ns", "size", "sha256", "target")


class Report:
    def __init__(self, subject):
        self.subject, self.checks = subject, []

    def check(self, name, ok, detail=None, level="error"):
        self.checks.append({"check": name, "passed": bool(ok), "level": level, "detail": detail})
        return bool(ok)

    def warn(self, name, ok, detail=None):
        return self.check(name, ok, detail, "warning")

    @property
    def passed(self):
        return all(c["passed"] for c in self.checks if c["level"] == "error")

    def to_dict(self):
        failed = [c for c in self.checks if not c["passed"] and c["level"] == "error"]
        warnings = [c for c in self.checks if not c["passed"] and c["level"] == "warning"]
        return {"subject": self.subject, "status": "pass" if self.passed else "fail",
                "checks_run": len(self.checks), "failed": failed, "warnings": warnings, "checks": self.checks}


def _few(items, n=20):
    items = sorted(items)
    return items[:n] + ([f"... {len(items) - n} more"] if len(items) > n else [])


def _files(scan):
    return {p: e for p, e in scan.items() if e["type"] == "file"}


def _same(a, b):
    return all(a.get(k) == b.get(k) for k in COMPARED)


def content_problem(path, ext):
    data = Path(path).read_bytes()
    if not data:
        return "empty"
    if not any(data[:4096]):
        return "leading 4 KiB are zero"
    if ext == ".bin":
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "not UTF-8"
    try:
        if ext == ".json":
            json.loads(text)
        elif ext == ".csv":
            widths = {len(r) for r in csv.reader(io.StringIO(text, newline=""))}
            if len(widths) != 1:
                return f"CSV row widths {sorted(widths)}"
        elif ext == ".cfg":
            configparser.ConfigParser(interpolation=None).read_string(text)
    except Exception as exc:
        return f"{type(exc).__name__}: {str(exc)[:150]}"
    return None


def _check_content(r, name, root, paths):
    bad = []
    for p in paths:
        problem = content_problem(Path(root) / p, Path(p).suffix)
        if problem:
            bad.append(f"{p}: {problem}")
    r.check(name, not bad, _few(bad) if bad else f"{len(paths)} files parsed")


def _check_physical(r, label, scan):
    linked = [p for p, e in _files(scan).items() if e["nlink"] != 1]
    sparse = [p for p, e in _files(scan).items() if e["size"] > 4096 and e["blocks"] * 512 < e["size"]]
    r.check(f"{label}.no_hard_links", not linked, _few(linked) if linked else None)
    r.check(f"{label}.no_sparse_files", not sparse, _few(sparse) if sparse else None)


def _classify_simple(ds, files):
    groups = sorted(ds["size_groups"], key=lambda g: g["min_bytes"])
    ordered = sorted(files, key=lambda p: (files[p]["size"], p))
    out, pos = {}, 0
    for g in groups:
        for p in ordered[pos:pos + g["count"]]:
            out[p] = g["name"]
        pos += g["count"]
    return out, {g["name"]: g["name"] for g in groups}


def _classify_mixed(ds, files):
    rules = []
    for g in ds["size_groups"]:
        res = g.get("reserved_concentration_files")
        if res:
            rules.append((f"{g['name']}_reserved", g["name"], res["extension"], res["size_each_bytes"]))
        rem = g.get("remaining_files")
        if rem:
            rules.append((f"{g['name']}_remaining", g["name"], rem["extension"], None))
        else:
            for e in g["extensions"]:
                rules.append((g["name"], g["name"], e, None))
    out, group_of_class = {}, {}
    for name, group, _, _ in rules:
        group_of_class[name] = group
    for p, e in files.items():
        ext = Path(p).suffix
        for name, group, r_ext, size in rules:
            if ext == r_ext and (size is None or e["size"] == size):
                out[p] = name
                break
        else:
            out[p] = "unclassified"
    return out, group_of_class


def _table_check(r, name, table, recorded, rows, cols):
    total = sum(rows.values())
    r.check(f"{name}.matches_generation_info", table == recorded, {"observed": table, "recorded": recorded})
    bad = []
    for row, row_n in rows.items():
        for col, col_n in cols.items():
            ideal = row_n * col_n / total
            if abs(table.get(row, {}).get(col, 0) - ideal) > max(1.0, EXT_JITTER * ideal):
                bad.append(f"{row}/{col}: {table.get(row, {}).get(col, 0)} vs ideal {ideal:.1f}")
    r.check(f"{name}.within_jitter_bound", not bad, bad or None)


def check_synthetic_v0(cfg, key, scan, info, root, r):
    ds = cfg["datasets"][key]
    topo = ds["directory_topology"]
    t0 = mtime_for(cfg, "V0")
    files = _files(scan)
    dirs = {p for p, e in scan.items() if e["type"] == "directory" and p}
    r.check("v0.no_symlinks", not any(e["type"] == "symlink" for e in scan.values()))
    r.check("v0.file_count", len(files) == ds["v0_file_count"], len(files))
    total = sum(e["size"] for e in files.values())
    r.check("v0.total_bytes", total == ds["v0_total_bytes"], total)
    want_ext = ds.get("file_types") or ds["file_type_counts"]
    got_ext = dict(Counter(Path(p).suffix for p in files))
    r.check("v0.extension_counts", got_ext == want_ext, got_ext)
    bad_mode = [p for p, e in scan.items() if e["mode"] != (0o755 if e["type"] == "directory" else 0o644)]
    r.check("v0.modes_0644_0755", not bad_mode, _few(bad_mode) if bad_mode else None)
    bad_mtime = [p for p, e in scan.items() if e["mtime_ns"] != t0]
    r.check("v0.mtimes_fixed_epoch", not bad_mtime, _few(bad_mtime) if bad_mtime else t0)
    leaves = {parent_of(p) for p in files}
    full_depth = {d for d in dirs if depth_of(d) == topo["directory_depth"]}
    r.check("v0.directory_count", len(dirs) == topo["directory_count_excluding_root"], len(dirs))
    r.check("v0.directory_depth", max(map(depth_of, dirs)) == topo["directory_depth"])
    r.check("v0.files_only_in_full_depth_leaves", leaves == full_depth, len(leaves))
    expected_leaves = topo.get("leaf_directory_count") or topo["top_level_directories"] * topo["leaf_directories_per_top_level"]
    r.check("v0.leaf_directory_count", len(leaves) == expected_leaves, len(leaves))
    per_leaf = Counter(parent_of(p) for p in files)
    r.check("v0.files_per_leaf", set(per_leaf.values()) == {topo["files_per_leaf_directory"]}, sorted(set(per_leaf.values())))

    simple = "file_types" in ds
    cls, group_of_class = (_classify_simple if simple else _classify_mixed)(ds, files)
    r.check("v0.all_files_classified", "unclassified" not in cls.values())
    for g in ds["size_groups"]:
        members = [p for p, c in cls.items() if group_of_class.get(c) == g["name"]]
        sizes = [files[p]["size"] for p in members]
        r.check(f"v0.group.{g['name']}.count", len(members) == g["count"], len(members))
        r.check(f"v0.group.{g['name']}.bytes", sum(sizes) == g["group_total_bytes"], sum(sizes))
        shared_max = simple and any(o["min_bytes"] == g["max_bytes"] for o in ds["size_groups"])
        r.check(f"v0.group.{g['name']}.range",
                all(g["min_bytes"] <= s <= g["max_bytes"] and not (shared_max and s == g["max_bytes"]) for s in sizes),
                [min(sizes, default=None), max(sizes, default=None), "max exclusive" if shared_max else "max inclusive"])
        if not simple:
            res, rem = g.get("reserved_concentration_files"), g.get("remaining_files")
            if res:
                rs = [files[p]["size"] for p, c in cls.items() if c == f"{g['name']}_reserved"]
                r.check(f"v0.group.{g['name']}.reserved", len(rs) == res["count"] and sum(rs) == res["total_bytes"],
                        [len(rs), sum(rs)])
            exact = (rem or g).get("exact_size_allocation")
            cname = f"{g['name']}_remaining" if rem else g["name"]
            cs = [files[p]["size"] for p, c in cls.items() if c == cname]
            if exact:
                want = {a["size_each_bytes"]: a["count"] for a in exact}
                r.check(f"v0.group.{cname}.exact_sizes", dict(Counter(cs)) == want, dict(Counter(cs)))
            elif rem:
                r.check(f"v0.group.{cname}.range_and_bytes",
                        all(rem["min_bytes"] <= s <= rem["max_bytes"] for s in cs) and sum(cs) == rem["group_total_bytes"],
                        [min(cs, default=None), max(cs, default=None), sum(cs)])

    leaves_sorted = sorted(leaves)
    class_names = sorted(set(cls.values()))
    counts = {c: Counter(parent_of(p) for p, x in cls.items() if x == c) for c in class_names}
    uneven = []
    for c in class_names:
        n = sum(counts[c].values())
        lo, hi = n // len(leaves), -(-n // len(leaves))
        vals = [counts[c].get(l, 0) for l in leaves_sorted]
        if not all(lo <= v <= hi for v in vals):
            uneven.append(f"{c}: per-leaf {sorted(set(vals))}")
    r.check("v0.classes_spread_evenly_over_leaves", not uneven, uneven or None)

    if simple:
        rows = {g["name"]: g["count"] for g in ds["size_groups"]}
        table = {g: {e: 0 for e in ds["file_types"]} for g in rows}
        for p, g in cls.items():
            table[g][Path(p).suffix] += 1
        _table_check(r, "v0.group_by_extension", table, info["tables"]["group_by_extension"]["table"], rows, ds["file_types"])
        pld = ds.get("per_leaf_distribution", {})
        for g in rows:
            want = pld.get(f"{g}_files_per_leaf")
            if want is None:
                continue
            vals = sorted({counts[g].get(l, 0) for l in leaves_sorted})
            r.check(f"v0.per_leaf.{g}", vals == (sorted(want) if isinstance(want, list) else [want]), vals)
    else:
        ld = ds["leaf_distribution"]
        for g in ds["size_groups"]:
            spec = ld.get(f"{g['name']}_files_per_leaf")
            per = Counter(parent_of(p) for p, c in cls.items() if group_of_class.get(c) == g["name"])
            vals = [per.get(l, 0) for l in leaves_sorted]
            if isinstance(spec, int):
                r.check(f"v0.per_leaf.{g['name']}", set(vals) == {spec}, sorted(set(vals)))
            elif isinstance(spec, str):
                got = sorted((v, vals.count(v)) for v in set(vals))
                want = sorted((int(a), int(b)) for a, b in re.findall(r"(\d+) in (\d+) leaves", spec))
                r.check(f"v0.per_leaf.{g['name']}", got == want, got)
            if "exact_size_allocation" in g:
                rows = {str(a["size_each_bytes"]): a["count"] for a in g["exact_size_allocation"]}
                cols = {e: ds["file_type_counts"][e] for e in g["extensions"]}
                table = {s: {e: 0 for e in cols} for s in rows}
                for p, c in cls.items():
                    if c == g["name"]:
                        table[str(files[p]["size"])][Path(p).suffix] += 1
                _table_check(r, f"v0.{g['name']}_size_by_extension", table,
                             info["tables"][f"{g['name']}_size_by_extension"]["table"], rows, cols)
        for res_cls in [c for c in class_names if c.endswith("_reserved")]:
            n = sum(counts[res_cls].values())
            r.check(f"v0.{res_cls}.distinct_or_even_leaves",
                    max(counts[res_cls].values()) - min(counts[res_cls].get(l, 0) for l in leaves_sorted) <= 1, n)
    _check_content(r, "v0.content_valid_for_extension", root, sorted(files))
    return cls


def check_repo_v0(cfg, key, scan, info, clone_dir, r):
    ds = cfg["datasets"][key]
    t0 = mtime_for(cfg, "V0")
    files = _files(scan)
    links = {p: e for p, e in scan.items() if e["type"] == "symlink"}
    src = info["source"]
    r.check("v0.no_git_directory", not any(p == ".git" or p.startswith(".git/") or "/.git/" in f"/{p}/" for p in scan))
    r.check("v0.file_count_matches_generation_info", len(files) == src["regular_file_count"], len(files))
    r.warn("v0.file_count_matches_spec_expectation", len(files) == ds["expected_regular_file_count"],
           {"measured": len(files), "expected": ds["expected_regular_file_count"]})
    mib = sum(e["size"] for e in files.values()) / 2**20
    r.warn("v0.size_close_to_spec_approximation", abs(mib - ds["expected_tree_size_mib_approx"]) <= 0.01 * ds["expected_tree_size_mib_approx"],
           {"measured_mib": round(mib, 3), "expected_mib": ds["expected_tree_size_mib_approx"]})
    bad_mtime = [p for p, e in scan.items() if e["mtime_ns"] != t0]
    r.check("v0.mtimes_fixed_epoch", not bad_mtime, _few(bad_mtime) if bad_mtime else t0)
    bad_dir = [p for p, e in scan.items() if e["type"] == "directory" and e["mode"] != 0o755]
    r.check("v0.directory_modes_0755", not bad_dir, _few(bad_dir) if bad_dir else None)
    if not Path(clone_dir).exists():
        r.check("v0.git_cross_check", False, f"source clone {clone_dir} is missing")
        return
    head = subprocess.run(["git", "-C", str(clone_dir), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    r.check("v0.clone_head_is_pinned_commit", head == ds["commit_sha"], head)
    raw = subprocess.run(["git", "-C", str(clone_dir), "ls-tree", "-r", "-z", "--full-tree", ds["commit_sha"]],
                         capture_output=True, check=True).stdout
    tracked = {}
    for rec in raw.split(b"\0"):
        if rec:
            meta, path = rec.split(b"\t", 1)
            mode, typ, sha = meta.decode().split()
            tracked[path.decode("utf-8", "surrogateescape")] = (mode, typ, sha)
    r.check("v0.no_gitlinks", not any(t == "commit" for _, t, _ in tracked.values()))
    present = set(files) | set(links)
    r.check("v0.path_set_equals_tracked_tree", present == set(tracked),
            {"missing": _few(set(tracked) - present), "extra": _few(present - set(tracked))})
    mismatched = []
    for p, (mode, _, sha) in tracked.items():
        if p in files:
            blob = (Path(info["_v0_dir"]) / p).read_bytes()
            want_mode = 0o755 if mode == "100755" else 0o644
            if mode == "120000" or files[p]["mode"] != want_mode or hashlib.sha1(b"blob %d\0" % len(blob) + blob).hexdigest() != sha:
                mismatched.append(p)
        elif p in links:
            target = links[p]["target"].encode("utf-8", "surrogateescape")
            if mode != "120000" or hashlib.sha1(b"blob %d\0" % len(target) + target).hexdigest() != sha:
                mismatched.append(p)
    r.check("v0.content_modes_and_links_match_git_objects", not mismatched, _few(mismatched) if mismatched else len(tracked))


def check_transition(cfg, key, prev_label, label, prev, new, log, r):
    synthetic = is_synthetic(cfg, key)
    t = mtime_for(cfg, label)
    name = f"{prev_label}_to_{label}"
    ops = log["operations"]
    mods = {o["path"]: o for o in ops if o["op"] == "modify"}
    adds = {o["path"]: o for o in ops if o["op"] == "add"}
    dels = {o["path"]: o for o in ops if o["op"] == "delete"}
    rens = {o["source"]: o for o in ops if o["op"] == "rename"}
    ren_dst = {o["destination"]: o for o in rens.values()}
    prev_nd = {p for p, e in prev.items() if e["type"] != "directory"}
    new_nd = {p for p, e in new.items() if e["type"] != "directory"}
    expected = (prev_nd - set(dels) - set(rens)) | set(adds) | set(ren_dst)
    r.check(f"{name}.path_set", new_nd == expected,
            {"unexpected": _few(new_nd - expected), "missing": _few(expected - new_nd)})
    r.check(f"{name}.directory_set_unchanged",
            {p for p, e in prev.items() if e["type"] == "directory"} == {p for p, e in new.items() if e["type"] == "directory"})
    bad = []
    for p, o in mods.items():
        a, b = prev.get(p), new.get(p)
        if not (a and b and a["size"] == b["size"] == o["size_bytes"] and o["sha256_before"] == a["sha256"]
                and o["sha256_after"] == b["sha256"] and a["sha256"] != b["sha256"] and b["mtime_ns"] == t
                and a["mode"] == b["mode"]):
            bad.append(p)
    r.check(f"{name}.modifications", not bad, _few(bad) if bad else len(mods))
    bad = []
    for p, o in adds.items():
        b, d = new.get(p), dels.get(o["paired_delete_path"])
        gone = prev.get(o["paired_delete_path"])
        if not (b and p not in prev and d and gone and d["paired_add_path"] == p and b["size"] == o["size_bytes"] == gone["size"]
                and b["sha256"] == o["sha256_after"] != gone["sha256"] and Path(p).suffix == Path(d["path"]).suffix
                and parent_of(p) == parent_of(d["path"]) and b["mtime_ns"] == t and (not synthetic or b["mode"] == 0o644)):
            bad.append(p)
    r.check(f"{name}.additions_paired_with_deletions", not bad and len(adds) == len(dels), _few(bad) if bad else len(adds))
    bad = [p for p, o in dels.items() if not (p in prev and p not in new and prev[p]["sha256"] == o["sha256_before"])]
    r.check(f"{name}.deletions", not bad, _few(bad) if bad else len(dels))
    bad = []
    for s, o in rens.items():
        a, b = prev.get(s), new.get(o["destination"])
        if not (a and b and s not in new and o["destination"] not in prev and parent_of(s) == parent_of(o["destination"])
                and _same({**a}, {**b}) and a["sha256"] == o["sha256"]):
            bad.append(s)
    r.check(f"{name}.renames", not bad, _few(bad) if bad else len(rens))
    touched_ops = set(mods) | set(adds) | set(ren_dst)
    drift = [p for p in new_nd - touched_ops if not _same(prev[p], new[p])]
    r.check(f"{name}.unchanged_entries_identical", not drift, _few(drift) if drift else len(new_nd - touched_ops))
    touched = {parent_of(p) for p in list(adds) + list(dels) + list(rens) + list(ren_dst)}
    r.check(f"{name}.logged_directory_updates", sorted(touched) == log["directories_mtime_updated"])
    bad = [p for p, e in new.items() if e["type"] == "directory"
           and (e["mtime_ns"] != (t if p in touched else prev[p]["mtime_ns"]) or e["mode"] != prev[p]["mode"])]
    r.check(f"{name}.directory_metadata", not bad, _few(bad) if bad else len(touched))
    if synthetic:
        pf, nf = _files(prev), _files(new)
        r.check(f"{name}.file_count_constant", len(pf) == len(nf), [len(pf), len(nf)])
        r.check(f"{name}.total_bytes_constant", sum(e["size"] for e in pf.values()) == sum(e["size"] for e in nf.values()))
        want = structural_counts(cfg, log["v0_regular_file_count"]) if key in cfg["structural_changes"]["applies_to"] else {"add": 0, "delete": 0, "rename": 0}
        r.check(f"{name}.structural_counts", (len(adds), len(dels), len(rens)) == (want["add"], want["delete"], want["rename"]),
                [len(adds), len(dels), len(rens)])
    else:
        r.check(f"{name}.no_structural_operations", not (adds or dels or rens))
    return set(mods), set(adds), set(dels), set(rens), set(ren_dst)


def check_branch(cfg, key, branch, v0, scan, log, reserved, r):
    b = cfg["datasets"][key]["concentration_experiment"]["branches"][branch]
    t = mtime_for(cfg, branch)
    ops = log["operations"]
    mods = {o["path"] for o in ops if o["op"] == "modify"}
    r.check(f"{branch}.only_modifications", all(o["op"] == "modify" for o in ops))
    r.check(f"{branch}.modified_set_is_reserved_set", mods == reserved, [len(mods), len(reserved)])
    sizes = [v0[p]["size"] for p in mods if p in v0]
    r.check(f"{branch}.count_and_bytes", len(mods) == b["files_modified"] and sum(sizes) == b["selected_total_bytes"]
            and set(sizes) == {b["selected_file_size_each_bytes"]}, [len(mods), sum(sizes)])
    bad = [p for p in mods if not (p in scan and scan[p]["size"] == v0[p]["size"] and scan[p]["sha256"] != v0[p]["sha256"]
                                    and scan[p]["mtime_ns"] == t)]
    r.check(f"{branch}.modified_files", not bad, _few(bad) if bad else None)
    r.check(f"{branch}.same_paths_as_v0", set(scan) == set(v0))
    drift = [p for p in set(v0) - mods if p in scan and not _same(v0[p], scan[p])]
    r.check(f"{branch}.everything_else_identical_to_v0", not drift, _few(drift) if drift else None)
    r.check(f"{branch}.footprint_logged", log["footprint_actual_cumulative_bytes"] == sum(sizes))
    _check_content(r, f"{branch}.content_valid", log["_root"], sorted(mods))


def validate_dataset(cfg, key, ds_dir, meta_dir, clone_dir=None):
    from .common import log as say

    ds_dir, meta_dir = Path(ds_dir), Path(meta_dir)
    r = Report(key)
    info = read_json(meta_dir / "generation_info.json")
    versions = cfg["versioning"]["versions"]
    scans = {}
    for v in versions:
        say(f"  validate: scanning {v}")
        scans[v] = scan_tree(ds_dir / v)
        _check_physical(r, v, scans[v])
    r.check("v0.tree_digest_unchanged", tree_digest(scans["V0"]) == info["snapshots"]["V0"]["tree_digest"])
    for v in versions:
        r.check(f"{v}.tree_digest_matches_generation_info", tree_digest(scans[v]) == info["snapshots"][v]["tree_digest"])
    if is_synthetic(cfg, key):
        cls = check_synthetic_v0(cfg, key, scans["V0"], info, ds_dir / "V0", r)
    else:
        info["_v0_dir"] = str(ds_dir / "V0")
        check_repo_v0(cfg, key, scans["V0"], info, clone_dir, r)
        cls = {}
    v0_files = _files(scans["V0"])
    v0_total = sum(e["size"] for e in v0_files.values())
    targets, tol = footprint_targets(cfg, key, v0_total)
    all_mods, all_struct, cum = set(), set(), 0
    for prev_label, label in transitions(cfg):
        lg = read_json(meta_dir / "changes" / f"{prev_label}_to_{label}.json")
        mods, adds, dels, rens, ren_dst = check_transition(cfg, key, prev_label, label, scans[prev_label], scans[label], lg, r)
        name = f"{prev_label}_to_{label}"
        r.check(f"{name}.modified_files_are_untouched_v0_files", mods <= set(v0_files) and not mods & (all_mods | all_struct))
        r.check(f"{name}.structural_sources_are_untouched_v0_files",
                (dels | rens) <= set(v0_files) and not (dels | rens) & (all_mods | all_struct | mods))
        all_mods |= mods
        all_struct |= dels | rens
        new_bytes = sum(v0_files[p]["size"] for p in mods if p in v0_files)
        cum += new_bytes
        r.check(f"{name}.footprint_within_tolerance", abs(cum - targets[label]) <= tol,
                {"target": targets[label], "actual": cum, "tolerance": tol})
        r.check(f"{name}.footprint_logged", lg["footprint_actual_cumulative_bytes"] == cum
                and lg["footprint_newly_selected_bytes"] == new_bytes and lg["footprint_target_cumulative_bytes"] == targets[label])
        changed = sorted(mods | adds)
        if is_synthetic(cfg, key):
            _check_content(r, f"{name}.changed_content_valid", ds_dir / label, changed)
    reserved_all = {p for p, c in cls.items() if c.endswith("_reserved")}
    if reserved_all:
        r.check("reserved_files_untouched_by_main_chain", not reserved_all & (all_mods | all_struct))
    branches = concentration_branches(cfg, key)
    if branches:
        ds = cfg["datasets"][key]
        for branch in branches:
            b = ds["concentration_experiment"]["branches"][branch]
            reserved = {p for p in reserved_all if v0_files[p]["size"] == b["selected_file_size_each_bytes"]}
            bdir = ds_dir / "concentration" / branch
            say(f"  validate: scanning concentration/{branch}")
            scan = scan_tree(bdir)
            _check_physical(r, branch, scan)
            lg = read_json(meta_dir / "changes" / f"concentration_{branch}.json")
            lg["_root"] = bdir
            check_branch(cfg, key, branch, scans["V0"], scan, lg, reserved, r)
            r.check(f"{branch}.tree_digest_matches_generation_info",
                    tree_digest(scan) == info["snapshots"][f"concentration/{branch}"]["tree_digest"])
    return r


def compare_trees(a_dir, b_dir):
    a, b = scan_tree(a_dir), scan_tree(b_dir)
    diffs = sorted(p for p in set(a) | set(b) if p not in a or p not in b or not _same(a[p], b[p]))
    return diffs, len(a)


def strip_volatile(obj):
    if isinstance(obj, dict):
        return {k: strip_volatile(v) for k, v in obj.items() if k != "run"}
    if isinstance(obj, list):
        return [strip_volatile(v) for v in obj]
    return obj
