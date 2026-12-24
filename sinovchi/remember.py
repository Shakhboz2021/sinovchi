"""Loyiha xotirasi: ro'yxatdan chiqarilgan loyiha qayta qo'shilganda noldan boshlanmasin.

`<data_dir>/profiles/<loyiha>/`: `config.toml` — oxirgi sozlama, `init.toml` — avtomatik aniqlangani, `memory.json` — oxirgi
o'rganish va yugurishdagi holat, `bases/` — yugurish paytidagi fayllar belgisi (`run --changed` shundan beri nima o'zgarganini biladi).
Fayllarning o'zi haqidagi xarita loyiha ichida: `.sinovchi/` (atlas.py). Bu yerga fayl mazmuni yozilmaydi.
"""
import json
import os
import tomllib
from pathlib import Path

from . import atlas, config, paths, targets
from .redact import redact

SCHEMA = 2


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


# --- xarita bilan solishtirish ---

def _digest(maps: dict) -> dict:
    return {str(p): atlas.digest(m) for p, m in maps.items()}


def keep_study(cfg, maps: dict) -> None:
    update(cfg.name, study={"code": atlas.code_key(), "roots": _digest(maps)})


def _bases(project: str) -> Path:
    return folder(project) / "bases"


def _slim(m: dict) -> dict:
    """Asos uchun yetarlisi: mazmun belgisi va importlar (o'chirilgan faylning ta'sirini bilish uchun)."""
    out = {}
    for r, e in m["files"].items():
        f = {k: v for k, v in (e.get("f") or {}).items() if k in ("test", "pub", "npm", "pkg", "l")}
        if "u" in f.get("l", {}):                        # ishlatilgan nomlar ro'yxati katta, eskisi kerak emas
            f["l"] = {k: v for k, v in f["l"].items() if k != "u"}
        out[r] = {"h": e["h"], **({"f": f} if f else {})}
    return out


def keep_run(cfg, maps: dict, run_id: str, full: dict) -> None:
    """full: {tur id: {"sig": sozlama belgisi, "failed": yiqilganlar}} — shu yugurishda to'liq bajarilganlar (`run --changed` asosi)."""
    m = read(cfg.name)
    kinds = {**(m.get("full") or {}), **{k: {"run": run_id, **v} for k, v in full.items()}}
    d = _bases(cfg.name)
    _write(d / f"{run_id}.json", json.dumps({str(p): _slim(x) for p, x in maps.items()}, ensure_ascii=False, separators=(",", ":")))
    keep = {v["run"] for v in kinds.values()} | {run_id}
    for f in d.glob("*.json"):
        if f.stem not in keep:
            f.unlink(missing_ok=True)
    update(cfg.name, run={"id": run_id, "roots": _digest(maps)}, full=kinds)


def base(project: str, run_id: str) -> dict | None:
    """Yugurish paytidagi fayllar: {ildiz: {fayl: {"h", "f"}}}."""
    try:
        d = json.loads((_bases(project) / f"{run_id}.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def delta(cfg, maps: dict, olds: dict) -> dict:
    """Oxirgi tekshiruvdan (bo'lmasa — oxirgi o'rganishdan) beri o'zgarish va uning ta'siri."""
    rid = (read(cfg.name).get("run") or {}).get("id")
    was = base(cfg.name, rid) if rid else None
    out = {"since": f"oxirgi tekshiruvdan beri ({rid})" if was else "oldingi o'rganishdan beri" if maps and all(olds.values()) else "",
           "changed": [], "affected": [], "tests": [], "wide": []}
    if not out["since"]:
        return out
    from .study import _source_roots
    roots = _source_roots(cfg)
    for name, p in roots:
        old = (was.get(str(p)) or {}) if was else olds[p]["files"]
        new = maps[p]["files"]
        diff = sorted(r for r in set(old) | set(new) if (old.get(r) or {}).get("h") != (new.get(r) or {}).get("h"))
        if diff:
            pre = f"{name}/" if len(roots) > 1 else ""
            for k, v in atlas.impact(new, old, diff).items():
                out[k] += [pre + x for x in v]
    return out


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
    """Loyiha oxirgi o'rganilganidan beri fayllar ham, Sinovçi ham o'zgarmagan."""
    from . import study
    cfg, m = _load(project), read(project).get("study") or {}
    if not cfg or not m.get("roots") or m.get("code") != atlas.code_key():
        return False
    return m["roots"] == _digest(study.look(cfg))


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


def about(cfg, maps: dict, olds: dict, d: dict) -> dict:
    """profile.json dagi `memory`: nima qayta o'qildi, nima o'zgargan va nimaga ta'sir qiladi."""
    from .run import list_runs
    run = read(cfg.name).get("run") or {}
    ok = run.get("id") in list_runs(cfg.name)
    known = bool(maps) and all(olds.values())
    changed = sum(len(atlas.changes(atlas.hashes(olds[p]), atlas.hashes(m))) for p, m in maps.items()) if known else None
    heads = [atlas._git(p, "rev-parse", "--short=7", "-q", "--verify", "HEAD") for p in maps if (p / ".git").exists()]
    dirty = [atlas._git(p, "status", "--porcelain", "-z") for p in maps if (p / ".git").exists()]
    return {"git": bool(heads), "cached": known and not any(m["read"] for m in maps.values()), "commit": ", ".join(h.strip() for h in heads if h),
            "dirty": sum(x.count("\0") for x in dirty if x), "changed": changed, "read": sum(m["read"] for m in maps.values()),
            "total": sum(len(m["files"]) for m in maps.values()), "last_run": run["id"] if ok else "",
            "same_since_run": ok and bool(maps) and run.get("roots") == _digest(maps),
            "impact": {"since_run": bool(run) and "tekshiruv" in d["since"], **{k: len(d[k]) for k in ("changed", "affected", "tests", "wide")}}}


def target_maps(cfg, context: str, last: dict | None = None) -> list:
    """apk, fayl, web, image uchun `<nom>.sinovchi`. last — oxirgi yugurish xulosasi (berilmasa, eskisi qoladi)."""
    items = list(cfg.targets.values())
    if cfg.web:
        items.append(targets.Target("web", cfg.web.base_url, "web"))
    if cfg.api:
        items.append(targets.Target("api", cfg.api.spec, "api"))
    out = []
    for t in items:
        try:
            f, now = atlas.target_file(cfg, t), atlas.identity(t)
            old = atlas.read_file(f) or {}
            run = {**last, "sha": now} if last else old.get("last_run")
            same = bool(now and run and run.get("sha") == now)
            out.append(str(atlas.write_file(f, t.name, t.kind, context or old.get("context") or f"# {t.name} ({t.kind})\n\nHali o'rganilmagan: sinovchi study -p {cfg.name}\n", project=cfg.name, location=redact(t.location), sha=now,
                                            last_run=run, same_since_run=same)))
        except OSError:
            continue                                     # yozib bo'lmadi — tekshiruvga ta'sir qilmaydi
    return out
