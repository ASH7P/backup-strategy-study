import json
import os
import subprocess
import sys
import tempfile
import unittest

from verify.tree import CLASSES, compare

T0 = 1_767_225_600 * 10**9 + 123_456_789
DAY = 86_400 * 10**9

SPEC = {
    ".": ("dir", 0o755),
    "a.txt": ("file", b"alpha\n", 0o644),
    "bin.sh": ("file", b"#!/bin/sh\n", 0o755),
    "empty": ("file", b"", 0o600),
    "sub": ("dir", 0o750),
    "sub/b.dat": ("file", b"\x00\x01" * 1000, 0o644),
    "sub/deep": ("dir", 0o755),
    "sub/deep/c.txt": ("file", b"gamma\n", 0o640),
    "sub/link": ("link", "deep/c.txt"),
    "dangling": ("link", "nowhere"),
    "emptydir": ("dir", 0o700),
}


def build(root, spec, mtimes=None):
    mtimes = mtimes or {}
    for p in sorted(spec, key=lambda p: (p != ".", p.count("/"), p)):
        kind, *rest = spec[p]
        full = root if p == "." else os.path.join(root, p)
        if kind == "dir":
            os.makedirs(full, exist_ok=True)
        elif kind == "file":
            with open(full, "wb") as f:
                f.write(rest[0])
        else:
            os.symlink(rest[0], full)
    for p in sorted(spec, key=lambda p: (-p.count("/") if p != "." else 1, p)):
        kind, *rest = spec[p]
        full = root if p == "." else os.path.join(root, p)
        mt = mtimes.get(p, T0)
        if kind == "link":
            os.utime(full, ns=(mt, mt), follow_symlinks=False)
            continue
        os.chmod(full, rest[-1])
        os.utime(full, ns=(mt, mt))
    return root


