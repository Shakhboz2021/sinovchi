"""Swift Package Manager: `swift test --xunit-output` → JUnit XML (.build/ ichida; XCTest va swift-testing).
Stek tavsifi — plugins/swift.toml."""
import re
from pathlib import Path

from ..redact import redact
from ..results import MSG_LIMIT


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
