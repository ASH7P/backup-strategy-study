import re

from .alloc import deal_to_leaves
from .common import REPO_TOLERANCE_FRACTION, fraction_of
from .synthetic import all_dirs, leaf_dirs
from .versions import structural_counts

REQUIRED_FALSE = ("hardlinks", "reflinks", "sparse_files", "follow_symlinks")


class Checker:
    def __init__(self):
        self.problems, self.facts = [], []

    def need(self, ok, msg):
        if not ok:
            self.problems.append(msg)
        return ok

    def fact(self, msg):
        self.facts.append(msg)


def _range_ok(c, label, n, lo, hi, total):
    c.need(lo <= hi, f"{label}: min {lo} > max {hi}")
    c.need(n * lo <= total <= n * hi, f"{label}: {n} files in [{lo}, {hi}] cannot total {total}")


def _topology(c, key, ds):
    topo = ds["directory_topology"]
    leaves = leaf_dirs(topo)
    dirs = all_dirs(leaves)
    depth = max(d.count("/") + 1 for d in dirs)
    c.need(len(dirs) == topo["directory_count_excluding_root"],
           f"{key}: topology yields {len(dirs)} directories, config says {topo['directory_count_excluding_root']}")
    c.need(depth == topo["directory_depth"], f"{key}: topology depth {depth} != {topo['directory_depth']}")
    if "leaf_directory_count" in topo:
        c.need(len(leaves) == topo["leaf_directory_count"], f"{key}: {len(leaves)} leaves != {topo['leaf_directory_count']}")
    c.need(len(leaves) * topo["files_per_leaf_directory"] == ds["v0_file_count"],
           f"{key}: {len(leaves)} leaves x {topo['files_per_leaf_directory']} != {ds['v0_file_count']} files")
    c.fact(f"{key}: {len(leaves)} leaves, {len(dirs)} directories, depth {depth}")
    return len(leaves)


def _dealing(c, key, n_leaves, fpl, classes):
    per_leaf = deal_to_leaves(__import__("random").Random(0), n_leaves, classes)
    c.need(all(sum(x.values()) == fpl for x in per_leaf),
           f"{key}: classes {classes} cannot be spread evenly with {fpl} files per leaf")
    return per_leaf


def _per_leaf_values(per_leaf, names):
    return sorted({sum(x[n] for n in names) for x in per_leaf})


def _check_simple(c, key, ds, n_leaves):
    groups = ds["size_groups"]
    c.need(sum(g["count"] for g in groups) == ds["v0_file_count"], f"{key}: group counts do not sum to v0_file_count")
    c.need(sum(g["group_total_bytes"] for g in groups) == ds["v0_total_bytes"], f"{key}: group budgets do not sum")
    c.need(sum(ds["file_types"].values()) == ds["v0_file_count"], f"{key}: extension counts do not sum")
    for g in groups:
        _range_ok(c, f"{key}/{g['name']}", g["count"], g["min_bytes"], g["max_bytes"], g["group_total_bytes"])
    per_leaf = _dealing(c, key, n_leaves, ds["directory_topology"]["files_per_leaf_directory"],
                        [(g["name"], g["count"]) for g in groups])
    pld = ds.get("per_leaf_distribution")
    if pld:
        for g in groups:
            want = pld.get(f"{g['name']}_files_per_leaf")
            want = sorted(want) if isinstance(want, list) else [want]
            c.need(_per_leaf_values(per_leaf, [g["name"]]) == want,
                   f"{key}: per-leaf {g['name']} counts {_per_leaf_values(per_leaf, [g['name']])} != {want}")


def _parse_in_leaves(text):
    return sorted((int(a), int(b)) for a, b in re.findall(r"(\d+) in (\d+) leaves", text))