class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.exp = build(os.path.join(self.tmp.name, "exp"), SPEC)
        self.got = os.path.join(self.tmp.name, "got")

    def tearDown(self):
        self.tmp.cleanup()

    def only(self, result, cls, paths):
        self.assertFalse(result["pass"])
        for c in CLASSES:
            self.assertEqual(result["counts"][c], len(paths) if c == cls else 0, c)
        self.assertEqual(result["examples"][cls], sorted(paths))
        self.assertEqual(result["failures"], len(paths))

    def variant(self, changes=None, drop=(), mtimes=None):
        spec = {p: v for p, v in SPEC.items() if p not in drop}
        spec.update(changes or {})
        return build(self.got, spec, mtimes)

    def test_identical(self):
        r = compare(self.variant(), self.exp)
        self.assertTrue(r["pass"])
        self.assertEqual(r["entries_expected"], len(SPEC))
        self.assertEqual(r["entries_restored"], len(SPEC))
        self.assertEqual(r["failures"], 0)

    def test_missing(self):
        self.only(compare(self.variant(drop=("sub/deep/c.txt",)), self.exp),
                  "missing", ["sub/deep/c.txt"])

    def test_missing_symlink(self):
        self.only(compare(self.variant(drop=("dangling",)), self.exp), "missing", ["dangling"])

    def test_unexpected(self):
        self.only(compare(self.variant({"sub/extra": ("file", b"x", 0o644)}), self.exp),
                  "unexpected", ["sub/extra"])

    def test_type_file_vs_dir(self):
        self.only(compare(self.variant({"emptydir": ("file", b"", 0o700)}), self.exp),
                  "type", ["emptydir"])

    def test_type_file_vs_symlink(self):
        self.only(compare(self.variant({"a.txt": ("link", "sub/b.dat")}), self.exp),
                  "type", ["a.txt"])

    def test_content_same_size(self):
        self.only(compare(self.variant({"a.txt": ("file", b"alphA\n", 0o644)}), self.exp),
                  "content", ["a.txt"])

    def test_content_size(self):
        self.only(compare(self.variant({"empty": ("file", b"\n", 0o600)}), self.exp),
                  "content", ["empty"])

    def test_mode_file(self):
        self.only(compare(self.variant({"bin.sh": ("file", b"#!/bin/sh\n", 0o644)}), self.exp),
                  "mode", ["bin.sh"])

    def test_mode_dir(self):
        self.only(compare(self.variant({"sub": ("dir", 0o755)}), self.exp), "mode", ["sub"])

    def test_mode_root(self):
        self.only(compare(self.variant({".": ("dir", 0o700)}), self.exp), "mode", ["."])

    def test_mtime_file(self):
        self.only(compare(self.variant(mtimes={"sub/b.dat": T0 + 1}), self.exp),
                  "mtime", ["sub/b.dat"])

    def test_mtime_dir(self):
        self.only(compare(self.variant(mtimes={"sub/deep": T0 + DAY}), self.exp),
                  "mtime", ["sub/deep"])

    def test_mtime_root(self):
        self.only(compare(self.variant(mtimes={".": T0 - DAY}), self.exp), "mtime", ["."])

    def test_mtime_symlink(self):
        self.only(compare(self.variant(mtimes={"sub/link": T0 + DAY}), self.exp),
                  "mtime", ["sub/link"])

    def test_symlink_target(self):
        self.only(compare(self.variant({"sub/link": ("link", "deep/C.txt")}), self.exp),
                  "target", ["sub/link"])

    def test_several_classes_one_path(self):
        r = compare(self.variant({"a.txt": ("file", b"beta\n", 0o600)},
                                 mtimes={"a.txt": T0 + 5}), self.exp)
        self.assertEqual({c for c in CLASSES if r["counts"][c]}, {"content", "mode", "mtime"})
        self.assertEqual(r["failures"], 1)

    def test_symlink_to_directory_not_followed(self):
        outside = build(os.path.join(self.tmp.name, "outside"),
                        {".": ("dir", 0o755), "x": ("file", b"x", 0o644)})
        spec = dict(SPEC, ln=("link", outside))
        build(self.got, spec)
        exp2 = build(os.path.join(self.tmp.name, "exp2"), spec)
        r = compare(self.got, exp2)
        self.assertTrue(r["pass"])
        self.assertEqual(r["entries_expected"], len(spec))

    def test_examples_capped(self):
        extra = {f"many/f{i:03d}": ("file", b"", 0o644) for i in range(25)}
        r = compare(self.variant(dict(extra, many=("dir", 0o755))), self.exp)
        self.assertEqual(r["counts"]["unexpected"], 26)
        self.assertEqual(len(r["examples"]["unexpected"]), 20)

    def cli(self, *args):
        return subprocess.run([sys.executable, "-m", "verify", *args],
                              capture_output=True, text=True)

    def test_cli(self):
        self.variant()
        out = os.path.join(self.tmp.name, "v.json")
        p = self.cli("--restored", self.got, "--expected", self.exp, "--json", out)
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(out) as f:
            r = json.load(f)
        self.assertTrue(r["pass"])
        self.assertGreaterEqual(r["seconds"], 0)
        self.assertEqual(json.loads(p.stdout), r)
        os.chmod(os.path.join(self.got, "a.txt"), 0o600)
        p = self.cli("--restored", self.got, "--expected", self.exp)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)["counts"]["mode"], 1)

    def test_cli_missing_dir(self):
        p = self.cli("--restored", os.path.join(self.tmp.name, "nope"), "--expected", self.exp)
        self.assertEqual(p.returncode, 2)

    def test_no_engine_import(self):
        p = subprocess.run([sys.executable, "-c",
                            "import sys, verify.tree, verify.__main__; "
                            "print(any(m == 'engine' or m.startswith('engine.') for m in sys.modules))"],
                           capture_output=True, text=True)
        self.assertEqual(p.stdout.strip(), "False", p.stderr)


if __name__ == "__main__":
    unittest.main()
