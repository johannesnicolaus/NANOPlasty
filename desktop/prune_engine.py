#!/usr/bin/env python3
"""Shrink a conda environment to what the NANOPlasty engine needs.

Keeps the programs of a few packages (plus blastn/makeblastdb from BLAST+), then deletes every
shared library in lib/ that none of the kept programs or Perl XS modules link to, directly or
indirectly. Uses `otool -L` on macOS and `readelf -d` on Linux.

Usage: prune_engine.py <env_dir>
"""
import json
import os
import subprocess
import sys
from pathlib import Path

KEEP_PACKAGES = {"perl", "kalign", "kalign3", "coreutils", "pigz", "bzip2"}
KEEP_BLAST = {"blastn", "makeblastdb", "blastdbcmd"}
LIB_EXTS = (".so", ".dylib", ".bundle")


def is_lib_name(name):
    return name.endswith(LIB_EXTS) or ".so." in name or (".dylib" in name)


def deps(path):
    """Basenames of the libraries a binary links to."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["otool", "-L", str(path)], capture_output=True, text=True).stdout
            return {Path(l.strip().split(" (")[0]).name for l in out.splitlines()[1:] if l.strip()}
        out = subprocess.run(["readelf", "-d", str(path)], capture_output=True, text=True).stdout
        return {l.split("[", 1)[1].split("]", 1)[0] for l in out.splitlines() if "(NEEDED)" in l}
    except OSError:
        return set()


def is_binary(path):
    try:
        with open(path, "rb") as f:
            magic = f.read(4)
    except OSError:
        return False
    return magic in (b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe")


def main(env):
    env = Path(env).resolve()
    meta = env / "conda-meta"
    keep_bin = set()
    for j in meta.glob("*.json"):
        info = json.loads(j.read_text())
        name = info.get("name")
        for f in info.get("files", []):
            if f.startswith("bin/"):
                base = f[4:]
                if name in KEEP_PACKAGES or (name == "blast" and base in KEEP_BLAST):
                    keep_bin.add(base)
    if not {"perl", "blastn", "makeblastdb", "kalign"} <= keep_bin:
        sys.exit(f"prune: expected programs missing from conda-meta: {sorted(keep_bin)[:20]}")

    removed = 0
    for d in ("bin", "sbin"):
        for p in (env / d).iterdir() if (env / d).exists() else []:
            if d == "sbin" or p.name not in keep_bin:
                p.unlink() if not p.is_dir() or p.is_symlink() else None
                removed += 1

    # kalign 3.6 pulls in Python for its bindings; the kalign program does not need it
    for py in (env / "lib").glob("python3*"):
        if py.is_dir():
            subprocess.run(["rm", "-rf", str(py)], check=True)

    # Index libraries by basename (top-level lib/ and its subfolders, except Perl's own tree)
    libs = {}
    for root, dirs, files in os.walk(env / "lib"):
        if Path(root) == env / "lib" / "perl5" or "perl5" in Path(root).relative_to(env).parts:
            dirs[:] = []
            continue
        for f in files:
            if is_lib_name(f):
                libs.setdefault(f, []).append(Path(root) / f)

    roots = [p for p in (env / "bin").iterdir() if p.is_file() and is_binary(p)]
    roots += [p for p in (env / "lib" / "perl5").rglob("*") if p.is_file() and p.name.endswith(LIB_EXTS)]
    needed, todo = set(), list(roots)
    while todo:
        for name in deps(todo.pop()):
            if name in needed or name not in libs:
                continue
            needed.add(name)
            for p in libs[name]:
                real = p.resolve()
                needed.add(real.name)
                todo.append(real)
    for name, paths in libs.items():
        if name not in needed:
            for p in paths:
                if p.exists() or p.is_symlink():
                    p.unlink()
                    removed += 1
    print(f"prune: kept {len(keep_bin)} programs and {len(needed)} libraries; removed {removed} files")


if __name__ == "__main__":
    main(sys.argv[1])
