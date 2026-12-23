""".NET: `dotnet test --logger trx` → TRX (Visual Studio Test Results) fayllari → Case'lar."""
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from ..redact import redact
from ..results import MSG_LIMIT, Case

NS = "{http://microsoft.com/schemas/VisualStudio/TeamTest/2010}"
_OUTCOME = {"Passed": "passed", "PassedButRunAborted": "passed", "Failed": "failed", "NotExecuted": "skipped",
            "Inconclusive": "skipped", "NotRunnable": "skipped", "Pending": "skipped"}
_DUR = re.compile(r"^(\d+):(\d+):(\d+(?:\.\d+)?)$")


class TrxError(Exception):
    pass


def _seconds(v: str | None) -> float:
    m = _DUR.match(v or "")
    return round(int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)), 3) if m else 0.0


def parse_trx(path: Path, repo=None) -> list:
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError) as e:
        raise TrxError(f"{Path(path).name}: {e}") from None
    if root.tag != f"{NS}TestRun":
        raise TrxError(f"{Path(path).name}: TRX emas ({root.tag})")
    classes = {}
    for ut in root.iter(f"{NS}UnitTest"):
        tm = ut.find(f"{NS}TestMethod")
        if tm is not None:
            classes[ut.get("id")] = tm.get("className", "")
    cases = []
    for r in root.iter(f"{NS}UnitTestResult"):
        st = _OUTCOME.get(r.get("outcome", ""), "error")
        info = r.find(f"{NS}Output/{NS}ErrorInfo")
        msg = ""
        if info is not None and st != "passed":
            parts = [(info.findtext(f"{NS}Message") or "").strip(), (info.findtext(f"{NS}StackTrace") or "").strip()]
            msg = "\n".join(x for x in parts if x)
        if st == "error" and not msg:
            msg = f"natija: {r.get('outcome', '?')}"
        cases.append(Case(name=redact(r.get("testName", "?")), classname=classes.get(r.get("testId"), ""), status=st,
                          duration=_seconds(r.get("duration")), message=redact(msg)[:MSG_LIMIT]))
    return cases
