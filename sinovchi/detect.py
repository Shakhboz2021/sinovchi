"""Repo'dan aniqlash: qurilish vositasi, test turlari va ularning buyruqlari. Faqat o'qiydi."""
import re
from pathlib import Path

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


def detect(repo: Path) -> dict:
    """{'stack', 'notes': [...], 'kinds': {kind_id: {...}}} — konfiguratsiya taklifi."""
    repo = Path(repo).expanduser().resolve()
    res = {"path": str(repo), "stack": "other", "notes": [], "kinds": {}}
    if not repo.is_dir():
        res["notes"].append("papka topilmadi")
        return res

    gradle_files = _files(repo, {"build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"})
    pom_files = _files(repo, {"pom.xml"})
    pubspec = repo / "pubspec.yaml"
    pw = [p for p in repo.glob("playwright.config.*")]

    if gradle_files:
        res["stack"] = "gradle"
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
    elif pom_files:
        res["stack"] = "maven"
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
    elif pubspec.is_file() and re.search(r"(?m)^\s*flutter\s*:", _read(pubspec)):
        res["stack"] = "flutter"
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
    elif pw:
        res["stack"] = "web"
        res["kinds"]["web.e2e"] = {"cmd": ["npx", "playwright", "test", "--reporter=junit"],
                                   "reports": ["test-results/junit.xml"],
                                   "env": {"PLAYWRIGHT_JUNIT_OUTPUT_NAME": "test-results/junit.xml"},
                                   "enabled": False}
        res["notes"].append("Playwright bor — web E2E MVP'dan keyin; o'chirilgan holda qo'shildi")
    elif pyt.is_python(repo):
        res["stack"] = "python"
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
        res["notes"].append("Python: statik tahlil (ruff/mypy) hali qo'llanmaydi")
    else:
        res["notes"].append("tanish qurilish vositasi topilmadi")
    return res
