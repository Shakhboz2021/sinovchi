"""Iz qoldirmaslik nazorati: yugurishdan oldin va keyin `git status` solishtiriladi.

.gitignore'dagi fayllar (build papkalari) hisobga olinmaydi. Farq bo'lsa — vosita yoki test buyrug'i
repo'da kuzatiladigan fayl qoldirgan: suite «error» bo'ladi.
"""
import subprocess
from pathlib import Path


def snapshot(repo: Path):
    """{yo'l: holat} yoki None (git repo emas / git yo'q)."""
    try:
        p = subprocess.run(["git", "-C", str(repo), "status", "--porcelain=v1", "-z", "--untracked-files=all"],
                           capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    out = {}
    items = p.stdout.decode("utf-8", "replace").split("\0")
    i = 0
    while i < len(items):
        it = items[i]
        if len(it) > 3:
            st, path = it[:2], it[3:]
            out[path] = st
            if st[0] in "RC":  # nomi o'zgargan: keyingi element — eski nom
                i += 1
        i += 1
    # o'zgargan fayl mazmuni ham hisobga olinsin (oldin ham o'zgargan bo'lgan fayl yana o'zgarsa)
    for path, st in list(out.items()):
        f = Path(repo) / path
        try:
            s = f.stat()
            out[path] = f"{st}:{s.st_size}:{s.st_mtime_ns}"
        except OSError:
            pass
    return out


def diff(before, after) -> list:
    if before is None or after is None:
        return []
    keys = set(before) | set(after)
    return sorted(k for k in keys if before.get(k) != after.get(k))
