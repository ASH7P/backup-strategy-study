from .alloc import allocate_sizes, deal_to_leaves, jittered_table
from .common import EXT_JITTER, StopCondition, apply_dir_metadata, log, rng_for, seed_bytes
from .content import write_file

PREFIX = {"document_heavy": "doc", "small_files": "rec", "mixed": "item"}
LEVEL_NAMES = ("region", "site", "host", "service", "day", "shard", "part", "unit")


def leaf_dirs(topo):
    if "fanout_by_level" in topo:
        paths = [""]
        for level, fan in enumerate(topo["fanout_by_level"]):
            paths = [f"{p}/{LEVEL_NAMES[level]}_{i:02d}".lstrip("/") for p in paths for i in range(fan)]
        return paths
    if "groups_per_top_level" in topo:
        return [f"area_{a + 1:02d}/group_{g + 1:02d}/leaf_{x + 1}"
                for a in range(topo["top_level_directories"])
                for g in range(topo["groups_per_top_level"])
                for x in range(topo["leaf_directories_per_group"])]
    return [f"category_{a + 1:02d}/folder_{f + 1:02d}"
            for a in range(topo["top_level_directories"])
            for f in range(topo["leaf_directories_per_top_level"])]


def all_dirs(leaves):
    out = set()
    for leaf in leaves:
        parts = leaf.split("/")
        for i in range(1, len(parts) + 1):
            out.add("/".join(parts[:i]))
    return out


def _branch_for(ds, spec):
    for name, b in ds["concentration_experiment"]["branches"].items():
        if b["files_modified"] == spec["count"] and b["selected_file_size_each_bytes"] == spec["size_each_bytes"]:
            return name
    raise StopCondition(f"reserved files {spec} match no concentration branch")


def _cls(name, group, items, reserved=None):
    return {"name": name, "group": group, "items": items, "reserved": reserved}


def build_classes(cfg, key, ds_id):
    ds = cfg["datasets"][key]

    def rng(role):
        return rng_for(cfg, ds_id, "", role)

    classes, tables = [], {}
    if "file_types" in ds:
        rows = {g["name"]: g["count"] for g in ds["size_groups"]}
        table, ideal = jittered_table(rng("ext_table"), rows, ds["file_types"], EXT_JITTER)
        tables["group_by_extension"] = {"table": table, "ideal": ideal, "jitter_fraction": EXT_JITTER}
        mins = {g["min_bytes"] for g in ds["size_groups"]}
        for g in ds["size_groups"]:
            sizes = allocate_sizes(rng(f"sizes:{g['name']}"), g["count"], g["min_bytes"], g["max_bytes"],
                                   g["group_total_bytes"], f"{key}/{g['name']}", exclusive_max=g["max_bytes"] in mins)
            exts = [e for e, n in table[g["name"]].items() for _ in range(n)]
            rng(f"exts:{g['name']}").shuffle(exts)
            classes.append(_cls(g["name"], g["name"], list(zip(sizes, exts))))
    else:
        for g in ds["size_groups"]:
            res = g.get("reserved_concentration_files")
            if res:
                classes.append(_cls(f"{g['name']}_reserved", g["name"],
                                    [(res["size_each_bytes"], res["extension"])] * res["count"], _branch_for(ds, res)))
            rem = g.get("remaining_files")
            if rem:
                if "exact_size_allocation" in rem:
                    sizes = [a["size_each_bytes"] for a in rem["exact_size_allocation"] for _ in range(a["count"])]
                else:
                    sizes = allocate_sizes(rng(f"sizes:{g['name']}_remaining"), rem["count"], rem["min_bytes"],
                                           rem["max_bytes"], rem["group_total_bytes"], f"{key}/{g['name']}_remaining")
                classes.append(_cls(f"{g['name']}_remaining", g["name"], [(s, rem["extension"]) for s in sizes]))
            elif "exact_size_allocation" in g:
                rows = {str(a["size_each_bytes"]): a["count"] for a in g["exact_size_allocation"]}
                cols = {e: ds["file_type_counts"][e] for e in g["extensions"]}
                table, ideal = jittered_table(rng(f"ext_table:{g['name']}"), rows, cols, EXT_JITTER)
                tables[f"{g['name']}_size_by_extension"] = {"table": table, "ideal": ideal, "jitter_fraction": EXT_JITTER}
                items = [(int(s), e) for s, row in table.items() for e, n in row.items() for _ in range(n)]
                classes.append(_cls(g["name"], g["name"], items))
    for c in classes:
        rng(f"order:{c['name']}").shuffle(c["items"])
    return classes, tables


def plan_v0(cfg, key, ds_id):
    ds = cfg["datasets"][key]
    topo = ds["directory_topology"]
    classes, tables = build_classes(cfg, key, ds_id)
    leaves = leaf_dirs(topo)
    per_leaf = deal_to_leaves(rng_for(cfg, ds_id, "", "leaf_dealing"), len(leaves),
                              [(c["name"], len(c["items"])) for c in classes])
    fpl = topo["files_per_leaf_directory"]
    bad = [leaves[i] for i, counts in enumerate(per_leaf) if sum(counts.values()) != fpl]
    if bad:
        raise StopCondition(f"{key}: {len(bad)} leaves would not hold exactly {fpl} files, e.g. {bad[0]}")
    pools = {c["name"]: iter(c["items"]) for c in classes}
    files, idx = [], 0
    for li, leaf in enumerate(leaves):
        slots = []
        for c in classes:
            for _ in range(per_leaf[li][c["name"]]):
                size, ext = next(pools[c["name"]])
                slots.append((c, size, ext))
        rng_for(cfg, ds_id, leaf, "leaf_order").shuffle(slots)
        for c, size, ext in slots:
            idx += 1
            files.append({"path": f"{leaf}/{PREFIX[key]}_{idx:06d}{ext}", "size": size, "ext": ext,
                          "group": c["group"], "class": c["name"], "reserved": c["reserved"]})
    return {"files": files, "dirs": sorted(all_dirs(leaves)), "tables": tables}


def write_v0(cfg, ds_id, plan, v0_dir, t0):
    v0_dir.mkdir(parents=True)
    state = {"": {"type": "directory", "mode": 0o755, "mtime_ns": t0}}
    for d in plan["dirs"]:
        (v0_dir / d).mkdir(parents=True, exist_ok=True)
        state[d] = {"type": "directory", "mode": 0o755, "mtime_ns": t0}
    n = len(plan["files"])
    for i, f in enumerate(plan["files"], 1):
        sha = write_file(v0_dir / f["path"], f["ext"], f["size"], seed_bytes(cfg, ds_id, f["path"], "v0"), 0o644, t0)
        state[f["path"]] = {"type": "file", "size": f["size"], "sha256": sha, "mode": 0o644, "mtime_ns": t0}
        if i % max(1, n // 10) == 0:
            log(f"  V0 {i}/{n} files")
    apply_dir_metadata(v0_dir, state)
    return state
