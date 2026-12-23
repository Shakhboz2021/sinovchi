"""Repo'dan aniqlash: qurilish vositasi, test turlari va ularning buyruqlari. Faqat o'qiydi."""
import re
from pathlib import Path

from .drivers import dotnet, golang, node, rust, swift
from .drivers import python as pyt

_SKIP_DIRS = {".git", "build", "target", "node_modules", ".dart_tool", ".gradle", ".idea", "Pods"}


def _read(p: Path, limit=400_000) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def _files(root: Path, names, depth=3):
    """root ostida (depth chuqurlikkacha) nomi mos fayllar."""
    out = []

    def walk(d: Path, lvl):
        try:
            entries = list(d.iterdir())
        except OSError:
            return
        for e in entries:
            if e.is_dir():
                if lvl < depth and e.name not in _SKIP_DIRS and not e.name.startswith("."):
                    walk(e, lvl + 1)
            elif e.name in names:
                out.append(e)

    walk(root, 0)
    return out


GRADLE_FILES = {"build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"}
MARKERS = GRADLE_FILES | {"pom.xml", "pubspec.yaml", "package.json", "go.mod", "Cargo.toml", "Package.swift"} \
    | set(pyt.PY_MARKERS)


def _new(stack: str) -> dict:
    return {"stack": stack, "notes": [], "kinds": {}}


def _gradle(repo: Path):
    if not any((repo / f).is_file() for f in GRADLE_FILES):   # ildizda bo'lmasa — ichki loyiha (projects())
        return None
    gradle_files = _files(repo, GRADLE_FILES)
    res = _new("gradle")
    text = "\n".join(_read(p) for p in gradle_files)
    gw = ["./gradlew"] if (repo / "gradlew").is_file() else ["gradle"]
    res["kinds"]["be.unit"] = {"cmd": gw + ["test"], "reports": ["**/build/test-results/test/*.xml"]}
    if re.search(r"\bintegrationTest\b", text):
        res["kinds"]["be.integration"] = {"cmd": gw + ["integrationTest"],
                                          "reports": ["**/build/test-results/integrationTest/*.xml"]}
        if "testcontainers" in text.lower():
            res["kinds"]["be.integration"]["requires"] = ["docker"]
    static = [(t, parser, rep) for t, rx, parser, rep in (
        ("checkstyleMain", r"\bcheckstyle\b", "checkstyle", "**/build/reports/checkstyle/*.xml"),
        ("spotbugsMain", r"spotbugs", "spotbugs", "**/build/reports/spotbugs/*.xml"),
        ("pmdMain", r"\bpmd\b", "pmd", "**/build/reports/pmd/*.xml")) if re.search(rx, text)]
    if static:
        # bitta tur — bitta parser: birinchi topilgan vosita hisoboti o'qiladi, qolganlari chiqish kodi bilan
        t0, parser, rep = static[0]
        res["kinds"]["be.static"] = {"cmd": gw + [t for t, _, _ in static], "reports": [rep], "parser": parser}
    if "testcontainers" in text.lower():
        res["notes"].append("Testcontainers bor — integratsion testlar uchun Docker kerak")
    if "springdoc" in text.lower():
        res["notes"].append("springdoc bor — OpenAPI /v3/api-docs dan olinadi (API va xavfsizlik — B bosqichi)")
    return res


def _maven(repo: Path):
    if not (repo / "pom.xml").is_file():
        return None
    pom_files = _files(repo, {"pom.xml"})
    res = _new("maven")
    text = "\n".join(_read(p) for p in pom_files)
    mw = ["./mvnw"] if (repo / "mvnw").is_file() else ["mvn"]
    res["kinds"]["be.unit"] = {"cmd": mw + ["-B", "test"], "reports": ["**/target/surefire-reports/TEST-*.xml"]}
    if "maven-failsafe-plugin" in text:
        res["kinds"]["be.integration"] = {"cmd": mw + ["-B", "verify", "-Dsurefire.skip=true"],
                                          "reports": ["**/target/failsafe-reports/TEST-*.xml"]}
        if "testcontainers" in text.lower():
            res["kinds"]["be.integration"]["requires"] = ["docker"]
    static = [(g, parser, rep) for g, rx, parser, rep in (
        ("checkstyle:check", r"maven-checkstyle-plugin", "checkstyle", "**/target/checkstyle-result.xml"),
        ("spotbugs:check", r"spotbugs-maven-plugin", "spotbugs", "**/target/spotbugsXml.xml"),
        ("pmd:check", r"maven-pmd-plugin", "pmd", "**/target/pmd.xml")) if re.search(rx, text)]
    if static:
        g0, parser, rep = static[0]
        res["kinds"]["be.static"] = {"cmd": mw + ["-B"] + [g for g, _, _ in static], "reports": [rep],
                                     "parser": parser}
    if "testcontainers" in text.lower():
        res["notes"].append("Testcontainers bor — integratsion testlar uchun Docker kerak")
    if "springdoc" in text.lower():
        res["notes"].append("springdoc bor — OpenAPI /v3/api-docs dan olinadi (API va xavfsizlik — B bosqichi)")
    return res


