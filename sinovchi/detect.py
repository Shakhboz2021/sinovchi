"""Repo'dan aniqlash: steklar plaginlardan (sinovchi.plugins), test turlari va buyruqlar taklifi. Faqat o'qiydi."""
from pathlib import Path

from . import levels, plugins
from .kinds import base

TESTS = {k for _, kinds in levels.TESTS for k in kinds}

_SKIP_DIRS = {".git", ".sinovchi", "build", "target", "node_modules", ".dart_tool", ".gradle", ".idea", "Pods",
              "vendor", "venv", ".venv", "_build", "site-packages"}


def _matches(repo: Path, markers) -> bool:
    for m in markers:
        if any(ch in m for ch in "*?["):
            if any(p.is_file() or p.suffix in (".xcodeproj", ".xcworkspace") for p in repo.glob(m)):     # Xcode loyihasi — papka
                return True
        elif (repo / m).is_file():
            return True
    return False


def _run_stack(plugin, st, repo: Path):
    """Bitta stek plagini: {'kinds', 'notes'} yoki None. Plagin xatosi — None va izoh."""
    if st["markers"] and not _matches(repo, st["markers"]) and st["gate"]:
        return None
    if st["function"]:
        try:
            d = plugins.function(plugin, st["function"])(repo)
        except Exception as e:  # noqa: BLE001 — tashqi plagin kodi
            return {"kinds": {}, "notes": [f"plagin {plugin.name}: aniqlashda xato — {type(e).__name__}: {e}"],
                    "failed": True}
        if not d:
            return None
        return {"kinds": dict(d.get("kinds") or {}), "notes": list(st["notes"]) + list(d.get("notes") or [])}
    return {"kinds": {k: dict(v) for k, v in st["kinds"].items()}, "notes": list(st["notes"])}


def detect(repo: Path, skip=()) -> dict:
    """{'stack', 'stacks', 'notes': [...], 'kinds': {kind_id: {...}}} — konfiguratsiya taklifi.

    Repo'dagi barcha steklar topiladi; `skip` — tekshirilmaydigan steklar (monorepo'da ildiz allaqachon qamraganlar).
    """
    repo = Path(repo).expanduser().resolve()
    res = {"path": str(repo), "stack": "other", "stacks": [], "tested": [], "notes": [], "kinds": {}}
    if not repo.is_dir():
        res["notes"].append("papka topilmadi")
        return res
    for plugin, st in plugins.registry().stacks():
        if st["name"] in skip:
            continue
        d = _run_stack(plugin, st, repo)
        if d is None:
            continue
        res["notes"] += d["notes"]
        if d.get("failed"):
            continue
        res["stacks"].append(st["name"])
        if any(base(k) in TESTS for k in d["kinds"]) or not st["function"]:      # to'liq TOML'dagi stek ichki papkalarni ham o'zi oladi
            res["tested"].append(st["name"])
        for kid, k in d["kinds"].items():
            res["kinds"][kid if kid not in res["kinds"] else f"{kid}:{st['name']}"] = k
    if res["stacks"]:
        res["stack"] = res["stacks"][0]
    else:
        res["notes"].append("tanish qurilish vositasi topilmadi")
    return res


def _flutter_shell(d: Path) -> bool:
    """Flutter loyihasining platforma papkasi (android/, ios/ …). U yerdagi `test` uchinchi tomon plaginlarining testlarini
    yuritadi (daqiqalab), shuning uchun faqat ilovaning o'z native testlari bo'lsa olinadi."""
    if d.name not in ("android", "ios", "macos", "linux", "windows", "web") or not (d.parent / "pubspec.yaml").is_file():
        return False
    return not any((d / "app/src/test").rglob("*Test.*"))


def projects(root: Path, depth: int = 2) -> list:
    """Monorepo: [(nisbiy yo'l, detect natijasi)]. Ildiz qamragan stek ichki papkalarda qayta olinmaydi
    (Gradle/Maven modullari, npm workspace'lari); topilgan loyiha ichiga kirilmaydi."""
    root = Path(root).expanduser().resolve()
    top = detect(root)
    out = [("", top)] if top["stacks"] else []
    covered = tuple(top["tested"])                         # ildizda testi topilmagan stek ichki papkalarda qidiriladi
    markers = [m for _, st in plugins.registry().stacks() for m in st["markers"]]

    def walk(d: Path, lvl: int):
        try:
            entries = sorted(e for e in d.iterdir() if e.is_dir())
        except OSError:
            return
        for e in entries:
            if e.name in _SKIP_DIRS or (e.name == "deps" and (d / "mix.exs").is_file()) or e.name.startswith(".") or e.is_symlink() or _flutter_shell(e):
                continue
            if _matches(e, markers):
                sub = detect(e, skip=covered)
                if sub["stacks"] and (sub["kinds"] or not set(sub["stacks"]) <= set(top["stacks"])):
                    if e.name == "android" and (d / "pubspec.yaml").is_file():     # faqat ilova moduli, plaginlarniki emas
                        for k in sub["kinds"].values():
                            k["cmd"] = [":app:test" if x == "test" else x for x in k.get("cmd", [])]
                    out.append((str(e.relative_to(root)), sub))
                    continue
            if lvl < depth:
                walk(e, lvl + 1)

    walk(root, 1)
    return out


def free_id(kid: str, key: str, kinds: dict) -> str:
    """Bir tur bir nechta repo'da: ikkinchisi «tur:repo» (detect bergan «tur:stek» bo'lsa — «tur:repo-stek»)."""
    if kid not in kinds:
        return kid
    base, _, extra = kid.partition(":")
    label = (f"{key}-{extra}" if extra else key)[:40]
    new, n = f"{base}:{label}", 2
    while new in kinds:
        new, n = f"{base}:{label[:37]}-{n}", n + 1
    return new


def add_kinds(kinds: dict, d: dict, key: str):
    """detect() natijasidagi turlarni konfiguratsiyaning [kinds] lug'atiga `key` repo'si uchun qo'shadi."""
    for kid, k in d["kinds"].items():
        kid = free_id(kid, key, kinds)
        entry = {"repo": key}
        if k.get("driver"):
            entry["driver"] = k["driver"]
        else:
            entry["cmd"] = k["cmd"]
            if k.get("reports"):
                entry["reports"] = k["reports"]
            entry["parser"] = k.get("parser") or ("junit" if k.get("reports") else "exit")
        for opt in ("rerun", "requires", "env", "timeout"):
            if k.get(opt):
                entry[opt] = k[opt]
        if k.get("enabled") is False:
            entry["enabled"] = False
        kinds[kid] = entry
