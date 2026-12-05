import os
import shutil
import time

from . import repos, synthetic
from .common import (StopCondition, code_revision, concentration_branches, dataset_dirname, disk_preflight, is_synthetic,
                     log, mtime_for, read_json, tool_versions, tree_digest, utc_now, write_json)
from .verify import check_synthetic_v0, Report, validate_dataset
from .versions import Namer, Writer, build_snapshot, plan_structural, select_modifications, transitions

DATASET_IDS_FIELD = "id"


def estimate_bytes(cfg, key):
    ds = cfg["datasets"][key]
    snaps = len(cfg["versioning"]["versions"]) + len(concentration_branches(cfg, key))
    if is_synthetic(cfg, key):
        per = ds["v0_total_bytes"] + 4096 * (ds["v0_file_count"] + ds["directory_topology"]["directory_count_excluding_root"])
        return per * snaps
    per = int(ds["expected_tree_size_mib_approx"] * 2**20 * 1.25) + 4096 * ds["expected_regular_file_count"]
    return per * (snaps + 2)


def _dataset_id(cfg, key):
    return cfg["datasets"][key][DATASET_IDS_FIELD]


def _snapshot_summary(state):
    files = [e for e in state.values() if e["type"] == "file"]
    return {"regular_file_count": len(files), "total_bytes": sum(e["size"] for e in files),
            "directory_count_excluding_root": sum(1 for p, e in state.items() if e["type"] == "directory" and p),
            "symlink_count": sum(1 for e in state.values() if e["type"] == "symlink"),
            "tree_digest": tree_digest(state)}


def _change_log(cfg, key, from_v, to_v, ops, touched, mtime, target, actual, new_bytes, tol, v0_count):
    counts = {k: sum(o["op"] == k for o in ops) for k in ("modify", "add", "delete", "rename")}
    return {"schema_version": 1, "dataset": key, "dataset_id": _dataset_id(cfg, key),
            "from_version": from_v, "to_version": to_v, "seed": cfg["project"]["seed"],
            "footprint_basis": cfg["versioning"]["footprint_basis"],
            "footprint_target_cumulative_bytes": target, "footprint_actual_cumulative_bytes": actual,
            "footprint_newly_selected_bytes": new_bytes, "footprint_tolerance_bytes": tol,
            "v0_regular_file_count": v0_count, "changed_mtime_ns": mtime,
            "directories_mtime_updated": touched, "counts": counts,
            "operations": sorted(ops, key=lambda o: (o["op"], o.get("path") or o.get("source")))}


def _prepare(path, discard):
    if path.exists():
        if not discard:
            raise StopCondition(f"incomplete build {path} exists; rerun with --discard-incomplete-build")
        shutil.rmtree(path)


def _update_registry(cfg, layout, key, name, info):
    path = layout.metadata / "dataset_registry.json"
    reg = read_json(path) if path.exists() else {"schema_version": 1, "spec_version": cfg["project"]["spec_version"],
                                                  "datasets": {}}
    reg["datasets"][name] = {"dataset": key, "dataset_id": _dataset_id(cfg, key), "kind": cfg["datasets"][key]["kind"],
                             "path": f"{cfg['output']['datasets_dir']}/{name}",
                             "versions": cfg["versioning"]["versions"],
                             "branches": [f"concentration/{b}" for b in concentration_branches(cfg, key)],
                             "generation_info": f"{cfg['output']['metadata_dir']}/{name}/generation_info.json",
                             "validation_report": f"{cfg['output']['validation_dir']}/{name}.json",
                             "snapshots": {k: v["tree_digest"] for k, v in info["snapshots"].items()}}
    reg["datasets"] = dict(sorted(reg["datasets"].items()))
    write_json(path, reg)


