import csv
import json
import os
import shutil

from runner.common import (Abort, advance_live, engine, environment, iso, log, read_json,
                           remove, run_module, utc, verify, write_json)
from verify.tree import walk

COLUMNS = ["dataset", "strategy", "scenario", "gen", "restore_exit", "verify_pass",
           "failure_counts", "notes"]
SCENARIOS = ("F0", "F1", "F2", "F3", "F4")
VERSIONS = ("V0", "V1", "V2", "V3")


def corrupt(path):
    st = os.stat(path)
    with open(path, "r+b") as f:
        f.seek(st.st_size // 2)
        b = f.read(1)
        f.seek(st.st_size // 2)
        f.write(bytes([b[0] ^ 0xFF]))
        f.flush()
        os.fsync(f.fileno())
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    after = os.stat(path)
    if (after.st_size, after.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
        raise Abort(f"corruption changed size or mtime of {path}")


def _files(tree):
    return {p: e["sha256"] for p, e in tree.items() if e["type"] == "file" and e["size"] > 0}


def pick_f3(trees):
    v0, v1, v2, v3 = (_files(t) for t in trees)
    hits = sorted(p for p in v1 if p in v0 and v0[p] != v1[p]
                  and v2.get(p) == v1[p] and v3.get(p) == v1[p])
    if not hits:
        raise Abort("F3: no non-empty file modified in V0->V1 and identical in V1, V2, V3")
    return hits[0]


def pick_f4(trees):
    v2, v3 = _files(trees[2]), _files(trees[3])
    hits = sorted(p for p in v3 if v2.get(p) == v3[p])
    if not hits:
        raise Abort("F4: no non-empty file identical in V2 and V3")
    return hits[0]


class Failures:
    def __init__(self, cfg):
        self.cfg = cfg
        self.data_root = cfg["data_root"]
        self.datasets = os.path.join(self.data_root, "datasets")
        self.base = os.path.join(self.data_root, "work", "failure")
        self.results = os.path.join(self.data_root, cfg["results_dir"])
        self.csv_path = os.path.join(self.results, "failures.csv")
        self.progress_path = os.path.join(self.results, "failures_progress.json")
        self.env_path = os.path.join(self.results, "env.json")
        self.run_id = utc().strftime("%Y%m%dT%H%M%S.%fZ")[:-4] + "Z"
        self.raw = os.path.join(self.results, "failures_raw", self.run_id)
        os.makedirs(self.results, exist_ok=True)
        self._init_csv()
        self.progress = read_json(self.progress_path, {"completed": {}})
        self.picks = {}

    def _init_csv(self):
        if not os.path.exists(self.csv_path):
            with open(self.csv_path, "w", newline="") as f:
                csv.writer(f).writerow(COLUMNS)
            return
        with open(self.csv_path, newline="") as f:
            if next(csv.reader(f), None) != COLUMNS:
                raise Abort(f"{self.csv_path} has different columns; not appending")

    def _env(self, **kw):
        env = read_json(self.env_path, {})
        env.setdefault(self.run_id, {}).update(kw)
        write_json(env, self.env_path)

    def run(self):
        scenarios = self.cfg.get("scenarios", list(SCENARIOS))
        for s in scenarios:
            if s not in SCENARIOS:
                raise Abort(f"unknown scenario: {s}")
        self._env(command="failures", start=iso(utc()), outcome="running",
                  **environment(self.cfg, self.data_root))
        try:
            for d in self.cfg["datasets"]:
                for sc in scenarios:
                    key = f"{d}/{sc}"
                    if key in self.progress["completed"]:
                        log(step="skip", unit=key)
                        continue
                    rows = self.scenario(d, sc)
                    with open(self.csv_path, "a", newline="") as f:
                        csv.DictWriter(f, COLUMNS).writerows(rows)
                        f.flush()
                        os.fsync(f.fileno())
                    self.progress["completed"][key] = {"run_id": self.run_id,
                                                       "ts_end": iso(utc()), "rows": len(rows)}
                    write_json(self.progress, self.progress_path)
                    if not self.cfg.get("keep_work"):
                        remove(os.path.join(self.base, d, sc))
                    log(step="scenario_done", unit=key, rows=len(rows))
        except Abort as e:
            log(step="abort", error=str(e))
            self._env(end=iso(utc()), outcome=f"aborted: {e}")
            return 1
        except BaseException as e:
            self._env(end=iso(utc()), outcome=f"interrupted: {type(e).__name__}: {e}")
            raise
        self._env(end=iso(utc()), outcome="complete")
        log(step="done", run_id=self.run_id)
        return 0

    def pick(self, dataset, scenario):
        if dataset not in self.picks:
            trees = [walk(os.path.join(self.datasets, dataset, v)) for v in VERSIONS]
            self.picks[dataset] = {"F3": pick_f3(trees), "F4": pick_f4(trees)}
            log(step="picked", dataset=dataset, **self.picks[dataset])
        return self.picks[dataset][scenario]

    def scenario(self, dataset, scenario):
        strategies = self.cfg["strategies"]
        base = os.path.join(self.base, dataset, scenario)
        raw = os.path.join(self.raw, dataset, scenario)
        remove(base)
        target_path = self.pick(dataset, scenario) if scenario in ("F3", "F4") else None
        live = os.path.join(base, "live")
        p = {s: {k: os.path.join(base, s, k) for k in ("repo", "state", "manifests", "restore")}
             for s in strategies}
        log(step="scenario_start", dataset=dataset, scenario=scenario, path=target_path)
        notes = {s: [] for s in strategies}
        for k, v in enumerate(VERSIONS):
            advance_live(os.path.join(self.datasets, dataset, v), live)
            if scenario == "F4" and k == 3:
                corrupt(os.path.join(live, target_path))
                for s in strategies:
                    notes[s].append(f"live {target_path} corrupted before gen 3 backup")
            for s in strategies:
                st, _, _ = engine("engine.backup", strategy=s, source=live, repo=p[s]["repo"],
                                  state=p[s]["state"], manifests=p[s]["manifests"], gen=k)
                write_json(st, os.path.join(raw, f"{s}_backup_gen{k}.json"))
        for s in strategies:
            repo = p[s]["repo"]
            if scenario == "F1":
                shutil.rmtree(os.path.join(repo, "gen1"))
                notes[s].append("repo gen1 deleted")
            elif scenario == "F2":
                shutil.rmtree(os.path.join(repo, "gen0"))
                notes[s].append("repo gen0 deleted")
            elif scenario == "F3":
                stored = os.path.join(repo, "gen1", "data", target_path)
                if not os.path.isfile(stored):
                    raise Abort(f"F3: {target_path} is not stored in {s} gen1")
                corrupt(stored)
                notes[s].append(f"gen1 payload {target_path} corrupted")
            elif scenario == "F4":
                stored = os.path.isfile(os.path.join(repo, "gen3", "data", target_path))
                notes[s].append(f"corrupted file stored in gen3: {stored}")

        rows = []
        for k, v in enumerate(VERSIONS):
            for s in strategies:
                target = os.path.join(p[s]["restore"], f"gen{k}")
                os.makedirs(target)
                r, _, _ = run_module("engine.recovery", strategy=s, repo=p[s]["repo"], gen=k,
                                     target=target)
                row = dict(dataset=dataset, strategy=s, scenario=scenario, gen=k,
                           restore_exit=r.returncode, verify_pass="", failure_counts="",
                           notes="; ".join(notes[s]))
                if r.returncode == 0:
                    write_json(json.loads(r.stdout), os.path.join(raw, f"{s}_restore_gen{k}.json"))
                    res = verify(target, os.path.join(self.datasets, dataset, v),
                                 os.path.join(raw, f"{s}_restore_gen{k}_verify.json"))
                    row["verify_pass"] = res["pass"]
                    row["failure_counts"] = json.dumps({c: n for c, n in res["counts"].items() if n})
                    bad = sorted({x for ex in res["examples"].values() for x in ex})[:3]
                    if bad:
                        row["notes"] = "; ".join(filter(None, [row["notes"],
                                                               "failing: " + ", ".join(bad)]))
                else:
                    msg = r.stderr.strip().splitlines()[-1] if r.stderr.strip() else ""
                    row["notes"] = "; ".join(filter(None, [row["notes"], msg]))
                if not self.cfg.get("keep_work"):
                    remove(target)
                rows.append(row)
                log(step="restore", dataset=dataset, scenario=scenario, strategy=s, gen=k,
                    exit=r.returncode, verify_pass=row["verify_pass"])
        return rows


def run(cfg):
    return Failures(cfg).run()
