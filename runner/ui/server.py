import argparse
import csv
import json
import os
import shutil
import statistics
import subprocess
import sys
import threading
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import yaml

from runner.common import CODE_ROOT, Abort, advance_live, engine
from verify.tree import compare, walk

HERE = os.path.dirname(os.path.abspath(__file__))
STRATEGIES = ("full", "incremental", "differential")
VERSIONS = ("V0", "V1", "V2", "V3")
PREVIEW_BYTES = 64 * 1024


class Demo:
    def __init__(self, root, recorded):
        self.root = os.path.abspath(root)
        self.recorded = recorded
        self.datasets = os.path.join(self.root, "datasets")
        self.step_dir = os.path.join(self.root, "work", "step")
        self.lock = threading.Lock()
        self.job = None
        self.dataset = "fixture"
        self.stage = 0
        self.history = []
        self.edited = {}
        self.runs = 0
        os.makedirs(self.datasets, exist_ok=True)
        if os.path.lexists(self.step_dir):
            shutil.rmtree(self.step_dir)
        fixture = os.path.join(self.datasets, "fixture")
        if os.path.lexists(fixture):
            for dp, dn, _ in os.walk(fixture):
                for d in dn:
                    os.chmod(os.path.join(dp, d), 0o755)
            shutil.rmtree(fixture)
        self._run([sys.executable, "-m", "engine.tests.make_fixture", fixture])

    def _run(self, cmd):
        p = subprocess.run(cmd, cwd=CODE_ROOT, capture_output=True, text=True)
        if p.returncode:
            raise Abort(p.stderr.strip() or f"{cmd} failed")
        return p

    def available(self):
        return sorted(d for d in os.listdir(self.datasets)
                      if all(os.path.isdir(os.path.join(self.datasets, d, v)) for v in VERSIONS))

    def stages(self):
        out = []
        for k in range(4):
            out.append(("advance", k, f"Advance the live folder to V{k}"))
            out.append(("backup", k, f"Back up generation {k} with all three strategies"))
        for k in range(4):
            out.append(("restore", k, f"Restore generation {k} with all three strategies and verify"))
        return out

    def p(self, *parts):
        return os.path.join(self.step_dir, *parts)

    def reset(self, dataset):
        if dataset not in self.available():
            raise Abort(f"unknown dataset {dataset}")
        if os.path.lexists(self.step_dir):
            shutil.rmtree(self.step_dir)
        self.dataset, self.stage, self.history, self.edited = dataset, 0, [], {}
        return self.state()

    def state(self):
        st = self.stages()
        return {"dataset": self.dataset, "datasets": self.available(), "stage": self.stage,
                "total": len(st), "next": st[self.stage][2] if self.stage < len(st) else None,
                "history": self.history, "roots": self.roots()}

    def next(self):
        st = self.stages()
        if self.stage >= len(st):
            raise Abort("all stages done; press Reset to start again")
        kind, k, title = st[self.stage]
        src = os.path.join(self.datasets, self.dataset, VERSIONS[k])
        items = []
        if kind == "advance":
            advance_live(src, self.p("live"))
            items.append({"text": f"live folder now matches V{k}"})
        elif kind == "backup":
            for s in STRATEGIES:
                r, _, _ = engine("engine.backup", strategy=s, source=self.p("live"),
                                 repo=self.p("repo", s), state=self.p("state", s),
                                 manifests=self.p("manifests", s), gen=k)
                d = r["detection"]
                items.append({"strategy": s, "files": r["file_count_copied"],
                              "bytes": r["bytes_copied"], "deletions": r["deletion_count"],
                              "seconds": r["scan_seconds"] + r["transfer_seconds"],
                              "detection": {x: d.get(x, 0) for x in
                                            ("added", "deleted", "modified", "renamed",
                                             "metadata_only")}})
            advance_live(self.p("live"), self.p("expected", f"gen{k}"))
        else:
            for s in STRATEGIES:
                target = self.p("restore", s, f"gen{k}")
                r, _, _ = engine("engine.recovery", strategy=s, repo=self.p("repo", s), gen=k,
                                 target=target)
                v = compare(target, self.p("expected", f"gen{k}"))
                items.append({"strategy": s, "chain": r["chain"], "files": r["file_count_copied"],
                              "bytes": r["bytes_copied"],
                              "seconds": r["scan_seconds"] + r["transfer_seconds"],
                              "verify": v["pass"], "edited": self.edited.get(k, []),
                              "counts": {c: n for c, n in v["counts"].items() if n}})
        self.history.append({"n": self.stage + 1, "kind": kind, "gen": k, "title": title,
                             "items": items})
        self.stage += 1
        return self.state()

    def edit(self, label, rel, text):
        if label != "Live folder":
            raise Abort("only files in the live folder can be edited")
        if rel.startswith("/") or ".." in rel.split("/") or not rel:
            raise Abort("bad path")
        path = os.path.join(self.p("live"), rel)
        if os.path.islink(path) or not os.path.isfile(path):
            raise Abort("only regular files can be edited")
        data = text.encode("utf-8")
        if len(data) > 1024 * 1024:
            raise Abort("edit too large")
        with open(path, "r+b") as f:
            f.truncate(0)
            f.write(data)
        st = self.stages()
        gen = next((k for kind, k, _ in st[self.stage:] if kind == "backup"), None)
        if gen is not None:
            self.edited.setdefault(gen, [])
            if rel not in self.edited[gen]:
                self.edited[gen].append(rel)
        self.history.append({"n": "✎", "kind": "edit", "gen": gen, "path": rel, "bytes": len(data),
                             "title": f"You edited {rel} in the live folder",
                             "items": []})
        return self.state()

    def roots(self):
        out = {}
        for v in VERSIONS:
            out[f"Source {v}"] = os.path.join(self.datasets, self.dataset, v)
        if os.path.isdir(self.p("live")):
            out["Live folder"] = self.p("live")
        for k in range(4):
            d = self.p("expected", f"gen{k}")
            if os.path.isdir(d):
                out[f"Live as backed up at gen{k}"] = d
        for s in STRATEGIES:
            for k in range(4):
                d = self.p("repo", s, f"gen{k}", "data")
                if os.path.isdir(d):
                    out[f"{s} backup gen{k} (stored files)"] = d
            for k in range(4):
                d = self.p("restore", s, f"gen{k}")
                if os.path.isdir(d):
                    out[f"{s} restored gen{k}"] = d
        fdir = os.path.join(self.root, "work", "failure", "fixture")
        if os.path.isdir(fdir):
            if self.dataset != "fixture":
                for v in VERSIONS:
                    out[f"fixture Source {v}"] = os.path.join(self.datasets, "fixture", v)
            for sc in sorted(os.listdir(fdir)):
                for s in STRATEGIES:
                    for k in range(4):
                        d = os.path.join(fdir, sc, s, "repo", f"gen{k}", "data")
                        if os.path.isdir(d):
                            out[f"{sc} {s} backup gen{k} (stored files)"] = d
                    for k in range(4):
                        d = os.path.join(fdir, sc, s, "restore", f"gen{k}")
                        if os.path.isdir(d):
                            out[f"{sc} {s} restored gen{k}"] = d
        return out

    def _root(self, label):
        roots = self.roots()
        if label not in roots:
            raise Abort(f"unknown view: {label}")
        return roots[label]

    def tree(self, label):
        entries = walk(self._root(label))
        return [{"path": p, **e} for p, e in sorted(entries.items())]

    def file(self, label, rel):
        root = self._root(label)
        if rel.startswith("/") or ".." in rel.split("/"):
            raise Abort("bad path")
        path = os.path.join(root, rel)
        st = os.lstat(path)
        info = {"path": rel, "size": st.st_size, "mode": oct(st.st_mode & 0o7777),
                "mtime_ns": st.st_mtime_ns}
        if os.path.islink(path):
            info.update(kind="symlink", target=os.readlink(path))
            return info
        if not os.path.isfile(path):
            info["kind"] = "directory"
            return info
        e = walk_one(path)
        with open(path, "rb") as f:
            head = f.read(PREVIEW_BYTES)
        info.update(sha256=e, truncated=st.st_size > PREVIEW_BYTES, hex=head.hex())
        try:
            if b"\0" in head:
                raise UnicodeDecodeError("utf-8", head, 0, 1, "nul")
            info.update(kind="text", text=head.decode("utf-8"))
        except UnicodeDecodeError:
            info["kind"] = "binary"
        return info

    def start_job(self, kind):
        if self.job and self.job["status"] == "running":
            raise Abort("another job is running")
        while True:
            self.runs += 1
            name = f"{kind}_{self.runs}"
            if not os.path.lexists(os.path.join(self.root, "results", name)):
                break
        cfg = {"data_root": self.root, "results_dir": f"results/{name}", "min_free_gb": 1,
               "drop_caches_cmd": None, "disk": "demo (WSL)"}
        if kind == "autorun":
            cfg.update(repetitions=1, units=[{"dataset": self.dataset}], cleanup_finished=True)
            cmd = "run"
        else:
            if os.path.isdir(os.path.join(self.root, "work", "failure")):
                shutil.rmtree(os.path.join(self.root, "work", "failure"))
            cfg.update(datasets=["fixture"], keep_work=True)
            cmd = "failures"
        path = os.path.join(self.root, f"{name}.yaml")
        with open(path, "w") as f:
            yaml.safe_dump(cfg, f)
        job = {"kind": kind, "status": "running", "log": [], "exit": None,
               "results": os.path.join(self.root, "results", name)}
        self.job = job

        def work():
            p = subprocess.Popen([sys.executable, "-m", "runner", cmd, "--config", path],
                                 cwd=CODE_ROOT, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True)
            for line in p.stdout:
                try:
                    job["log"].append(json.loads(line))
                except ValueError:
                    job["log"].append({"step": "output", "text": line.rstrip()})
            job["exit"] = p.wait()
            job["status"] = "done"

        threading.Thread(target=work, daemon=True).start()
        return self.job_state()

    def job_state(self):
        if not self.job:
            return {"status": "idle"}
        j = dict(self.job)
        name = "results.csv" if j["kind"] == "autorun" else "failures.csv"
        path = os.path.join(j["results"], name)
        j["rows"] = read_csv(path) if j["status"] == "done" and os.path.exists(path) else []
        return j

    def recorded_summary(self):
        base = self.recorded
        path = os.path.join(base, "results.csv") if base else None
        if not path or not os.path.exists(path):
            return {"available": False, "path": path}
        rows = read_csv(path)
        t, size = defaultdict(list), {}
        for r in rows:
            t[(r["dataset"], r["branch"], r["op"], r["strategy"], int(r["gen"]))].append(
                float(r["total_seconds"]))
            if r["op"] == "backup":
                size[(r["dataset"], r["branch"], r["strategy"], int(r["gen"]))] = \
                    int(r["repo_bytes_apparent"]) + int(r["manifests_bytes_apparent"])
        table = defaultdict(dict)
        for (d, b, op, s, g), v in t.items():
            e = table[f"{d} / {b}"].setdefault(s, {"backup": {}, "restore": {}, "size_mb": {}})
            e[op][g] = {"mean": statistics.mean(v),
                        "sd": statistics.stdev(v) if len(v) > 1 else 0, "n": len(v)}
        for (d, b, s, g), v in size.items():
            table[f"{d} / {b}"][s]["size_mb"][g] = v / 1e6
        fpath = os.path.join(base, "failures.csv")
        return {"available": True, "path": path, "rows": len(rows),
                "restores_verified": sum(r["verify_pass"] == "True" for r in rows
                                         if r["op"] == "restore"),
                "restores": sum(r["op"] == "restore" for r in rows),
                "table": table,
                "failures": read_csv(fpath) if os.path.exists(fpath) else []}


