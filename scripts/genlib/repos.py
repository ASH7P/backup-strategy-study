import hashlib
import os
import subprocess
from pathlib import Path

from .common import StopCondition, apply_dir_metadata, log, parent_of
from .content import iter_content

LOCAL_SCHEME = "local-test:"
GIT_ENV = {"GIT_AUTHOR_NAME": "fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
           "GIT_COMMITTER_NAME": "fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
           "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+0000", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+0000"}


def git(cwd, *args, env=None):
    cmd = ["git", "-c", "core.autocrlf=false", "-c", "core.symlinks=true", "-c", "core.fileMode=true", *args]
    full_env = {**os.environ, **(env or {})}
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, env=full_env)
    if res.returncode:
        raise StopCondition(f"git {' '.join(args)} failed: {res.stderr.decode(errors='replace').strip()}")
    return res.stdout


def build_local_test_repo(path, tag, seed_text):
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    files = {}
    for pkg in range(3):
        for mod in range(8):
            files[f"src/pkg{pkg}/module_{mod}.txt"] = 300 + (pkg * 8 + mod) * 97
        files[f"src/pkg{pkg}/__init__.txt"] = 0
    for i in range(12):
        files[f"docs/topic_{i:02d}.md"] = 900 + i * 211
    for i in range(6):
        files[f"tests/data/case_{i}.json"] = 400 + i * 333
    for rel, size in files.items():
        full = path / rel
        full.parent.mkdir(parents=True, exist_ok=True)
        seed = hashlib.sha256(f"{seed_text}|{rel}".encode()).digest()
        with open(full, "wb") as f:
            if size:
                for chunk in iter_content(Path(rel).suffix, size, seed):
                    f.write(chunk)
    run = path / "bin" / "run.sh"
    run.parent.mkdir()
    run.write_text("#!/bin/sh\necho test repository\n")
    run.chmod(0o755)
    os.symlink("docs/topic_00.md", path / "README.md")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "test repository", env=GIT_ENV)
    git(path, "tag", "-a", tag, "-m", f"release {tag}", env=GIT_ENV)


def acquire(cfg, key, clone_dir):
    ds = cfg["datasets"][key]
    url, tag, pinned = ds["repository_url"], ds["release_tag"], ds["commit_sha"]
    if url.startswith(LOCAL_SCHEME):
        origin = clone_dir.parent / f"{clone_dir.name}.origin"
        if not origin.exists():
            build_local_test_repo(origin, tag, url)
        url = origin.resolve().as_uri()
    if not clone_dir.exists():
        clone_dir.mkdir(parents=True)
        git(clone_dir, "init", "-q")
        git(clone_dir, "remote", "add", "origin", url)
        log(f"  fetching {ds['repository_url']} tag {tag}")
        git(clone_dir, "fetch", "-q", "--depth", "1", "--no-tags", "origin", f"refs/tags/{tag}:refs/tags/{tag}")
        git(clone_dir, "checkout", "-q", "--detach", f"refs/tags/{tag}")
    head = git(clone_dir, "rev-parse", "HEAD").decode().strip()
    if head != pinned:
        raise StopCondition(f"{key}: HEAD {head} does not match pinned commit {pinned}")
    tag_commit = git(clone_dir, "rev-parse", f"refs/tags/{tag}^{{commit}}").decode().strip()
    if tag_commit != pinned:
        raise StopCondition(f"{key}: tag {tag} resolves to {tag_commit}, not {pinned}")
    status = git(clone_dir, "status", "--porcelain", "--untracked-files=all", "--ignored").decode().strip()
    if status:
        raise StopCondition(f"{key}: checkout is not clean:\n{status[:500]}")
    entries = []
    for rec in git(clone_dir, "ls-files", "-s", "-z").split(b"\0"):
        if not rec:
            continue
        meta, raw_path = rec.split(b"\t", 1)
        mode, blob, stage = meta.decode().split()
        if stage != "0":
            raise StopCondition(f"{key}: unmerged index entry {raw_path!r}")
        entries.append((mode, blob, os.fsdecode(raw_path)))
    gitlinks = [p for m, _, p in entries if m == "160000"]
    if gitlinks:
        raise StopCondition(f"{key}: repository contains gitlinks/submodules: {gitlinks[:10]}")
    unknown = sorted({m for m, _, _ in entries} - {"100644", "100755", "120000"})
    if unknown:
        raise StopCondition(f"{key}: unhandled git file modes {unknown}")
    tag_object = git(clone_dir, "rev-parse", f"refs/tags/{tag}").decode().strip()
    return {"repository_url": ds["repository_url"], "release_tag": tag, "tag_object": tag_object,
            "commit_sha": head, "entries": entries, "gitmodules_present": (clone_dir / ".gitmodules").exists()}


def copy_tracked_tree(clone_dir, entries, v0_dir, t0):
    v0_dir.mkdir(parents=True)
    state = {"": {"type": "directory", "mode": 0o755, "mtime_ns": t0}}
    for mode, _, rel in sorted(entries, key=lambda e: e[2]):
        parent = parent_of(rel)
        chain = []
        while parent and parent not in state:
            chain.append(parent)
            parent = parent_of(parent)
        for d in reversed(chain):
            (v0_dir / d).mkdir()
            state[d] = {"type": "directory", "mode": 0o755, "mtime_ns": t0}
        src, dst = clone_dir / rel, v0_dir / rel
        if mode == "120000":
            if not src.is_symlink():
                raise StopCondition(f"{rel}: tracked as a symlink but checked out as a regular file")
            target = os.readlink(src)
            os.symlink(target, dst)
            os.utime(dst, ns=(t0, t0), follow_symlinks=False)
            state[rel] = {"type": "symlink", "mode": os.lstat(dst).st_mode & 0o7777, "mtime_ns": t0, "target": target}
            continue
        if src.is_symlink() or not src.is_file():
            raise StopCondition(f"{rel}: expected a regular file in the checkout")
        data = src.read_bytes()
        file_mode = 0o755 if mode == "100755" else 0o644
        with open(dst, "xb") as f:
            f.write(data)
        os.chmod(dst, file_mode)
        os.utime(dst, ns=(t0, t0))
        state[rel] = {"type": "file", "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                      "mode": file_mode, "mtime_ns": t0}
    apply_dir_metadata(v0_dir, state)
    return state
