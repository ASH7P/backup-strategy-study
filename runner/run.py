import csv
import os
import shutil
import time

from runner.common import (Abort, advance_live, drop_caches, engine, environment, iso, log,
                           order_for, read_json, remove, tree_bytes, utc, verify, write_json)

COLUMNS = [
    "run_id", "seq", "ts_start", "ts_end", "dataset", "branch", "rep", "strategy", "order_pos",
    "order_seed", "op", "gen", "chain_depth", "scan_seconds", "transfer_seconds",
    "total_seconds", "bytes_copied", "file_count_copied", "deletion_count",
    "repo_bytes_apparent", "repo_bytes_allocated", "manifests_bytes_apparent",
    "manifests_bytes_allocated", "added", "deleted", "modified", "renamed", "metadata_only",
    "live_advance_seconds", "verify_pass", "verify_failures", "verify_seconds",
    "cache_dropped", "notes",
]
DETECTION = ("added", "deleted", "modified", "renamed", "metadata_only")
GB = 1024**3


class Runner:
    def __init__(self, cfg):
        self.cfg = cfg
        self.data_root = cfg["data_root"]
        self.datasets = os.path.join(self.data_root, "datasets")
        self.work = os.path.join(self.data_root, "work")
        self.results = os.path.join(self.data_root, cfg["results_dir"])
        self.csv_path = os.path.join(self.results, "results.csv")
        self.progress_path = os.path.join(self.results, "progress.json")
        self.env_path = os.path.join(self.results, "env.json")
        self.run_id = utc().strftime("%Y%m%dT%H%M%S.%fZ")[:-4] + "Z"
        self.min_free = cfg["min_free_gb"] * GB
        self.sizes = {}
        os.makedirs(self.results, exist_ok=True)
        os.makedirs(self.work, exist_ok=True)
        self.seq = self._init_csv()
        self.progress = read_json(self.progress_path, {"completed": {}})

    def _init_csv(self):
        if not os.path.exists(self.csv_path):
            with open(self.csv_path, "w", newline="") as f:
                csv.writer(f).writerow(COLUMNS)
            return 0
        with open(self.csv_path, newline="") as f:
            reader = csv.reader(f)
            header = next(reader, None)
            if header != COLUMNS:
                raise Abort(f"{self.csv_path} has different columns; not appending")
            return max((int(r[1]) for r in reader if r), default=0)

    def _append(self, rows):
        with open(self.csv_path, "a", newline="") as f:
            w = csv.DictWriter(f, COLUMNS)
            w.writerows(rows)
            f.flush()
            os.fsync(f.fileno())

    def _env(self, **kw):
        env = read_json(self.env_path, {})
        entry = env.setdefault(self.run_id, {})
        entry.update(kw)
        write_json(env, self.env_path)

    def paths(self, s, label):
        return {k: os.path.join(self.work, k, s, label)
                for k in ("repo", "state", "manifests", "restore")}

    @staticmethod
    def label(dataset, branch):
        return dataset if branch == "main" else f"{dataset}_{branch}"

    def steps(self, dataset, branch):
        if branch == "main":
            names = ["V0", "V1", "V2", "V3"]
        else:
            names = ["V0", f"concentration/{branch}"]
        return [os.path.join(self.datasets, dataset, n) for n in names]

    def _dataset_bytes(self, src):
        if src not in self.sizes:
            self.sizes[src] = tree_bytes(src)[0]
        return self.sizes[src]

    def _check_free(self, need=0, what=""):
        free = shutil.disk_usage(self.work).free
        if free - need < self.min_free:
            raise Abort(f"disk check failed{what}: free {free / GB:.1f} GB, "
                        f"need {need / GB:.1f} GB + {self.min_free / GB:.0f} GB reserve")
        return free

    def run(self):
        units = [(u["dataset"], u.get("branch", "main")) for u in self.cfg["units"]]
        reps = self.cfg["repetitions"]
        self._env(start=iso(utc()), outcome="running",
                  **environment(self.cfg, self.data_root))
        log(step="start", run_id=self.run_id, seq=self.seq,
            completed=len(self.progress["completed"]))
        try:
            for dataset, branch in units:
                for rep in range(1, reps + 1):
                    key = f"{dataset}/{branch}/rep{rep}"
                    if key in self.progress["completed"]:
                        log(step="skip", unit=key)
                        continue
                    n = self.unit(dataset, branch, rep)
                    self.progress["completed"][key] = {"run_id": self.run_id,
                                                       "ts_end": iso(utc()), "rows": n}
                    write_json(self.progress, self.progress_path)
                    log(step="unit_done", unit=key, rows=n)
                if self.cfg["cleanup_finished"]:
                    self.cleanup_label(dataset, branch)
        except Abort as e:
            log(step="abort", error=str(e))
            self._env(end=iso(utc()), outcome=f"aborted: {e}")
            return 1
        except BaseException as e:
            self._env(end=iso(utc()), outcome=f"interrupted: {type(e).__name__}: {e}")
            raise
        self._env(end=iso(utc()), outcome="complete")
        log(step="done", run_id=self.run_id, seq=self.seq)
        return 0

    def cleanup_label(self, dataset, branch):
        label = self.label(dataset, branch)
        for s in self.cfg["strategies"]:
            for p in self.paths(s, label).values():
                remove(p)
        remove(os.path.join(self.work, "live", label))

    def _row(self, **kw):
        self.seq += 1
        row = dict.fromkeys(COLUMNS, "")
        row.update(run_id=self.run_id, seq=self.seq, **kw)
        return row

    def unit(self, dataset, branch, rep):
        label = self.label(dataset, branch)
        steps = self.steps(dataset, branch)
        strategies = self.cfg["strategies"]
        order_seed, order = order_for(self.cfg["seed"], strategies, dataset, branch, rep)
        raw = os.path.join(self.results, "raw", self.run_id, dataset, branch, f"rep{rep}")
        live = os.path.join(self.work, "live", label)
        log(step="unit_start", dataset=dataset, branch=branch, rep=rep, order=order,
            order_seed=order_seed)
        for s in strategies:
            for p in self.paths(s, label).values():
                remove(p)
        need = self.cfg["space_factor"] * max(self._dataset_bytes(src) for src in steps)
        free = self._check_free(need, " before unit")
        log(step="disk_check", free_gb=round(free / GB, 2), need_gb=round(need / GB, 2))

        base = dict(dataset=dataset, branch=branch, rep=rep, order_seed=order_seed)
        rows = []
        for k, src in enumerate(steps):
            t = time.perf_counter()
            advance_live(src, live)
            advance = time.perf_counter() - t
            notes = ""
            if rep == 1:
                v = verify(live, src, os.path.join(raw, f"live_gen{k}_verify.json"))
                if not v["pass"]:
                    raise Abort(f"live copy differs from {src}: {v['counts']}")
                notes = "live verified"
            log(step="live_advanced", gen=k, src=src, seconds=advance, verified=rep == 1)
            for pos, s in enumerate(order, 1):
                p = self.paths(s, label)
                self._check_free(what=f" before {s} backup gen {k}")
                dropped = drop_caches(self.cfg["drop_caches_cmd"])
                st, t0, t1 = engine("engine.backup", strategy=s, source=live, repo=p["repo"],
                                    state=p["state"], manifests=p["manifests"], gen=k)
                write_json(st, os.path.join(raw, f"{s}_backup_gen{k}.json"))
                ra, rb = tree_bytes(p["repo"])
                ma, mb = tree_bytes(p["manifests"])
                det = st["detection"]
                rows.append(self._row(
                    **base, ts_start=iso(t0), ts_end=iso(t1), strategy=s, order_pos=pos,
                    op="backup", gen=k, scan_seconds=st["scan_seconds"],
                    transfer_seconds=st["transfer_seconds"],
                    total_seconds=st["scan_seconds"] + st["transfer_seconds"],
                    bytes_copied=st["bytes_copied"], file_count_copied=st["file_count_copied"],
                    deletion_count=st["deletion_count"], repo_bytes_apparent=ra,
                    repo_bytes_allocated=rb, manifests_bytes_apparent=ma,
                    manifests_bytes_allocated=mb, **{d: det.get(d, 0) for d in DETECTION},
                    live_advance_seconds=advance if pos == 1 else "",
                    cache_dropped=dropped, notes=notes if pos == 1 else ""))
                log(step="backup", strategy=s, gen=k, scan=st["scan_seconds"],
                    transfer=st["transfer_seconds"], bytes_copied=st["bytes_copied"],
                    repo_bytes=ra, manifests_bytes=ma)

        for k, src in enumerate(steps):
            for pos, s in enumerate(order, 1):
                p = self.paths(s, label)
                target = os.path.join(p["restore"], f"gen{k}")
                os.makedirs(target)
                dropped = drop_caches(self.cfg["drop_caches_cmd"])
                st, t0, t1 = engine("engine.recovery", strategy=s, repo=p["repo"], gen=k,
                                    target=target)
                write_json(st, os.path.join(raw, f"{s}_restore_gen{k}.json"))
                v = verify(target, src, os.path.join(raw, f"{s}_restore_gen{k}_verify.json"))
                if not v["pass"]:
                    raise Abort(f"{s} restore gen {k} differs from {src}: {v['counts']}")
                shutil.rmtree(target)
                rows.append(self._row(
                    **base, ts_start=iso(t0), ts_end=iso(t1), strategy=s, order_pos=pos,
                    op="restore", gen=k, chain_depth=st["chain_depth"],
                    scan_seconds=st["scan_seconds"], transfer_seconds=st["transfer_seconds"],
                    total_seconds=st["scan_seconds"] + st["transfer_seconds"],
                    bytes_copied=st["bytes_copied"], file_count_copied=st["file_count_copied"],
                    deletion_count=st["deletions_applied"], verify_pass=v["pass"],
                    verify_failures=v["failures"], verify_seconds=v["seconds"],
                    cache_dropped=dropped))
                log(step="restore", strategy=s, gen=k, scan=st["scan_seconds"],
                    transfer=st["transfer_seconds"], verify_seconds=v["seconds"])

        self._append(rows)
        return len(rows)


def run(cfg):
    return Runner(cfg).run()