def walk_one(path):
    import hashlib
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def handler(demo):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > 2 * 1024 * 1024:
                raise ValueError("request too large")
            return json.loads(self.rfile.read(n) or b"{}").get("text", "")

        def route(self, method):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if method == "GET" and u.path in ("/", "/index.html"):
                with open(os.path.join(HERE, "index.html"), "rb") as f:
                    return self.send(200, f.read(), "text/html; charset=utf-8")
            routes = {
                ("GET", "/api/state"): lambda: demo.state(),
                ("POST", "/api/reset"): lambda: demo.reset(q.get("dataset", demo.dataset)),
                ("POST", "/api/next"): demo.next,
                ("POST", "/api/edit"): lambda: demo.edit(q["root"], q["path"], self.body()),
                ("GET", "/api/tree"): lambda: demo.tree(q["root"]),
                ("GET", "/api/file"): lambda: demo.file(q["root"], q["path"]),
                ("GET", "/api/roots"): demo.roots,
                ("POST", "/api/job"): lambda: demo.start_job(q["kind"]),
                ("GET", "/api/job"): demo.job_state,
                ("GET", "/api/recorded"): demo.recorded_summary,
            }
            fn = routes.get((method, u.path))
            if not fn:
                return self.send(404, {"error": "not found"})
            try:
                if method == "POST" or u.path in ("/api/tree", "/api/file"):
                    with demo.lock:
                        return self.send(200, fn())
                return self.send(200, fn())
            except (Abort, KeyError, OSError, ValueError) as e:
                return self.send(400, {"error": str(e)})

        def do_GET(self):
            self.route("GET")

        def do_POST(self):
            self.route("POST")

    return H


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m runner.ui.server")
    p.add_argument("--root", default=os.path.expanduser("~/backup-demo"))
    p.add_argument("--recorded", help="folder holding the recorded results.csv and failures.csv")
    p.add_argument("--port", type=int, default=8000)
    a = p.parse_args(argv)
    demo = Demo(a.root, a.recorded)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), handler(demo))
    print(f"open http://localhost:{a.port}  (data in {demo.root})", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    sys.exit(main())
