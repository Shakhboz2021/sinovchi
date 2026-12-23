"""Flutter: `flutter test --machine` hodisalarini o'qish, test fayllarini unit / widget / golden ga ajratish,
`dart analyze --format=machine` natijasini o'qish, golden farq rasmlarini repo'dan natija papkasiga ko'chirish."""
import json
import re
import shutil
from pathlib import Path

from ..redact import redact
from ..results import MSG_LIMIT, Case

DEFAULT_SELECT = {"mob.unit": "unit", "mob.widget": "widget", "mob.golden": "golden"}
_WIDGET = re.compile(r"\btestWidgets\s*\(")
_UNIT = re.compile(r"\b(test|blocTest)\s*[<(]")


def classify(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if "matchesGoldenFile" in text:
        return "golden"
    if _WIDGET.search(text):
        return "widget"
    if _UNIT.search(text):
        return "unit"
    return None


def select_files(repo: Path, select: str, test_dir: str = "test") -> list:
    root = repo / test_dir
    if not root.is_dir():
        return []
    files = sorted(p for p in root.rglob("*_test.dart") if "failures" not in p.parts)
    if select == "all":
        return [str(p.relative_to(repo)) for p in files]
    return [str(p.relative_to(repo)) for p in files if classify(p) == select]


def parse_machine(text: str, repo: Path | None = None) -> list:
    """`flutter test --machine` → Case'lar. Yuklanishda yiqilgan fayl ham Case bo'ladi (error)."""
    suites, tests, errors, prints, cases = {}, {}, {}, {}, []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        t = e.get("type")
        if t == "suite":
            suites[e["suite"]["id"]] = e["suite"].get("path") or ""
        elif t == "testStart":
            tests[e["test"]["id"]] = {**e["test"], "start": e.get("time", 0)}
        elif t == "error":
            errors.setdefault(e.get("testID"), []).append(
                (e.get("error") or "") + ("\n" + e["stackTrace"] if e.get("stackTrace") else ""))
        elif t == "print":
            prints.setdefault(e.get("testID"), []).append(e.get("message") or "")
        elif t == "testDone":
            tid = e.get("testID")
            info = tests.get(tid, {})
            errs = errors.get(tid, [])
            if e.get("hidden") and not errs:
                continue
            path = suites.get(info.get("suiteID"), "")
            if repo is not None and path:
                try:
                    path = str(Path(path).resolve().relative_to(Path(repo).resolve()))
                except ValueError:
                    pass
            name = info.get("name") or f"test {tid}"
            if name.startswith("loading "):
                name = f"yuklanish: {path or name[8:]}"
            res = e.get("result")
            if e.get("skipped"):
                st = "skipped"
                msg = (info.get("metadata") or {}).get("skipReason") or ""
            elif res == "success":
                st, msg = "passed", ""
            else:
                st = "failed" if res == "failure" else "error"
                details = "\n".join(errs)
                pr = "\n".join(prints.get(tid, []))
                msg = details if not pr else f"{details}\n{pr}"
            cases.append(Case(name=redact(name), status=st, classname=redact(path),
                              duration=max(0.0, (e.get("time", 0) - info.get("start", 0)) / 1000.0),
                              message=redact(msg.strip())[:MSG_LIMIT]))
    return cases


def parse_analyze(text: str, repo: Path | None = None) -> list:
    """`dart analyze --format=machine`: SEVERITY|TYPE|CODE|FILE|LINE|COL|LEN|MESSAGE → static topilmalar."""
    out = []
    for line in text.splitlines():
        parts = line.strip().split("|", 7)
        if len(parts) != 8 or parts[0] not in ("ERROR", "WARNING", "INFO"):
            continue
        sev = parts[0].lower()
        f = parts[3]
        if repo is not None:
            try:
                f = str(Path(f).resolve().relative_to(Path(repo).resolve()))
            except ValueError:
                pass
        out.append((sev, parts[2], f"{f}:{parts[4]}", parts[7].replace("\\|", "|")))
    return out


def collect_failures(repo: Path, test_dir: str, before: set, since: float, dest: Path) -> list:
    """Golden testlar yozgan `failures/*.png` larni (shu yugurishda paydo bo'lganlarini) natija papkasiga ko'chiradi.
    Qaytaradi: [(test papkasi nisbiy yo'li, ko'chirilgan fayl)]."""
    moved = []
    root = repo / test_dir
    if not root.is_dir():
        return moved
    for p in sorted(root.rglob("failures/*.png")):
        rel = str(p.relative_to(repo))
        try:
            if rel in before or p.stat().st_mtime < since - 1:
                continue
        except OSError:
            continue
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / f"{len(moved):03d}-{p.name}"
        shutil.move(str(p), target)
        moved.append((str(p.parent.parent.relative_to(repo)), target))
        try:
            p.parent.rmdir()  # bo'sh qolsa
        except OSError:
            pass
    return moved


# --- aniqlash ---

def _read_text(p: Path, limit=400_000) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def detect(repo: Path):
    pubspec = repo / "pubspec.yaml"
    if not (pubspec.is_file() and re.search(r"(?m)^\s*flutter\s*:", _read_text(pubspec))):
        return None
    res = {"kinds": {}, "notes": []}
    spec = _read_text(pubspec)
    kinds_found = {classify(p) for p in (repo / "test").rglob("*_test.dart")} if (repo / "test").is_dir() else set()
    for kid, sel in (("mob.unit", "unit"), ("mob.widget", "widget"), ("mob.golden", "golden")):
        if sel in kinds_found:
            res["kinds"][kid] = {"cmd": ["flutter", "test", "--machine"], "parser": "flutter", "rerun": True}
    res["kinds"]["mob.static"] = {"cmd": ["dart", "analyze", "--format=machine"], "parser": "dart-analyze"}
    if "bloc_test" in spec:
        res["notes"].append("bloc_test bor — bloc unit testlari")
    has_arb = (repo / "lib").is_dir() and any((repo / "lib").glob("**/*.arb"))
    if (repo / "l10n.yaml").is_file() or has_arb:
        res["kinds"]["mob.i18n"] = {"driver": "i18n"}
    if not kinds_found - {None}:
        res["notes"].append("test/ da test fayli topilmadi")
    return res


def check_i18n(ctx):
    """check plagini (plugins/flutter.toml): ARB kalitlari, placeholder'lar, kodda qattiq matn."""
    from . import i18n
    if ctx.repo_path is None or not ctx.repo_path.is_dir():
        return {"status": "error", "message": f"repo papkasi topilmadi: {ctx.repo_path}"}
    return i18n.run(ctx.repo_path, ctx.options)
