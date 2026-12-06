import argparse
import copy
import os
import sys

DAY_NS = 86_400 * 10**9
BASE_NS = 1_767_225_600 * 10**9 + 123_456_789
VERSIONS = ("V0", "V1", "V2", "V3")


def ts(k):
    return BASE_NS + k * DAY_NS


def _parent(path):
    return path.rsplit("/", 1)[0] if "/" in path else "."


def _text(name, n=1):
    return (f"{name}: fixture content line\n" * n).encode()


class Version:
    def __init__(self, entries, k):
        self.e = entries
        self.k = k

    def _bump(self, path):
        self.e[_parent(path)]["mtime_ns"] = ts(self.k)

    def add_file(self, path, content, mode=0o644):
        self.e[path] = {"type": "file", "content": content, "mode": mode, "mtime_ns": ts(self.k)}
        self._bump(path)

    def add_dir(self, path, mode=0o755):
        self.e[path] = {"type": "directory", "mode": mode, "mtime_ns": ts(self.k)}
        self._bump(path)

    def delete(self, path):
        for p in [p for p in self.e if p == path or p.startswith(path + "/")]:
            del self.e[p]
        self._bump(path)

    def rename(self, src, dst):
        self.e[dst] = self.e.pop(src)
        self._bump(src)
        self._bump(dst)

    def modify(self, path, content):
        self.e[path]["content"] = content
        self.e[path]["mtime_ns"] = ts(self.k)

    def chmod(self, path, mode):
        self.e[path]["mode"] = mode

    def touch(self, path):
        self.e[path]["mtime_ns"] = ts(self.k)

    def retarget(self, path, target):
        self.e[path]["target"] = target
        self.e[path]["mtime_ns"] = ts(self.k)
        self._bump(path)


def _v0():
    t = ts(0)
    d = lambda mode=0o755: {"type": "directory", "mode": mode, "mtime_ns": t}
    f = lambda content, mode=0o644: {"type": "file", "content": content, "mode": mode, "mtime_ns": t}
    return {
        ".": d(),
        "README.txt": f(_text("readme", 3)),
        "empty.txt": f(b""),
        "notes with spaces.txt": f(_text("notes", 2)),
        "bin": d(),
        "bin/run.sh": f(b"#!/bin/sh\necho run\n"),
        "data": d(),
        "data/log.txt": f(_text("log", 4)),
        "data/table.csv": f(b"id,value\n1,alpha\n2,bravo\n3,charlie\n"),
        "docs": d(),
        "docs/api": d(),
        "docs/api/index.html": f(b"<html><body>api</body></html>\n"),
        "docs/api/ref.txt": f(_text("ref", 5)),
        "docs/copy1.txt": f(_text("duplicate", 2)),
        "docs/draft.md": f(_text("draft", 6)),
        "docs/guide.md": f(_text("guide", 7)),
        "empty_dir": d(0o750),
        "links": d(),
        "links/readme": {"type": "symlink", "target": "../README.txt", "mtime_ns": t},
        "old": d(),
        "old/a.log": f(_text("a.log", 2)),
        "old/b.log": f(_text("b.log", 3)),
        "old/deep": d(),
        "old/deep/c.log": f(_text("c.log", 4)),
        "src": d(),
        "src/copy2.txt": f(_text("duplicate", 2)),
        "src/lib": d(),
        "src/lib/core.c": f(b"int core(void) { return 0; }\n"),
        "src/lib/core.h": f(b"int core(void);\n"),
        "src/main.py": f(b"print('main')\n"),
        "src/plugins": f(b"plugins placeholder\n"),
        "src/util.py": f(b"def util():\n    return 1\n"),
        "temp": d(),
        "temp/cache.dat": f(bytes(range(256)) * 4),
    }


