import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

from runner.common import Abort, CODE_ROOT
from runner.failures import corrupt, pick_f3, pick_f4


def f(sha, size=1):
    return {"type": "file", "sha256": sha, "size": size}


class Picks(unittest.TestCase):
    def test_pick_f3(self):
        v0 = {"a": f("1"), "b": f("1"), "c": f("1"), "e": f("1", 0)}
        v1 = {"a": f("2"), "b": f("2"), "c": f("1"), "d": f("9"), "e": f("2", 0)}
        v2 = {"a": f("2"), "b": f("2"), "c": f("1"), "d": f("9"), "e": f("2", 0)}
        v3 = {"a": f("3"), "b": f("2"), "c": f("1"), "d": f("9"), "e": f("2", 0)}
        self.assertEqual(pick_f3([v0, v1, v2, v3]), "b")
        with self.assertRaises(Abort):
            pick_f3([v0, v0, v0, v0])

    def test_pick_f4(self):
        v2 = {"a": f("1"), "b": f("1", 0), "c": f("2"), "dir": {"type": "directory"}}
        v3 = {"a": f("9"), "b": f("1", 0), "c": f("2"), "dir": {"type": "directory"}}
        self.assertEqual(pick_f4([None, None, v2, v3]), "c")
        with self.assertRaises(Abort):
            pick_f4([None, None, v2, {"a": f("9")}])

    def test_corrupt_keeps_size_and_mtime(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x")
            with open(path, "wb") as fh:
                fh.write(b"abcdef")
            os.utime(path, ns=(1, 1_700_000_000_123_456_789))
            corrupt(path)
            with open(path, "rb") as fh:
                self.assertEqual(fh.read(), b"abc" + bytes([ord("d") ^ 0xFF]) + b"ef")
            st = os.stat(path)
            self.assertEqual((st.st_size, st.st_mtime_ns), (6, 1_700_000_000_123_456_789))


class FixtureFailures(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="failures_test_", dir=os.environ.get("RUNNER_TEST_DIR"))
        os.makedirs(os.path.join(self.root, "datasets"))
        subprocess.run([sys.executable, "-m", "engine.tests.make_fixture",
                        os.path.join(self.root, "datasets", "fixture")], cwd=CODE_ROOT, check=True)
        self.cfg = os.path.join(self.root, "cfg.yaml")
        with open(self.cfg, "w") as fh:
            yaml.safe_dump({"data_root": self.root, "results_dir": "results",
                            "datasets": ["fixture"], "disk": "test"}, fh)

    def tearDown(self):
        shutil.rmtree(self.root)

    def run_cli(self):
        p = subprocess.run([sys.executable, "-m", "runner", "failures", "--config", self.cfg],
                           cwd=CODE_ROOT, capture_output=True, text=True)
        self.log = [json.loads(l) for l in p.stdout.splitlines()]
        return p.returncode, p.stderr

    def test_matrix(self):
        rc, err = self.run_cli()
        self.assertEqual(rc, 0, err[-2000:])
        with open(os.path.join(self.root, "results", "failures.csv"), newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 5 * 3 * 4)
        got = {(r["scenario"], r["strategy"], int(r["gen"])): r for r in rows}

        def outcome(r):
            if r["restore_exit"] != "0":
                return "refused"
            return "ok" if r["verify_pass"] == "True" else "bad"

        expect = {
            "F0": {"full": "oooo", "incremental": "oooo", "differential": "oooo"},
            "F1": {"full": "oroo", "incremental": "orrr", "differential": "oroo"},
            "F2": {"full": "rooo", "incremental": "rrrr", "differential": "rrrr"},
            "F3": {"full": "oboo", "incremental": "obbb", "differential": "oboo"},
            "F4": {"full": "ooob", "incremental": "ooob", "differential": "ooob"},
        }
        names = {"o": "ok", "r": "refused", "b": "bad"}
        for sc, by in expect.items():
            for s, pattern in by.items():
                for k, c in enumerate(pattern):
                    r = got[(sc, s, k)]
                    self.assertEqual(outcome(r), names[c], (sc, s, k, r))
                    if c == "b":
                        self.assertEqual(json.loads(r["failure_counts"]), {"content": 1})
                    if c == "r":
                        self.assertEqual(r["restore_exit"], "2")
                        self.assertIn("not found", r["notes"])
        picked = next(l for l in self.log if l["step"] == "picked")
        for s in ("full", "incremental", "differential"):
            self.assertIn(picked["F3"], got[("F3", s, 1)]["notes"])
            self.assertIn("stored in gen3: True", got[("F4", s, 3)]["notes"])
        self.assertFalse(os.path.exists(os.path.join(self.root, "work", "failure", "fixture", "F4")))

        rc, _ = self.run_cli()
        self.assertEqual(rc, 0)
        self.assertEqual(sum(1 for l in self.log if l["step"] == "skip"), 5)
        with open(os.path.join(self.root, "results", "failures.csv"), newline="") as fh:
            self.assertEqual(len(list(csv.DictReader(fh))), 60)


if __name__ == "__main__":
    unittest.main()