def _check_mixed(c, key, ds, n_leaves, cfg):
    groups = ds["size_groups"]
    c.need(sum(g["count"] for g in groups) == ds["v0_file_count"], f"{key}: group counts do not sum")
    c.need(sum(g["group_total_bytes"] for g in groups) == ds["v0_total_bytes"], f"{key}: group budgets do not sum")
    c.need(sum(ds["file_type_counts"].values()) == ds["v0_file_count"], f"{key}: extension counts do not sum")
    ext_count, classes, reserved = {}, [], {}
    for g in groups:
        name, n, total = g["name"], 0, 0
        res = g.get("reserved_concentration_files")
        if res:
            c.need(res["count"] * res["size_each_bytes"] == res["total_bytes"], f"{key}/{name}: reserved total mismatch")
            c.need(g["min_bytes"] <= res["size_each_bytes"] <= g["max_bytes"], f"{key}/{name}: reserved size out of range")
            n, total = n + res["count"], total + res["total_bytes"]
            ext_count[res["extension"]] = ext_count.get(res["extension"], 0) + res["count"]
            classes.append((f"{name}_reserved", res["count"]))
            reserved[name] = res
        rem = g.get("remaining_files")
        exact = (rem or g).get("exact_size_allocation")
        if exact:
            cnt = sum(a["count"] for a in exact)
            tot = sum(a["count"] * a["size_each_bytes"] for a in exact)
            c.need(all(g["min_bytes"] <= a["size_each_bytes"] <= g["max_bytes"] for a in exact),
                   f"{key}/{name}: exact allocation size out of range")
        else:
            cnt, tot = rem["count"], rem["group_total_bytes"]
            _range_ok(c, f"{key}/{name}_remaining", cnt, rem["min_bytes"], rem["max_bytes"], tot)
            c.need(g["min_bytes"] <= rem["min_bytes"] and rem["max_bytes"] <= g["max_bytes"],
                   f"{key}/{name}: remaining range outside group range")
        if rem:
            c.need(rem["count"] == cnt, f"{key}/{name}: remaining count mismatch")
            c.need(rem.get("group_total_bytes", tot) == tot, f"{key}/{name}: remaining total mismatch")
            ext_count[rem["extension"]] = ext_count.get(rem["extension"], 0) + cnt
            classes.append((f"{name}_remaining", cnt))
        else:
            for e in g["extensions"]:
                ext_count[e] = ext_count.get(e, 0) + ds["file_type_counts"][e]
            c.need(sum(ds["file_type_counts"][e] for e in g["extensions"]) == cnt, f"{key}/{name}: extension split mismatch")
            classes.append((name, cnt))
        n, total = n + cnt, total + tot
        c.need(n == g["count"], f"{key}/{name}: subgroups hold {n} files, group says {g['count']}")
        c.need(total == g["group_total_bytes"], f"{key}/{name}: subgroups hold {total} bytes, group says {g['group_total_bytes']}")
    c.need(ext_count == ds["file_type_counts"], f"{key}: subgroup extensions {ext_count} != {ds['file_type_counts']}")
    per_leaf = _dealing(c, key, n_leaves, ds["directory_topology"]["files_per_leaf_directory"], classes)
    ld = ds["leaf_distribution"]
    by_group = {g["name"]: [n for n, _ in classes if n.startswith(g["name"])] for g in groups}
    for g in groups:
        spec = ld.get(f"{g['name']}_files_per_leaf")
        values = [sum(x[n] for n in by_group[g["name"]]) for x in per_leaf]
        if isinstance(spec, int):
            c.need(set(values) == {spec}, f"{key}: per-leaf {g['name']} counts {sorted(set(values))} != {spec}")
        elif isinstance(spec, str):
            got = sorted((v, values.count(v)) for v in set(values))
            c.need(got == _parse_in_leaves(spec), f"{key}: per-leaf {g['name']} distribution {got} != '{spec}'")
    branches = ds["concentration_experiment"]["branches"]
    v0_total = ds["v0_total_bytes"]
    for bname, b in branches.items():
        match = [r for r in reserved.values()
                 if r["count"] == b["files_modified"] and r["size_each_bytes"] == b["selected_file_size_each_bytes"]]
        c.need(len(match) == 1, f"{key}: branch {bname} matches {len(match)} reserved sets")
        c.need(b["files_modified"] * b["selected_file_size_each_bytes"] == b["selected_total_bytes"],
               f"{key}: branch {bname} total mismatch")
        c.fact(f"{key}: concentration {bname} = {b['files_modified']} x {b['selected_file_size_each_bytes']} = "
               f"{b['selected_total_bytes']} bytes ({b['selected_total_bytes'] / v0_total:.1%} of V0)")
    small = ld.get("concentration_small_files", "")
    m = re.search(r"(\d+) or (\d+) per leaf", small)
    res_names = [n for n, _ in classes if n.endswith("_reserved")]
    if m and res_names:
        vals = sorted({x[res_names[0]] for x in per_leaf})
        c.need(vals == sorted({int(m.group(1)), int(m.group(2))}), f"{key}: reserved small per-leaf {vals} != '{small}'")
    large = ld.get("concentration_large_files", "")
    m = re.search(r"(\d+) files in (\d+) different leaves", large)
    if m and len(res_names) > 1:
        vals = [x[res_names[1]] for x in per_leaf]
        c.need(max(vals) == 1 and sum(vals) == int(m.group(1)) == int(m.group(2)),
               f"{key}: reserved large files not in distinct leaves")
    return sum(r["total_bytes"] for r in reserved.values())


