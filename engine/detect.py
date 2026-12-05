import argparse
import json
import sys
from collections import Counter

from engine import manifest as mf

FIELDS = {
    "file": ("size_bytes", "sha256", "mode", "mtime_ns"),
    "directory": ("mode", "mtime_ns"),
    "symlink": ("target", "mode", "mtime_ns"),
}
CONTENT_FIELDS = ("sha256", "target")
LABELS = ("added", "deleted", "modified", "renamed", "metadata_only")


def _file_hashes(entries):
    return Counter(e["sha256"] for e in entries.values() if e["type"] == "file")


def compare(reference, current):
    ref = reference["entries"] if reference is not None else {}
    cur = current["entries"]

    added, deleted, changes, unchanged = [], [], [], []
    for path in sorted(ref.keys() | cur.keys()):
        r, c = ref.get(path), cur.get(path)
        if r is None:
            added.append(path)
        elif c is None:
            deleted.append(path)
        elif r["type"] != c["type"]:
            deleted.append(path)
            added.append(path)
        else:
            fields = [f for f in FIELDS[c["type"]] if r.get(f) != c.get(f)]
            if not fields:
                unchanged.append({"path": path, "type": c["type"]})
            else:
                label = "modified" if any(f in CONTENT_FIELDS for f in fields) else "metadata_only"
                changes.append({"path": path, "type": c["type"], "change": label,
                                "changed_fields": fields})

    deletions = [{"path": p, "type": ref[p]["type"]} for p in deleted]
    copy = sorted(set(added) | {ch["path"] for ch in changes})

    ref_hashes, cur_hashes = _file_hashes(ref), _file_hashes(cur)
    gone = {ref[p]["sha256"]: p for p in deleted
            if ref[p]["type"] == "file" and ref_hashes[ref[p]["sha256"]] == 1}
    renamed_from = {}
    for p in added:
        e = cur[p]
        if e["type"] == "file" and cur_hashes[e["sha256"]] == 1 and e["sha256"] in gone:
            renamed_from[p] = gone[e["sha256"]]
    renamed_sources = set(renamed_from.values())

    for p in added:
        if p in renamed_from:
            changes.append({"path": p, "type": "file", "change": "renamed",
                            "source": renamed_from[p], "changed_fields": []})
        else:
            changes.append({"path": p, "type": cur[p]["type"], "change": "added"})
    for d in deletions:
        if d["path"] not in renamed_sources or d["type"] != "file":
            changes.append({"path": d["path"], "type": d["type"], "change": "deleted"})

    changes.sort(key=lambda ch: (ch["path"], ch["change"]))
    summary = {label: 0 for label in LABELS}
    for ch in changes:
        summary[ch["change"]] += 1
    summary["unchanged"] = len(unchanged)
    return {"copy": copy, "deletions": deletions, "changes": changes,
            "unchanged": unchanged, "summary": summary}


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m engine.detect")
    p.add_argument("reference", help="reference manifest JSON")
    p.add_argument("current", help="current manifest JSON")
    a = p.parse_args(argv)
    json.dump(compare(mf.load(a.reference), mf.load(a.current)), sys.stdout, indent=1)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
