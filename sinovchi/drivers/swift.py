"""Swift Package Manager: `swift test --xunit-output` → JUnit XML (.build/ ichida; XCTest va swift-testing).
Stek tavsifi — plugins/swift.toml."""
import re
from pathlib import Path

from ..redact import redact
from ..results import MSG_LIMIT


TEST = {"cmd": ["swift", "test", "--parallel", "--xunit-output", ".build/sinovchi-xunit.xml"],
        "reports": [".build/sinovchi-xunit*.xml"], "parser": "swift"}
_PLATFORMS = re.compile(r"\bplatforms\s*:\s*\[(.*?)\]", re.S)
_COMMENT = re.compile(r"/\*.*?\*/|(?<!:)//[^\n]*", re.S)


def detect(repo: Path) -> dict:
    """Paket faqat iOS'ga mo'ljallangan bo'lsa (`platforms` da iOS bor, macOS yo'q) `swift test` uni Mac uchun yig'ib yiqiladi:
    Xcode sxemasi bilan simulyatorda yuritiladi. Manifest bajarilmaydi, matni o'qiladi."""
    from .xcode import SIMULATOR
    text = _COMMENT.sub("", (repo / "Package.swift").read_text(encoding="utf-8", errors="replace"))
    m = _PLATFORMS.search(text)
    name = re.search(r'\bPackage\s*\(\s*name\s*:\s*"([^"]+)"', text)
    if not (m and name and ".iOS(" in m[1] and ".macOS(" not in m[1]):
        return {"kinds": {"be.unit": dict(TEST)}}
    # bitta mahsulotli paketda sxema — paket nomi, ko'pida hammasini yig'adigan «Nom-Package»
    one = len(re.findall(r"\.(?:library|executable|plugin)\s*\(", text)) == 1 and ".map" not in text
    scheme = name[1] + ("" if one else "-Package")
    cmd = ["xcodebuild", "test", "-scheme", scheme, "-destination", f"id={SIMULATOR}", "-parallel-testing-enabled", "NO",
           *(["-onlyUsePackageVersionsFromResolvedFile"] if (repo / "Package.resolved").is_file() else []), "COMPILER_INDEX_STORE_ENABLE=NO"]
    return {"kinds": {"mob.unit": {"cmd": cmd, "parser": "xcodebuild", "timeout": 3600}},
            "notes": [f"Swift paketi faqat iOS uchun: sxema «{scheme}», simulyatorda yuradi"]}


def parse_xunit(path: Path, repo=None) -> list:
    from ..junit import parse_file
    return parse_file(path)


def rel_path(name: str, repo: Path) -> str:
    """Repo'ga nisbiy yo'l; macOS'dagi /var → /private/var kabi symlink'lar hisobga olinadi."""
    for a, b in ((Path(name), Path(repo)), (Path(name).resolve(), Path(repo).resolve())):
        try:
            return str(a.relative_to(b))
        except ValueError:
            continue
    return name


_XCT_ERR = re.compile(r"^(?P<file>[^\s:][^:]*):(?P<line>\d+): error: -\[(?P<cls>[\w.]+) (?P<name>\w+)\] : (?P<msg>.*)$")


def enrich(cases: list, log_text: str, repo: Path) -> None:
    """`--parallel` xunit'da xabar faqat «failure» — haqiqiy sababni XCTest log qatoridan qo'shadi."""
    found = {}
    for line in log_text.splitlines():
        m = _XCT_ERR.match(line.strip())
        if m:
            where = rel_path(m["file"], repo)
            found.setdefault((m["cls"], m["name"]), []).append(f"{where}:{m['line']}: {m['msg']}")
    for c in cases:
        extra = found.get((c.classname, c.name))
        if extra and c.status in ("failed", "error") and c.message.strip() in ("", "failure"):
            c.message = redact("\n".join(extra))[:MSG_LIMIT]
