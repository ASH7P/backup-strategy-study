import json
import os
import shutil
import tempfile
import unittest

from engine import detect, manifest
from engine.tests import make_fixture

EDGE_FIXTURE = os.environ.get(
    "ENGINE_EDGE_FIXTURE",
    "/home/azureuser/backup-study/integration_fixtures/manifest_change_detection_edge_cases",
)


def _normalize(changes):
    out = set()
    for ch in changes:
        fields = ch.get("changed_fields")
        out.add((ch["change"], ch["type"], ch["path"], ch.get("source"),
                 None if fields is None else tuple(fields)))
    return out


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_totals_root_and_symlinks(self):
        os.mkdir(os.path.join(self.tmp, "d"))
        with open(os.path.join(self.tmp, "d", "a"), "wb") as f:
            f.write(b"12345")
        with open(os.path.join(self.tmp, "b"), "wb") as f:
            f.write(b"")
        os.symlink("d", os.path.join(self.tmp, "to_dir"))
        os.symlink("missing", os.path.join(self.tmp, "dangling"))
        m = manifest.scan(self.tmp)
        self.assertEqual(m["file_count"], 2)
        self.assertEqual(m["total_bytes"], 5)
        self.assertEqual(set(m["entries"]), {".", "d", "d/a", "b", "to_dir", "dangling"})
        self.assertEqual(m["entries"]["."]["type"], "directory")
        self.assertEqual(m["entries"]["to_dir"], {
            "type": "symlink", "target": "d", "mode": 0o777,
            "mtime_ns": os.lstat(os.path.join(self.tmp, "to_dir")).st_mtime_ns})
        self.assertEqual(m["entries"]["b"]["sha256"],
                         "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")

    def test_unsupported_type(self):
        os.mkfifo(os.path.join(self.tmp, "pipe"))
        with self.assertRaises(manifest.UnsupportedFileType):
            manifest.scan(self.tmp)

    def test_write_load_roundtrip(self):
        name = "caf\udce9 file"
        open(os.path.join(os.fsencode(self.tmp), os.fsencode(name)), "wb").close()
        m = manifest.scan(self.tmp)
        out = os.path.join(self.tmp, "..", os.path.basename(self.tmp) + ".json")
        try:
            manifest.write(m, out)
            self.assertEqual(manifest.load(out), m)
            self.assertIn(name, m["entries"])
        finally:
            os.remove(out)


class FourVersionFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.root = os.path.join(cls.tmp, "fixture")
        cls.specs = make_fixture.build(cls.root)
        cls.manifests = {v: manifest.scan(os.path.join(cls.root, v)) for v in make_fixture.VERSIONS}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_scan_matches_spec(self):
        for v, spec in self.specs.items():
            entries = self.manifests[v]["entries"]
            self.assertEqual(set(entries), set(spec), v)
            for path, e in spec.items():
                got = entries[path]
                self.assertEqual(got["type"], e["type"], (v, path))
                self.assertEqual(got["mtime_ns"], e["mtime_ns"], (v, path))
                if e["type"] == "symlink":
                    self.assertEqual(got["target"], e["target"], (v, path))
                else:
                    self.assertEqual(got["mode"], e["mode"], (v, path))
                if e["type"] == "file":
                    self.assertEqual(got["size_bytes"], len(e["content"]), (v, path))

    def test_transitions(self):
        for (a, b), expected in make_fixture.EXPECTED.items():
            with self.subTest(transition=f"{a}->{b}"):
                r = detect.compare(self.manifests[a], self.manifests[b])
                self.assertEqual(_normalize(r["changes"]), expected)
                ref, cur = self.manifests[a]["entries"], self.manifests[b]["entries"]
                gone = {p for p in ref if p not in cur or ref[p]["type"] != cur[p]["type"]}
                self.assertEqual({d["path"] for d in r["deletions"]}, gone)
                self.assertEqual(set(r["copy"]),
                                 {ch[2] for ch in expected if ch[0] != "deleted"})
                self.assertEqual(r["summary"]["unchanged"], len(r["unchanged"]))
                self.assertEqual(len(r["unchanged"]) + len(r["copy"]), len(cur))

    def test_full_reference_none(self):
        r = detect.compare(None, self.manifests["V0"])
        self.assertEqual(r["copy"], sorted(self.manifests["V0"]["entries"]))
        self.assertEqual(r["deletions"], [])

    def test_identical(self):
        r = detect.compare(self.manifests["V2"], self.manifests["V2"])
        self.assertEqual((r["copy"], r["deletions"], r["changes"]), ([], [], []))


@unittest.skipUnless(os.path.isdir(EDGE_FIXTURE), "data team edge-case fixture not present")
class EdgeCaseFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m0 = manifest.scan(os.path.join(EDGE_FIXTURE, "V0"))
        cls.m1 = manifest.scan(os.path.join(EDGE_FIXTURE, "V1"))
        cls.result = detect.compare(cls.m0, cls.m1)
        with open(os.path.join(EDGE_FIXTURE, "expected_changes.json")) as f:
            cls.expected = json.load(f)

    def test_changes(self):
        got = _normalize(c for c in self.result["changes"] if c["path"] != ".")
        exp = {(c["change"], c["type"], c["path"], c.get("source"),
                None if c["change"] in ("added", "deleted") else tuple(c["changed_fields"]))
               for c in self.expected["changes"]}
        self.assertEqual(got, exp)

    def test_unchanged_and_root(self):
        got = {(u["path"], u["type"]) for u in self.result["unchanged"]}
        self.assertIn((".", "directory"), got)
        self.assertEqual(got - {(".", "directory")},
                         {(u["path"], u["type"]) for u in self.expected["unchanged"]})

    def test_summary(self):
        s = dict(self.result["summary"])
        s["unchanged"] -= 1
        self.assertEqual(s, self.expected["summary"])

    def test_attributes(self):
        for c in self.expected["changes"]:
            for key, m in (("before", self.m0), ("after", self.m1)):
                if key not in c:
                    continue
                path = c["source"] if key == "before" and c["change"] == "renamed" else c["path"]
                got = {k: v for k, v in m["entries"][path].items() if k != "type"}
                self.assertEqual(got, c[key], (key, path))


if __name__ == "__main__":
    unittest.main()
