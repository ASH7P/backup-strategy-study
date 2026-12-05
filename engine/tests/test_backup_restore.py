import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

from engine import backup, recovery
from engine.tests import make_fixture

STRATEGIES = ("full", "incremental", "differential")


def snapshot(root):
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames + ([] if dirpath != root else ["."]):
            full = root if name == "." else os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            st = os.lstat(full)
            rec = {"mode": st.st_mode, "mtime_ns": st.st_mtime_ns}
            if stat.S_ISREG(st.st_mode):
                with open(full, "rb") as f:
                    rec["sha256"] = hashlib.file_digest(f, "sha256").hexdigest()
                rec["size"] = st.st_size
            elif stat.S_ISLNK(st.st_mode):
                rec["target"] = os.readlink(full)
            out[rel] = rec
    return out


def advance_live(version_dir, live):
    subprocess.run(["rsync", "-a", "--delete", "--checksum",
                    os.path.join(version_dir, ""), os.path.join(live, "")], check=True)


class Layout:
    def __init__(self, base, strategy):
        self.repo = os.path.join(base, "repo", strategy)
        self.state = os.path.join(base, "state", strategy)
        self.manifests = os.path.join(base, "manifests", strategy)


class BackupRestoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.fixture = os.path.join(cls.tmp, "fixture")
        make_fixture.build(cls.fixture)
        cls.live = os.path.join(cls.tmp, "live")
        cls.stats = {s: [] for s in STRATEGIES}
        for k, v in enumerate(make_fixture.VERSIONS):
            advance_live(os.path.join(cls.fixture, v), cls.live)
            for s in STRATEGIES:
                lay = Layout(cls.tmp, s)
                cls.stats[s].append(backup.backup(s, cls.live, lay.repo, lay.state, lay.manifests, k))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_restore_all_generations(self):
        for s in STRATEGIES:
            for k, v in enumerate(make_fixture.VERSIONS):
                with self.subTest(strategy=s, gen=k):
                    target = os.path.join(self.tmp, "restore", s, f"gen{k}")
                    r = recovery.restore(s, Layout(self.tmp, s).repo, k, target)
                    self.assertEqual(r["chain"], recovery.chain(s, k))
                    expected = snapshot(os.path.join(self.fixture, v))
                    got = snapshot(target)
                    self.assertEqual(sorted(got), sorted(expected))
                    for p in expected:
                        self.assertEqual(got[p], expected[p], p)
                    shutil.rmtree(target)

    def test_payload_is_only_the_change_set(self):
        for s in STRATEGIES:
            for st in self.stats[s]:
                with self.subTest(strategy=s, gen=st["gen"]):
                    gdir = st["repo_gen_dir"]
                    meta = backup.read_json(os.path.join(gdir, "meta.json"))
                    data = snapshot(os.path.join(gdir, "data"))
                    entries = backup.read_json(meta["manifest"])["entries"]
                    listed = set(meta["copied"]) - {"."}
                    files = {p for p, e in data.items() if stat.S_ISREG(e["mode"])}
                    self.assertEqual(files, {p for p in listed if entries[p]["type"] == "file"})
                    self.assertTrue(listed <= set(data))
                    for p in set(data) - listed - {"."}:
                        self.assertTrue(stat.S_ISDIR(data[p]["mode"]), p)
                    self.assertEqual(st["bytes_copied"], sum(data[p]["size"] for p in files))
                    self.assertEqual(st["file_count_copied"], len(files))

    def test_reference_and_chain_fields(self):
        for k in range(4):
            inc, diff, full = (self.stats[s][k] for s in ("incremental", "differential", "full"))
            self.assertEqual(full["parent_gen"], None)
            self.assertEqual(full["base_gen"], k)
            self.assertEqual(inc["parent_gen"], None if k == 0 else k - 1)
            self.assertEqual(diff["parent_gen"], None if k == 0 else 0)
            self.assertEqual(diff["base_gen"], 0)
        full_counts = [st["file_count_copied"] for st in self.stats["full"]]
        self.assertEqual(full_counts, [len([e for e in sp.values() if e["type"] == "file"])
                                       for sp in make_fixture.build_specs().values()])
        self.assertEqual(self.stats["incremental"][1]["detection"]["renamed"], 1)
        self.assertEqual(self.stats["differential"][3]["detection"]["renamed"], 1)

    def test_refusals(self):
        lay = Layout(self.tmp, "incremental")
        with self.assertRaises(backup.BackupError):
            backup.backup("incremental", self.live, lay.repo, lay.state, lay.manifests, 3)
        with self.assertRaises(backup.BackupError):
            backup.backup("incremental", self.live, lay.repo, lay.state, lay.manifests, 5)
        with self.assertRaises(backup.BackupError):
            backup.backup("full", self.live, lay.repo, lay.state, lay.manifests, 4)
        target = os.path.join(self.tmp, "nonempty")
        os.makedirs(os.path.join(target, "x"))
        with self.assertRaises(recovery.RecoveryError):
            recovery.restore("full", Layout(self.tmp, "full").repo, 0, target)
        with self.assertRaises(recovery.RecoveryError):
            recovery.restore("full", Layout(self.tmp, "full").repo, 9, os.path.join(self.tmp, "t9"))

    def test_cli(self):
        target = os.path.join(self.tmp, "cli_target")
        r = subprocess.run([sys.executable, "-m", "engine.recovery", "--strategy", "differential",
                            "--repo", Layout(self.tmp, "differential").repo, "--gen", "2",
                            "--target", target], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["chain"], [0, 2])
        r = subprocess.run([sys.executable, "-m", "engine.recovery", "--strategy", "differential",
                            "--repo", Layout(self.tmp, "differential").repo, "--gen", "2",
                            "--target", target], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("not empty", r.stderr)
        shutil.rmtree(target)


class QuickCheckRegressionTests(unittest.TestCase):
    def test_same_size_same_mtime_content_change_is_restored(self):
        tmp = tempfile.mkdtemp()
        try:
            live = os.path.join(tmp, "live")
            os.mkdir(live)
            f = os.path.join(live, "f.txt")
            lay = Layout(tmp, "incremental")
            for k, content in enumerate((b"AAAA", b"BBBB")):
                with open(f, "wb") as fh:
                    fh.write(content)
                os.utime(f, ns=(10**18, 10**18))
                os.utime(live, ns=(10**18, 10**18))
                backup.backup("incremental", live, lay.repo, lay.state, lay.manifests, k)
            target = os.path.join(tmp, "t")
            recovery.restore("incremental", lay.repo, 1, target)
            with open(os.path.join(target, "f.txt"), "rb") as fh:
                self.assertEqual(fh.read(), b"BBBB")
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
