import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections import Counter

import yaml

from runner.common import CODE_ROOT, order_for, tree_bytes
from runner.run import COLUMNS

DROP = ["sudo", "-n", "/usr/local/bin/drop_caches.sh"]


def drop_cmd():
    try:
        ok = subprocess.run(DROP, capture_output=True).returncode == 0
    except OSError:
        ok = False
    return DROP if ok else ["true"]


def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


class FixtureRun(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="runner_test_", dir=os.environ.get("RUNNER_TEST_DIR"))
        ds = os.path.join(self.root, "datasets", "fixture")
        os.makedirs(os.path.dirname(ds))
        subprocess.run([sys.executable, "-m", "engine.tests.make_fixture", ds],
                       cwd=CODE_ROOT, check=True)
        os.makedirs(os.path.join(ds, "concentration"))
        subprocess.run(["rsync", "-a", os.path.join(ds, "V2", ""),
                        os.path.join(ds, "concentration", "alt", "")], check=True)
        self.results = os.path.join(self.root, "results")

    def tearDown(self):
        shutil.rmtree(self.root)

    def config(self, **kw):
        cfg = {"data_root": self.root, "results_dir": "results", "repetitions": 2,
               "drop_caches_cmd": drop_cmd(), "min_free_gb": 1, "disk": "test",
               "units": [{"dataset": "fixture"}, {"dataset": "fixture", "branch": "alt"}]}
        cfg.update(kw)
        path = os.path.join(self.root, "cfg.yaml")
        with open(path, "w") as f:
            yaml.safe_dump(cfg, f)
        return path

    def run_cli(self, cfg):
        p = subprocess.run([sys.executable, "-m", "runner", "run", "--config", cfg],
                           cwd=CODE_ROOT, capture_output=True, text=True)
        self.log = [json.loads(l) for l in p.stdout.splitlines()]
        self.stderr = p.stderr
        return p.returncode

    def json(self, name):
        with open(os.path.join(self.results, name)) as f:
            return json.load(f)

    def check_rows(self, rows):
        groups = {}
        for r in rows:
            groups.setdefault((r["run_id"], r["branch"], r["rep"], r["op"], r["gen"]), []).append(r)
        for (_, branch, rep, op, gen), g in groups.items():
            seed, order = order_for(42, ["full", "incremental", "differential"],
                                    "fixture", branch, int(rep))
            self.assertEqual([r["strategy"] for r in sorted(g, key=lambda r: r["order_pos"])],
                             order)
            self.assertEqual({r["order_seed"] for r in g}, {str(seed)})
            for r in g:
                self.assertAlmostEqual(float(r["total_seconds"]),
                                       float(r["scan_seconds"]) + float(r["transfer_seconds"]))
                self.assertEqual(r["live_advance_seconds"] != "",
                                 op == "backup" and r["order_pos"] == "1")
                if op == "restore":
                    self.assertEqual((r["verify_pass"], r["verify_failures"]), ("True", "0"))
                    want = {"full": 1, "incremental": int(gen) + 1,
                            "differential": 1 if gen == "0" else 2}[r["strategy"]]
                    self.assertEqual(int(r["chain_depth"]), want)
                    self.assertEqual(r["repo_bytes_apparent"], "")
                else:
                    self.assertGreater(int(r["repo_bytes_apparent"]), 0)
                    self.assertGreater(int(r["manifests_bytes_apparent"]), 0)
                    self.assertEqual(r["verify_pass"], "")
                    self.assertEqual(r["notes"] == "live verified",
                                     rep == "1" and r["order_pos"] == "1")
        sizes = {}
        for r in rows:
            if r["op"] == "backup":
                k = (r["run_id"], r["branch"], r["rep"], r["strategy"])
                cur = int(r["repo_bytes_apparent"]) + int(r["manifests_bytes_apparent"])
                self.assertGreater(cur, sizes.get(k, -1))
                sizes[k] = cur

    def test_run_resume_redo(self):
        cfg = self.config()
        self.assertEqual(self.run_cli(cfg), 0, self.stderr[-2000:])
        rows = read_csv(os.path.join(self.results, "results.csv"))
        self.assertEqual(len(rows), 72)
        self.assertEqual(Counter((r["branch"], r["op"]) for r in rows),
                         {("main", "backup"): 24, ("main", "restore"): 24,
                          ("alt", "backup"): 12, ("alt", "restore"): 12})
        self.assertEqual([int(r["seq"]) for r in rows], list(range(1, 73)))
        self.assertEqual(list(rows[0]), COLUMNS)
        self.check_rows(rows)
        full0 = [r for r in rows if r["strategy"] == "full" and r["op"] == "backup"
                 and r["gen"] == "0"][0]
        self.assertGreater(int(full0["added"]), 0)
        inc = {(r["branch"], r["gen"]): r for r in rows if r["strategy"] == "incremental"
               and r["op"] == "backup" and r["rep"] == "1"}
        self.assertTrue(all(int(inc[("main", g)]["file_count_copied"]) <
                            int(inc[("main", "0")]["file_count_copied"]) for g in "123"))
        raw = os.path.join(self.results, "raw", rows[0]["run_id"])
        n_raw = sum(len(fs) for _, _, fs in os.walk(raw))
        self.assertEqual(n_raw, 72 + 36 + 4 + 2)
        self.assertEqual(sorted(self.json("progress.json")["completed"]),
                         ["fixture/alt/rep1", "fixture/alt/rep2",
                          "fixture/main/rep1", "fixture/main/rep2"])
        env = self.json("env.json")
        self.assertEqual(len(env), 1)
        e = next(iter(env.values()))
        self.assertEqual(e["outcome"], "complete")
        self.assertEqual(len(e["git_commit"]), 40)
        for k in ("repo", "state", "manifests", "restore"):
            self.assertFalse(os.path.exists(os.path.join(self.root, "work", k, "full", "fixture")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "work", "live", "fixture_alt")))

        self.assertEqual(self.run_cli(cfg), 0)
        self.assertEqual(len(read_csv(os.path.join(self.results, "results.csv"))), 72)
        self.assertEqual(sum(1 for l in self.log if l.get("step") == "skip"), 4)
        self.assertEqual(len(self.json("env.json")), 2)

        prog = self.json("progress.json")
        del prog["completed"]["fixture/main/rep2"]
        with open(os.path.join(self.results, "progress.json"), "w") as f:
            json.dump(prog, f)
        self.assertEqual(self.run_cli(cfg), 0)
        rows2 = read_csv(os.path.join(self.results, "results.csv"))
        self.assertEqual(rows2[:72], rows)
        new = rows2[72:]
        self.assertEqual(len(new), 24)
        self.assertEqual({(r["branch"], r["rep"]) for r in new}, {("main", "2")})
        self.assertEqual(len({r["run_id"] for r in new} | {rows[0]["run_id"]}), 2)
        self.assertEqual([int(r["seq"]) for r in new], list(range(73, 97)))
        self.check_rows(new)
        self.assertEqual(len(self.json("env.json")), 3)

    def test_abort_on_cache_drop_failure(self):
        cfg = self.config(drop_caches_cmd=["false"], repetitions=1,
                          units=[{"dataset": "fixture"}])
        self.assertEqual(self.run_cli(cfg), 1)
        self.assertEqual(read_csv(os.path.join(self.results, "results.csv")), [])
        self.assertEqual(self.json("progress.json") if os.path.exists(
            os.path.join(self.results, "progress.json")) else {"completed": {}},
            {"completed": {}})
        self.assertTrue(next(iter(self.json("env.json").values()))["outcome"]
                        .startswith("aborted: cache drop failed"))
        self.assertTrue(os.path.isdir(os.path.join(self.root, "work", "live", "fixture")))

    def test_abort_on_engine_error(self):
        cfg = self.config(repetitions=1, units=[{"dataset": "fixture"}])
        os.mkfifo(os.path.join(self.root, "datasets", "fixture", "V2", "pipe"))
        self.assertEqual(self.run_cli(cfg), 1)
        self.assertEqual(read_csv(os.path.join(self.results, "results.csv")), [])
        self.assertIn("engine.backup exit 2", self.log[-1]["error"])
        self.assertTrue(os.path.isdir(os.path.join(self.root, "work", "repo", "full",
                                                   "fixture", "gen1")))

    def test_refuses_foreign_csv(self):
        os.makedirs(self.results)
        path = os.path.join(self.results, "results.csv")
        with open(path, "w") as f:
            f.write("a,b\n1,2\n")
        self.assertEqual(self.run_cli(self.config()), 1)
        with open(path) as f:
            self.assertEqual(f.read(), "a,b\n1,2\n")


class Helpers(unittest.TestCase):
    def test_order_for(self):
        s = ["full", "incremental", "differential"]
        a = order_for(42, s, "mixed", "main", 1)
        self.assertEqual(a, order_for(42, s, "mixed", "main", 1))
        self.assertEqual(sorted(a[1]), sorted(s))
        self.assertGreater(len({tuple(order_for(42, s, "mixed", "main", r)[1])
                                for r in range(1, 11)}), 1)
        self.assertNotEqual(a[0], order_for(42, s, "mixed", "few_large", 1)[0])

    def test_tree_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "x"))
            with open(os.path.join(d, "x", "f"), "wb") as f:
                f.write(b"a" * 5000)
            with open(os.path.join(d, "g"), "wb") as f:
                f.write(b"b" * 10)
            os.symlink("x/f", os.path.join(d, "ln"))
            apparent, allocated = tree_bytes(d)
            self.assertEqual(apparent, 5010)
            self.assertGreaterEqual(allocated, 5010)
        self.assertEqual(tree_bytes("/nonexistent/path"), (0, 0))


if __name__ == "__main__":
    unittest.main()