def build_specs():
    v0 = _v0()

    v = Version(copy.deepcopy(v0), 1)
    v.modify("data/log.txt", _text("log", 4) + _text("log v1"))
    v.modify("data/table.csv", b"id,value\n1,ALPHA\n2,BRAVO\n3,CHARLIE\n")
    v.chmod("bin/run.sh", 0o755)
    v.rename("docs/draft.md", "docs/final.md")
    v.delete("temp/cache.dat")
    v.add_dir("docs/api/new_empty")
    v1 = v.e

    v = Version(copy.deepcopy(v1), 2)
    v.delete("old")
    v.rename("src/copy2.txt", "src/copy3.txt")
    v.retarget("links/readme", "../notes with spaces.txt")
    v.add_file("data/new.csv", b"k,v\nx,1\n")
    v2 = v.e

    v = Version(copy.deepcopy(v2), 3)
    v.modify("data/log.txt", _text("log", 4) + _text("log v3", 2))
    v.add_file("temp/cache.dat", bytes(range(255, -1, -1)) * 4)
    v.delete("src/plugins")
    v.add_dir("src/plugins")
    v.add_file("src/plugins/a.py", b"def plugin():\n    pass\n")
    v.touch("README.txt")
    v3 = v.e

    return {"V0": v0, "V1": v1, "V2": v2, "V3": v3}


EXPECTED = {
    ("V0", "V1"): {
        ("modified", "file", "data/log.txt", None, ("size_bytes", "sha256", "mtime_ns")),
        ("modified", "file", "data/table.csv", None, ("sha256", "mtime_ns")),
        ("metadata_only", "file", "bin/run.sh", None, ("mode",)),
        ("renamed", "file", "docs/final.md", "docs/draft.md", ()),
        ("metadata_only", "directory", "docs", None, ("mtime_ns",)),
        ("deleted", "file", "temp/cache.dat", None, None),
        ("metadata_only", "directory", "temp", None, ("mtime_ns",)),
        ("added", "directory", "docs/api/new_empty", None, None),
        ("metadata_only", "directory", "docs/api", None, ("mtime_ns",)),
    },
    ("V1", "V2"): {
        ("deleted", "directory", "old", None, None),
        ("deleted", "file", "old/a.log", None, None),
        ("deleted", "file", "old/b.log", None, None),
        ("deleted", "directory", "old/deep", None, None),
        ("deleted", "file", "old/deep/c.log", None, None),
        ("metadata_only", "directory", ".", None, ("mtime_ns",)),
        ("deleted", "file", "src/copy2.txt", None, None),
        ("added", "file", "src/copy3.txt", None, None),
        ("metadata_only", "directory", "src", None, ("mtime_ns",)),
        ("modified", "symlink", "links/readme", None, ("target", "mtime_ns")),
        ("metadata_only", "directory", "links", None, ("mtime_ns",)),
        ("added", "file", "data/new.csv", None, None),
        ("metadata_only", "directory", "data", None, ("mtime_ns",)),
    },
    ("V2", "V3"): {
        ("modified", "file", "data/log.txt", None, ("size_bytes", "sha256", "mtime_ns")),
        ("added", "file", "temp/cache.dat", None, None),
        ("metadata_only", "directory", "temp", None, ("mtime_ns",)),
        ("deleted", "file", "src/plugins", None, None),
        ("added", "directory", "src/plugins", None, None),
        ("added", "file", "src/plugins/a.py", None, None),
        ("metadata_only", "directory", "src", None, ("mtime_ns",)),
        ("metadata_only", "file", "README.txt", None, ("mtime_ns",)),
    },
}


def materialize(spec, dest):
    os.mkdir(dest)
    paths = sorted((p for p in spec if p != "."), key=lambda p: (p.count("/"), p))
    for p in paths:
        e, full = spec[p], os.path.join(dest, p)
        if e["type"] == "directory":
            os.mkdir(full, 0o700)
        elif e["type"] == "file":
            with open(full, "wb") as f:
                f.write(e["content"])
            os.chmod(full, e["mode"])
        else:
            os.symlink(e["target"], full)
    for p in paths:
        e = spec[p]
        if e["type"] != "directory":
            os.utime(os.path.join(dest, p), ns=(e["mtime_ns"], e["mtime_ns"]), follow_symlinks=False)
    for p in sorted((p for p in spec if spec[p]["type"] == "directory"),
                    key=lambda p: (-p.count("/") if p != "." else 1, p)):
        e, full = spec[p], dest if p == "." else os.path.join(dest, p)
        os.chmod(full, e["mode"])
        os.utime(full, ns=(e["mtime_ns"], e["mtime_ns"]))


def build(dest):
    if os.path.lexists(dest):
        raise FileExistsError(f"fixture destination already exists: {dest}")
    os.mkdir(dest)
    specs = build_specs()
    for name in VERSIONS:
        materialize(specs[name], os.path.join(dest, name))
    return specs


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m engine.tests.make_fixture")
    p.add_argument("dest")
    build(p.parse_args(argv).dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
