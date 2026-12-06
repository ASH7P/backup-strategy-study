import hashlib
import os
import stat

CLASSES = ("missing", "unexpected", "type", "content", "mode", "mtime", "target")
MAX_EXAMPLES = 20


def _type(st_mode):
    if stat.S_ISREG(st_mode):
        return "file"
    if stat.S_ISDIR(st_mode):
        return "directory"
    if stat.S_ISLNK(st_mode):
        return "symlink"
    return f"other:{stat.S_IFMT(st_mode):o}"


def _sha256(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _record(path, st):
    kind = _type(st.st_mode)
    rec = {"type": kind, "mode": stat.S_IMODE(st.st_mode), "mtime_ns": st.st_mtime_ns}
    if kind == "file":
        rec["size"] = st.st_size
        rec["sha256"] = _sha256(path)
    elif kind == "symlink":
        rec["target"] = os.readlink(path)
    return rec


def walk(root):
    st = os.lstat(root)
    if not stat.S_ISDIR(st.st_mode):
        raise NotADirectoryError(f"not a directory: {root}")
    out = {".": _record(root, st)}
    stack = [(root, "")]
    while stack:
        abs_dir, rel_dir = stack.pop()
        with os.scandir(abs_dir) as it:
            for de in it:
                rel = rel_dir + de.name
                rec = _record(de.path, de.stat(follow_symlinks=False))
                out[rel] = rec
                if rec["type"] == "directory":
                    stack.append((de.path, rel + "/"))
    return out


def compare(restored, expected):
    got, exp = walk(restored), walk(expected)
    found = {c: [] for c in CLASSES}
    found["missing"] = sorted(set(exp) - set(got))
    found["unexpected"] = sorted(set(got) - set(exp))
    for p in sorted(set(exp) & set(got)):
        g, e = got[p], exp[p]
        if g["type"] != e["type"]:
            found["type"].append(p)
            continue
        if e["type"] == "file" and (g["size"], g["sha256"]) != (e["size"], e["sha256"]):
            found["content"].append(p)
        if e["type"] == "symlink" and g["target"] != e["target"]:
            found["target"].append(p)
        if g["mode"] != e["mode"]:
            found["mode"].append(p)
        if g["mtime_ns"] != e["mtime_ns"]:
            found["mtime"].append(p)
    failing = set().union(*found.values())
    return {
        "pass": not failing,
        "entries_expected": len(exp),
        "entries_restored": len(got),
        "failures": len(failing),
        "counts": {c: len(found[c]) for c in CLASSES},
        "examples": {c: found[c][:MAX_EXAMPLES] for c in CLASSES},
    }