def check_config(cfg):
    c = Checker()
    p = cfg["project"]
    for k in REQUIRED_FALSE:
        c.need(p.get(k) is False, f"project.{k} must be false")
    c.need(isinstance(p.get("seed"), int), "project.seed must be an integer")
    c.need(p.get("bytes_per_gb") == 10**9, "project.bytes_per_gb must be 1000000000")
    vc = cfg["versioning"]
    c.need(vc["versions"] == ["V0", "V1", "V2", "V3"], f"versions {vc['versions']} != V0..V3")
    levels = [vc["footprint_levels"][v] for v in vc["versions"][1:]]
    c.need(all(0 < a < b < 1 for a, b in zip(levels, levels[1:])), "footprint levels must increase within (0, 1)")
    sc = cfg["structural_changes"]
    c.need(sc["rounding"] == "half_up", "only half_up rounding is implemented")
    c.need(not set(sc["applies_to"]) & set(sc["does_not_apply_to"]), "structural applies_to overlaps does_not_apply_to")
    for key, ds in cfg["datasets"].items():
        if ds["kind"] == "synthetic":
            n_leaves = _topology(c, key, ds)
            reserved_bytes = 0
            if "file_types" in ds:
                _check_simple(c, key, ds, n_leaves)
            else:
                reserved_bytes = _check_mixed(c, key, ds, n_leaves, cfg)
            counts = structural_counts(cfg, ds["v0_file_count"]) if key in sc["applies_to"] else None
            if counts:
                c.need(counts["add"] == counts["delete"], f"{key}: additions != deletions")
                c.fact(f"{key}: per transition add {counts['add']}, delete {counts['delete']}, rename {counts['rename']}")
            targets = {v: fraction_of(vc["footprint_levels"][v], ds["v0_total_bytes"]) for v in vc["versions"][1:]}
            c.fact(f"{key}: footprint targets {targets} +/- {vc['synthetic_footprint_tolerance_bytes']}")
            c.need(targets["V3"] + vc["synthetic_footprint_tolerance_bytes"] < ds["v0_total_bytes"] - reserved_bytes,
                   f"{key}: V3 footprint exceeds unreserved bytes")
        else:
            c.need(re.fullmatch(r"[0-9a-f]{40}", ds["commit_sha"] or "") is not None, f"{key}: commit_sha is not a full SHA-1")
            c.need(key not in sc["applies_to"], f"{key}: structural changes must not apply to repositories")
            approx = int(ds["expected_tree_size_mib_approx"] * 2**20)
            tol = max(vc["repository_footprint_tolerance_bytes"], round(REPO_TOLERANCE_FRACTION * approx))
            c.fact(f"{key}: tag {ds['release_tag']} commit {ds['commit_sha']}, ~{approx} bytes, tolerance ~{tol}")
    return c
