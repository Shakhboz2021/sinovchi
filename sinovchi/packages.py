"""O'rnatilgan `node_modules` ni toza nusxaga ko'chirish (0024).

Copy-on-write: joy ham, vaqt ham deyarli ketmaydi, asl papkaga yozilmaydi (Vitest keshini shu papkaga yozadi, shuning uchun havola emas).
Internet va `npm ci` yo'q. Papkadagi paketlar commit'nikiga mos bo'lmasa ko'chirilmaydi, sababi qaytadi.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

LOCKS = {"package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "pnpm-workspace.yaml"}
KEYS = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies", "overrides", "resolutions", "workspaces", "pnpm")
PLAIN_LIMIT = 1024 ** 3                                  # copy-on-write yo'q joyda oddiy nusxa chegarasi


def folders(root: Path, git) -> list:
    """Papkadagi, git'da yo'q `node_modules` lar (workspace'da bir nechta bo'ladi)."""
    out = set()
    for extra in (("--ignored",), ()):
        out |= set(git(root, "ls-files", "--others", *extra, "--exclude-standard", "--directory", "-z").split("\0"))
    return sorted(x.rstrip("/") for x in out if PurePosixPath(x).name == "node_modules" and (root / x).is_dir() and not (root / x.rstrip("/")).is_symlink())


def _lists(root: Path, git) -> dict:
    """{fayl: paketlar ro'yxatiga ta'sir qiladigan qismi}. Skript yoki versiya o'zgargani paketlarni eskirtirmaydi."""
    out = {}
    for r in git(root, "ls-files", "-z").split("\0"):
        name, f = PurePosixPath(r).name, root / r
        if name not in LOCKS | {"package.json"} or "node_modules" in PurePosixPath(r).parts or not f.is_file():
            continue
        data = f.read_bytes()
        if name == "package.json":
            try:
                d = json.loads(data)
                data = {k: d[k] for k in KEYS if d.get(k)} if isinstance(d, dict) else data
            except ValueError:
                pass
        out[r] = data
    return out


def _stale(root: Path, place: str) -> str:
    """npm o'rnatganini o'zi yozib qo'yadi: lock yangilanib, `npm ci` qilinmagan bo'lsa shu yerda ko'rinadi."""
    lock = (root / place).parent / "package-lock.json"
    try:
        want = json.loads(lock.read_text(encoding="utf-8"))["packages"]
        have = json.loads((root / place / ".package-lock.json").read_text(encoding="utf-8"))["packages"]
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    for name in sorted((set(want) | set(have)) - {""}):
        a, b = want.get(name), have.get(name)
        if not name.startswith("node_modules/") or a and (a.get("optional") or a.get("devOptional") or a.get("peer") or a.get("link")):
            continue
        if not a or not b or a.get("version") != b.get("version"):
            return name.rsplit("node_modules/", 1)[-1]
    return ""


def _outside(root: Path, place: str) -> str:
    """Asl papkaga (yoki git ildizidan tashqariga nisbiy) ishora qiladigan havola: nusxada asl kod sinalib qolardi."""
    top, todo = os.path.realpath(root), [os.path.realpath(root / place)]
    while todo:
        with os.scandir(todo.pop()) as it:
            for e in it:
                if e.is_symlink():
                    to = os.readlink(e.path)
                    full = os.path.realpath(e.path)
                    inside = full == top or full.startswith(top + os.sep)
                    if inside if os.path.isabs(to) else not inside:
                        return os.path.relpath(e.path, top)
                elif e.is_dir():
                    todo.append(e.path)
    return ""


def _copy(src: Path, dst: Path) -> str:
    """Bo'sh satr — ko'chirildi, aks holda sababi."""
    if sys.platform == "darwin":
        import ctypes
        try:
            if ctypes.CDLL(None).clonefile(os.fsencode(src), os.fsencode(dst), 1) == 0:
                return ""
        except (AttributeError, OSError):
            pass
    elif shutil.which("cp") and subprocess.run(["cp", "-a", "--reflink=always", str(src), str(dst)], capture_output=True).returncode == 0:
        return ""
    shutil.rmtree(dst, ignore_errors=True)
    size = 0
    for d, _, files in os.walk(src):
        size += sum(os.lstat(os.path.join(d, n)).st_size for n in files)
        if size > PLAIN_LIMIT:
            return "node_modules 1 GB dan katta, fayl tizimi esa copy-on-write qila olmaydi"
    try:
        shutil.copytree(src, dst, symlinks=True)
    except (OSError, shutil.Error) as e:
        shutil.rmtree(dst, ignore_errors=True)
        return f"node_modules ko'chirilmadi: {type(e).__name__}"
    return ""


def place(root: Path, clone: Path, git, known: set) -> str:
    """Papkadagi `node_modules` larni nusxaga qo'yadi. Bo'sh satr — qo'yildi yoki kerak emas, aks holda sababi.
    `known` — shu tekshiruvda havolalari ko'rilganlar: katta papkada bu bir necha soniya oladi."""
    found = [x for x in folders(root, git) if not (clone / x).exists() and (clone / x).parent.is_dir()]
    if not found:
        return ""
    ours, theirs = _lists(root, git), _lists(clone, git)
    differ = sorted(r for r in set(ours) | set(theirs) if ours.get(r) != theirs.get(r))
    if differ:
        return "papkadagi node_modules bu commit'niki emas, farqi: " + ", ".join(differ[:3])
    for x in found:
        old = _stale(root, x)
        if old:
            return f"{x} lock fayldan farq qiladi ({old}): npm ci qilinmagan"
        link = "" if x in known else _outside(root, x)
        if link:
            return f"node_modules ichida asl papkaga bog'langan havola bor: {link}"
        known.add(x)
    for x in found:
        why = _copy(root / x, clone / x)
        if why:
            return why
    return ""