def _flutter(repo: Path):
    pubspec = repo / "pubspec.yaml"
    if not (pubspec.is_file() and re.search(r"(?m)^\s*flutter\s*:", _read(pubspec))):
        return None
    res = _new("flutter")
    spec = _read(pubspec)
    from .drivers.flutter import classify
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


def _playwright(repo: Path):
    if not any(repo.glob("playwright.config.*")):
        return None
    res = _new("web")
    res["kinds"]["web.e2e"] = {"cmd": ["npx", "playwright", "test", "--reporter=junit"],
                               "reports": ["test-results/junit.xml"],
                               "env": {"PLAYWRIGHT_JUNIT_OUTPUT_NAME": "test-results/junit.xml"},
                               "enabled": False}
    res["notes"].append("Playwright bor — web E2E MVP'dan keyin; o'chirilgan holda qo'shildi")
    return res


def _python(repo: Path):
    if not pyt.is_python(repo):
        return None
    res = _new("python")
    tdir = pyt.test_dir(repo)
    py = pyt.interpreter(repo)
    env = {"PYTHONDONTWRITEBYTECODE": "1"}  # __pycache__ qoldirmaslik
    if pyt.uses_pytest(repo):
        res["kinds"]["be.unit"] = {"cmd": [py, "-m", "pytest", "-v", "-rfE", "-p", "no:cacheprovider"],
                                   "parser": "pytest", "env": env}
    elif tdir:
        res["kinds"]["be.unit"] = {"cmd": [py, "-m", "unittest", "discover", "-s", tdir, "-v"],
                                   "parser": "unittest", "env": env}
    else:
        res["notes"].append("Python: test papkasi (tests/, test/) topilmadi")
    if py != "python3":
        res["notes"].append(f"Python: virtual muhit ishlatiladi — {py}")
    if pyt.uses_ruff(repo):
        res["kinds"]["be.static"] = {"cmd": [pyt.ruff_bin(repo), "check", "--output-format=json", "--no-cache", "."],
                                     "parser": "ruff"}
    else:
        res["notes"].append("Python: ruff sozlanmagan — statik tahlil qo'shilmadi (mypy hali qo'llanmaydi)")
    return res


def _node(repo: Path):
    d = node.detect(repo)
    return d and {"stack": "node", **d}


def _go(repo: Path):
    d = golang.detect(repo)
    return d and {"stack": "go", **d}


def _rust(repo: Path):
    d = rust.detect(repo)
    return d and {"stack": "rust", **d}


def _dotnet(repo: Path):
    d = dotnet.detect(repo)
    return d and {"stack": "dotnet", **d}


def _swift(repo: Path):
    d = swift.detect(repo)
    return d and {"stack": "swift", **d}


# Tartib muhim: birinchi topilgan — repo'ning asosiy steki; bir xil tur ikkinchi marta chiqsa «tur:stek» bo'ladi.
DETECTORS = (_gradle, _maven, _flutter, _playwright, _node, _go, _rust, _dotnet, _swift, _python)


def detect(repo: Path, skip=()) -> dict:
    """{'stack', 'stacks', 'notes': [...], 'kinds': {kind_id: {...}}} — konfiguratsiya taklifi.

    Repo'dagi barcha steklar topiladi; `skip` — tekshirilmaydigan steklar (monorepo'da ildiz allaqachon qamraganlar).
    """
    repo = Path(repo).expanduser().resolve()
    res = {"path": str(repo), "stack": "other", "stacks": [], "notes": [], "kinds": {}}
    if not repo.is_dir():
        res["notes"].append("papka topilmadi")
        return res
    for fn in DETECTORS:
        d = fn(repo)
        if not d or d["stack"] in skip:
            continue
        res["stacks"].append(d["stack"])
        res["notes"] += d["notes"]
        for kid, k in d["kinds"].items():
            res["kinds"][kid if kid not in res["kinds"] else f"{kid}:{d['stack']}"] = k
    if res["stacks"]:
        res["stack"] = res["stacks"][0]
    else:
        res["notes"].append("tanish qurilish vositasi topilmadi")
    return res


def projects(root: Path, depth: int = 2) -> list:
    """Monorepo: [(nisbiy yo'l, detect natijasi)]. Ildiz qamragan stek ichki papkalarda qayta olinmaydi
    (Gradle/Maven modullari, npm workspace'lari); topilgan loyiha ichiga kirilmaydi."""
    root = Path(root).expanduser().resolve()
    top = detect(root)
    out = [("", top)] if top["stacks"] else []
    covered = tuple(top["stacks"])

    def walk(d: Path, lvl: int):
        try:
            entries = sorted(e for e in d.iterdir() if e.is_dir())
        except OSError:
            return
        for e in entries:
            if e.name in _SKIP_DIRS or e.name.startswith(".") or e.is_symlink():
                continue
            if any((e / m).is_file() for m in MARKERS) or any(e.glob("playwright.config.*")) \
                    or any(any(e.glob(g)) for g in dotnet.PROJECT_GLOBS):
                sub = detect(e, skip=covered)
                if sub["stacks"]:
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
        for opt in ("rerun", "requires", "env"):
            if k.get(opt):
                entry[opt] = k[opt]
        if k.get("enabled") is False:
            entry["enabled"] = False
        kinds[kid] = entry
