import argparse
import hashlib
import json
import os
import stat
import sys
import time

SCHEMA_VERSION = 1
ROOT = "."


class UnsupportedFileType(Exception):
    pass


def _sha256(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _entry(abs_path, st):
    mode = stat.S_IMODE(st.st_mode)
    if stat.S_ISREG(st.st_mode):
        return {"type": "file", "size_bytes": st.st_size, "sha256": _sha256(abs_path),
                "mode": mode, "mtime_ns": st.st_mtime_ns}
    if stat.S_ISDIR(st.st_mode):
        return {"type": "directory", "mode": mode, "mtime_ns": st.st_mtime_ns}
    if stat.S_ISLNK(st.st_mode):
        return {"type": "symlink", "target": os.readlink(abs_path), "mode": mode,
                "mtime_ns": st.st_mtime_ns}
    raise UnsupportedFileType(f"unsupported file type (mode {oct(st.st_mode)}): {abs_path}")


def scan(root):
    root = os.path.abspath(root)
    st = os.lstat(root)
    if not stat.S_ISDIR(st.st_mode):
        raise NotADirectoryError(f"source is not a directory: {root}")
    entries = {ROOT: _entry(root, st)}
    stack = [(root, "")]
    while stack:
        abs_dir, rel_dir = stack.pop()
        with os.scandir(abs_dir) as it:
            for de in it:
                rel = rel_dir + de.name
                st = de.stat(follow_symlinks=False)
                entry = _entry(de.path, st)
                entries[rel] = entry
                if entry["type"] == "directory":
                    stack.append((de.path, rel + "/"))
    files = [e for e in entries.values() if e["type"] == "file"]
    return {
        "schema_version": SCHEMA_VERSION,
        "file_count": len(files),
        "total_bytes": sum(e["size_bytes"] for e in files),
        "entries": dict(sorted(entries.items())),
    }


def write(manifest, path):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="ascii") as f:
        json.dump(manifest, f, indent=1)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def load(path):
    with open(path, encoding="ascii") as f:
        manifest = json.load(f)
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"unsupported manifest schema_version in {path}")
    return manifest


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m engine.manifest")
    p.add_argument("source")
    p.add_argument("-o", "--output", required=True)
    a = p.parse_args(argv)
    t0 = time.perf_counter()
    try:
        m = scan(a.source)
    except (UnsupportedFileType, NotADirectoryError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    scan_seconds = time.perf_counter() - t0
    write(m, a.output)
    print(json.dumps({"manifest": os.path.abspath(a.output), "file_count": m["file_count"],
                      "total_bytes": m["total_bytes"], "entry_count": len(m["entries"]),
                      "scan_seconds": scan_seconds}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
