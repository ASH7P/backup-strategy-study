import os
import subprocess

BACKUP_FLAGS = ("-a", "--whole-file")
RESTORE_FLAGS = ("-a", "--whole-file", "-I")


class RsyncError(Exception):
    pass


def write_list(paths, list_path):
    with open(list_path, "wb") as f:
        for p in paths:
            if p == ".":
                continue
            if "\n" in p or "\r" in p:
                raise ValueError(f"path contains a line break, cannot be listed for rsync: {p!r}")
            f.write(b"./" + os.fsencode(p) + b"\n")


def run(flags, list_path, src, dst):
    cmd = ["rsync", *flags, f"--files-from={list_path}",
           os.path.join(src, ""), os.path.join(dst, "")]
    r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if r.returncode != 0:
        raise RsyncError(f"rsync exited with {r.returncode}: {r.stderr.decode(errors='replace').strip()}")