def generate_dataset(cfg, key, layout, config_path, discard_incomplete=False):
    started = time.time()
    timings = {}
    name = dataset_dirname(cfg, key)
    ds_id = _dataset_id(cfg, key)
    final, meta_final = layout.datasets / name, layout.metadata / name
    build, meta_build = layout.datasets / f".build_{name}", layout.metadata / f".build_{name}"
    for p in (final, meta_final):
        if p.exists():
            raise StopCondition(f"{p} already exists; existing outputs are never overwritten")
    _prepare(build, discard_incomplete)
    _prepare(meta_build, discard_incomplete)
    free = disk_preflight(layout.root, estimate_bytes(cfg, key))
    log(f"{key}: disk preflight ok ({free / 1e9:.1f} GB free, estimate {estimate_bytes(cfg, key) / 1e9:.2f} GB)")
    layout.root.mkdir(parents=True, exist_ok=True)
    cfg_copy = layout.root / "config.yaml"
    if cfg_copy.exists() and cfg_copy.read_bytes() != config_path.read_bytes():
        raise StopCondition(f"{cfg_copy} differs from {config_path}; refusing to mix configurations")
    if not cfg_copy.exists():
        shutil.copyfile(config_path, cfg_copy)
    build.mkdir(parents=True)
    (meta_build / "changes").mkdir(parents=True)
    t0 = mtime_for(cfg, "V0")
    synthetic_ds = is_synthetic(cfg, key)
    info = {"schema_version": 1, "dataset": key, "dataset_id": ds_id, "kind": cfg["datasets"][key]["kind"],
            "spec_version": cfg["project"]["spec_version"], "seed": cfg["project"]["seed"],
            "directory": name, "mtime_ns": {v: mtime_for(cfg, v) for v in cfg["versioning"]["versions"]},
            "snapshots": {}}

    t = time.time()
    log(f"{key}: building V0")
    if synthetic_ds:
        plan = synthetic.plan_v0(cfg, key, ds_id)
        v0 = synthetic.write_v0(cfg, ds_id, plan, build / "V0", t0)
        info["tables"] = plan["tables"]
        protected = {f["path"] for f in plan["files"] if f["reserved"]}
        prefix, start = synthetic.PREFIX[key], len(plan["files"])
    else:
        clone = layout.repo_clone(cfg, key)
        src = repos.acquire(cfg, key, clone)
        v0 = repos.copy_tracked_tree(clone, src["entries"], build / "V0", t0)
        regular = [e for e in v0.values() if e["type"] == "file"]
        info["source"] = {k: src[k] for k in ("repository_url", "release_tag", "tag_object", "commit_sha", "gitmodules_present")}
        info["source"].update({"tracked_entries": len(src["entries"]), "regular_file_count": len(regular),
                               "symlink_count": sum(e["type"] == "symlink" for e in v0.values()),
                               "total_bytes": sum(e["size"] for e in regular),
                               "expected_regular_file_count": cfg["datasets"][key]["expected_regular_file_count"],
                               "expected_tree_size_mib_approx": cfg["datasets"][key]["expected_tree_size_mib_approx"],
                               "copy_method": "clean detached checkout at the pinned tag; tracked paths from git ls-files"})
        protected, prefix, start = set(), None, 0
    info["snapshots"]["V0"] = _snapshot_summary(v0)
    timings["V0"] = round(time.time() - t, 2)

    if synthetic_ds:
        r = Report(f"{key}/V0")
        from .common import scan_tree
        check_synthetic_v0(cfg, key, scan_tree(build / "V0"), info, build / "V0", r)
        if not r.passed:
            failed = [c["check"] for c in r.to_dict()["failed"]]
            raise StopCondition(f"{key}: V0 failed baseline checks before versioning: {failed}")
        log(f"{key}: V0 baseline checks passed ({len(r.checks)} checks)")

    v0_files = {p for p, e in v0.items() if e["type"] == "file"}
    struct_plan, struct_counts = plan_structural(cfg, key, ds_id, v0, protected)
    struct_paths = {p for v in struct_plan.values() for k in ("delete", "rename") for p in v[k]}
    selections, targets, tol, v0_total = select_modifications(cfg, key, ds_id, v0, protected | struct_paths)
    info["structural_counts_per_transition"] = struct_counts
    info["footprint"] = {"basis": cfg["versioning"]["footprint_basis"], "v0_total_bytes": v0_total,
                         "targets_cumulative": targets, "tolerance_bytes": tol}
    namer = Namer(prefix, start, set(v0)) if prefix else None
    writer = Writer(cfg, ds_id, synthetic_ds)
    state, cum = v0, 0
    for prev_label, label in transitions(cfg):
        t = time.time()
        log(f"{key}: building {label}")
        adds, renames = [], []
        for p in struct_plan[label]["delete"]:
            ext = os.path.splitext(p)[1]
            adds.append({"path": namer.new(p.rsplit("/", 1)[0], ext), "size": state[p]["size"], "paired_delete": p})
        for p in struct_plan[label]["rename"]:
            renames.append((p, namer.new(p.rsplit("/", 1)[0], os.path.splitext(p)[1])))
        mtime = mtime_for(cfg, label)
        new_state, ops, touched = build_snapshot(build / prev_label, build / label, state, mtime, writer, label,
                                                 modify=selections[label], deletes=struct_plan[label]["delete"],
                                                 renames=renames, adds=adds)
        new_bytes = sum(v0[p]["size"] for p in selections[label])
        cum += new_bytes
        write_json(meta_build / "changes" / f"{prev_label}_to_{label}.json",
                   _change_log(cfg, key, prev_label, label, ops, touched, mtime, targets[label], cum, new_bytes, tol,
                               len(v0_files)))
        info["snapshots"][label] = _snapshot_summary(new_state)
        state = new_state
        timings[label] = round(time.time() - t, 2)

    for branch in concentration_branches(cfg, key):
        t = time.time()
        b = cfg["datasets"][key]["concentration_experiment"]["branches"][branch]
        log(f"{key}: building concentration/{branch}")
        reserved = sorted(p for p in protected if v0[p]["size"] == b["selected_file_size_each_bytes"])
        mtime = mtime_for(cfg, branch)
        bstate, ops, touched = build_snapshot(build / "V0", build / "concentration" / branch, v0, mtime, writer,
                                              f"concentration:{branch}", modify=reserved)
        actual = sum(v0[p]["size"] for p in reserved)
        lg = _change_log(cfg, key, "V0", f"concentration/{branch}", ops, touched, mtime, b["selected_total_bytes"],
                         actual, actual, 0, len(v0_files))
        write_json(meta_build / "changes" / f"concentration_{branch}.json", lg)
        info["snapshots"][f"concentration/{branch}"] = _snapshot_summary(bstate)
        timings[f"concentration/{branch}"] = round(time.time() - t, 2)
    if concentration_branches(cfg, key):
        os.chmod(build / "concentration", 0o755)
        os.utime(build / "concentration", ns=(t0, t0))

    info["run"] = {"generated_at": utc_now(), "tool_versions": tool_versions(), "code_revision": code_revision(),
                   "generation_seconds": timings}
    write_json(meta_build / "generation_info.json", info)

    t = time.time()
    log(f"{key}: validating")
    report = validate_dataset(cfg, key, build, meta_build, layout.repo_clone(cfg, key))
    timings["validation"] = round(time.time() - t, 2)
    rep = report.to_dict()
    rep["run"] = {"validated_at": utc_now(), "target": f"{cfg['output']['datasets_dir']}/{name}",
                  "validation_seconds": timings["validation"]}
    write_json(layout.validation / f"{name}.json", rep)
    if not report.passed:
        raise StopCondition(f"{key}: validation failed ({len(rep['failed'])} checks); build kept at {build}. "
                            f"Report: {layout.validation / (name + '.json')}")
    os.chmod(build, 0o755)
    os.utime(build, ns=(t0, t0))
    os.rename(build, final)
    os.rename(meta_build, meta_final)
    info["run"]["total_seconds"] = round(time.time() - started, 2)
    info["run"]["generation_seconds"] = timings
    write_json(meta_final / "generation_info.json", info)
    _update_registry(cfg, layout, key, name, info)
    log(f"{key}: done in {time.time() - started:.1f}s, {len(rep['warnings'])} warnings")
    return rep
