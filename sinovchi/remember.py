"""Loyiha xotirasi: ro'yxatdan chiqarilgan loyiha qayta qo'shilganda noldan boshlanmasin.

`<data_dir>/profiles/<loyiha>/`: `config.toml` — oxirgi sozlama, `init.toml` — avtomatik aniqlangani, `memory.json` —
o'rganilgan natija, git holati va oxirgi yugurish. Kesh git'ga bog'langan: papka ildizi git repo bo'lsa va HEAD daraxti hamda
commit qilinmagan fayllar (holati, hajmi, vaqti) o'zgarmagan bo'lsagina ishlatiladi. Fayl mazmuni o'qilmaydi, repoga yozilmaydi.
Kalitga Sinovçi'ning o'rganuvchi kodi ham kiradi: vosita yangilansa, kesh o'zi eskiradi.
"""
import copy
import functools
import hashlib
import json
import os
import subprocess
import tomllib
from pathlib import Path

from . import config, gitguard, paths

SCHEMA = 1
CODE = ("study.py", "detect.py", "remember.py", "drivers/anyinput.py", "drivers/sectest.py")


def folder(project: str) -> Path:
    return paths.data_dir() / "profiles" / project


def _write(f: Path, text: str) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, f)


def read(project: str) -> dict:
    try:
        d = json.loads((folder(project) / "memory.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and d.get("schema") == SCHEMA else {}
    except (OSError, ValueError):
        return {}


def update(project: str, **parts) -> None:
    _write(folder(project) / "memory.json", json.dumps({**read(project), "schema": SCHEMA, **parts}, ensure_ascii=False) + "\n")


# --- git holati ---

def _git(root: Path, *args) -> str | None:
    try:
        p = subprocess.run(["git", "-C", str(root), *args], capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout.decode("utf-8", "surrogateescape").strip() if p.returncode == 0 else None


def state(root: Path) -> dict | None:
    """{commit, tree, dirty} yoki None — git'ga bog'lab bo'lmaydi (repo ildizi emas yoki git yo'q)."""
    if not (root / ".git").exists():
        return None
    dirty = gitguard.snapshot(root)
    if dirty is None:
        return None
    dirty = {k.encode("utf-8", "replace").decode("utf-8"): v for k, v in dirty.items()}
    return {"commit": _git(root, "rev-parse", "--verify", "-q", "HEAD") or "", "tree": _git(root, "rev-parse", "--verify", "-q", "HEAD^{tree}") or "",
            "dirty": dirty}


def states(cfg) -> dict:
    """Manba papkalari holati. Birortasi git'siz bo'lsa — {} (keshlanmaydi)."""
    from .study import _source_roots
    out = {str(p): state(p) for _, p in _source_roots(cfg)}
    return out if out and all(out.values()) else {}


def same(a: dict | None, b: dict | None) -> bool:
    def core(x):
        return {p: (s["tree"], s["dirty"]) for p, s in x.items()}
    return bool(a) and bool(b) and core(a) == core(b)


def changed(old: dict | None, new: dict | None) -> int | None:
    """Nechta fayl o'zgargan; bilib bo'lmasa — None."""
    if not old or not new or set(old) != set(new):
        return None
    n = 0
    for p, b in new.items():
        a = old[p]
        files = {k for k in set(a["dirty"]) | set(b["dirty"]) if a["dirty"].get(k) != b["dirty"].get(k)}
        if a["tree"] != b["tree"]:
            out = _git(Path(p), "diff", "--name-only", "--no-renames", "-z", a["tree"], b["tree"]) if a["tree"] and b["tree"] else None
            if out is None:
                return None                              # eski commit repoda qolmagan
            files |= {x for x in out.split("\0") if x}
        n += len(files)
    return n


@functools.cache
def code_key() -> str:
    h = hashlib.sha256()
    for f in CODE:
        h.update((Path(__file__).parent / f).read_bytes())
    return h.hexdigest()[:16]


# --- o'rganilgan natija ---

def _roots_key(cfg) -> list:
    from .study import _source_roots
    return [[n, str(p)] for n, p in _source_roots(cfg)]


def cached_scan(cfg, now: dict) -> dict | None:
    m = read(cfg.name).get("study") or {}
    if m.get("code") != code_key() or m.get("roots") != _roots_key(cfg) or not same(m.get("state"), now):
        return None
    return copy.deepcopy(m["scan"])


def keep_scan(cfg, now: dict, scan: dict) -> None:
    update(cfg.name, study={"code": code_key(), "roots": _roots_key(cfg), "state": now, "scan": scan} if now else None)


def keep_run(cfg, now: dict, run_id: str) -> None:
    update(cfg.name, run={"id": run_id, "state": now})


# --- sozlama ---

def keep_config(cfg) -> None:
    """Sozlamaning oxirgi nusxasi. Faqat ro'yxatdagi (standart joydagi) loyiha uchun."""
    if cfg.source and cfg.source.resolve() == paths.project_config(cfg.name).resolve():
        _write(folder(cfg.name) / "config.toml", cfg.source.read_text(encoding="utf-8"))


def keep_init(project: str, text: str) -> None:
    _write(folder(project) / "init.toml", text)


def _load(project: str):
    try:
        return config.load(folder(project) / "config.toml")
    except (config.ConfigError, OSError):
        return None


def exists(project: str) -> bool:
    return (folder(project) / "config.toml").is_file()


def fits(cfg, locs: list) -> bool:
    """Shu narsalarning hammasi sozlamada bormi va sozlamada ulardan boshqa manba yoki obyekt yo'qmi."""
    have = {str(r.path) for r in cfg.repos.values()} | {r.origin for r in cfg.repos.values() if r.origin} | {t.location for t in cfg.targets.values()}
    have |= {cfg.web.base_url if cfg.web else "", cfg.api.spec if cfg.api else ""}
    if not set(locs) <= have:
        return False
    roots = [r.path for r in cfg.repos.values() if str(r.path) in locs or r.origin in locs]
    return all(any(r.path.is_relative_to(x) for x in roots) for r in cfg.repos.values()) and all(t.location in locs for t in cfg.targets.values())


def find(locs: list, name: str | None = None) -> str | None:
    """Ro'yxatdan chiqarilgan shu loyihaning nomi (oxirgi ishlatilgani)."""
    base = paths.data_dir() / "profiles"
    names = [name] if name else [d.name for d in base.iterdir()] if base.is_dir() else []
    found = []
    for n in names:
        if not config.NAME_RX.match(n) or not exists(n) or paths.project_config(n).exists():
            continue
        cfg = _load(n)
        if cfg and cfg.name == n and fits(cfg, locs):
            found.append(((folder(n) / "config.toml").stat().st_mtime, n))
    return max(found)[1] if found else None


def is_same(project: str) -> bool:
    """Oxirgi o'rganishdan beri manba (git) ham, Sinovçi ham o'zgarmagan."""
    cfg, m = _load(project), read(project).get("study") or {}
    return bool(cfg) and m.get("code") == code_key() and same(m.get("state"), states(cfg))


def merge(text: str, old: str | None, fresh: str) -> tuple:
    """(sozlama, qo'shilganlar). Qo'lda o'zgartirilgan sozlama qoladi, unga faqat yangi aniqlangan manba va turlar qo'shiladi;
    qo'lda o'zgartirilmagan bo'lsa — yangi aniqlangani olinadi. Foydalanuvchi olib tashlagani (eskisida bor edi) qaytmaydi."""
    cur, new = tomllib.loads(text), tomllib.loads(fresh)
    was = tomllib.loads(old) if old else cur
    if old and cur == was:
        return fresh, sorted(set(new.get("kinds", {})) - set(cur.get("kinds", {})))
    add = {"repos": {}, "kinds": {}}
    for k, v in new.get("repos", {}).items():
        if k not in was.get("repos", {}) and k not in cur.get("repos", {}):
            add["repos"][k] = v
    repos = {"", *cur.get("repos", {}), *add["repos"]}
    for k, v in new.get("kinds", {}).items():
        if k not in was.get("kinds", {}) and k not in cur.get("kinds", {}) and v.get("repo", "") in repos:
            add["kinds"][k] = v
    if not add["repos"] and not add["kinds"]:
        return text, []
    out = text.rstrip("\n") + "\n\n" + config.dumps({k: v for k, v in add.items() if v})
    try:
        config.parse(tomllib.loads(out))
    except (config.ConfigError, tomllib.TOMLDecodeError):
        return text, []                                  # qo'lda yozilgan ko'rinishga qo'shib bo'lmadi
    return out, [*add["repos"], *add["kinds"]]


def about(cfg, now: dict, cached: bool, before: dict | None) -> dict:
    """profile.json dagi `memory`: nima eslab qolingan va kod o'zgarganmi."""
    from .run import list_runs
    run = read(cfg.name).get("run") or {}
    ok = run.get("id") in list_runs(cfg.name)
    commits = [s["commit"][:7] for s in now.values() if s["commit"]]
    return {"git": bool(now), "cached": cached, "commit": ", ".join(commits), "dirty": sum(len(s["dirty"]) for s in now.values()),
            "changed": 0 if cached else changed(before, now), "last_run": run["id"] if ok else "",
            "same_since_run": ok and same(run.get("state"), now)}
