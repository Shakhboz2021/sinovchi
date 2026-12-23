"""JVM: Gradle va Maven loyihalarini aniqlash (testlar JUnit XML, statik tahlil — checkstyle/spotbugs/pmd)."""
import re
from pathlib import Path

_SKIP_DIRS = {".git", "build", "target", "node_modules", ".dart_tool", ".gradle", ".idea", "Pods"}
GRADLE_FILES = {"build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"}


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


def detect_gradle(repo: Path):
    if not any((repo / f).is_file() for f in GRADLE_FILES):   # ildizda bo'lmasa — ichki loyiha (projects())
        return None
    gradle_files = _files(repo, GRADLE_FILES)
    res = {"kinds": {}, "notes": []}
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


def detect_maven(repo: Path):
    if not (repo / "pom.xml").is_file():
        return None
    pom_files = _files(repo, {"pom.xml"})
    res = {"kinds": {}, "notes": []}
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
