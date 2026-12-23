"""Statik tahlil hisobotlari: Checkstyle XML, SpotBugs XML, PMD XML, SARIF → topilmalar.

Har topilma — bitta Case. `fail_on = "error"` (sukut): faqat xato darajasidagilar «failed», qolganlari xabarda soni bilan.
`fail_on = "warning"`: ogohlantirishlar ham «failed».
"""
import json
import xml.etree.ElementTree as ET
from pathlib import Path

from ..redact import redact
from ..results import MSG_LIMIT, Case
from ..standards import CWE


class StaticError(Exception):
    pass


def _xml(path: Path):
    try:
        return ET.parse(path).getroot()
    except (ET.ParseError, OSError) as e:
        raise StaticError(f"{path.name}: {e}") from None


def _rel(name: str, repo: Path) -> str:
    try:
        return str(Path(name).resolve().relative_to(repo.resolve()))
    except (ValueError, OSError):
        return name


def checkstyle(path: Path, repo: Path) -> list:
    """[(daraja: error|warning|info, qoida, joy, xabar)]"""
    out = []
    for f in _xml(path).iter("file"):
        fname = _rel(f.get("name", ""), repo)
        for e in f.iter("error"):
            sev = (e.get("severity") or "error").lower()
            rule = (e.get("source") or "").rsplit(".", 1)[-1]
            out.append((sev if sev in ("error", "warning") else "info", rule, f"{fname}:{e.get('line', '?')}",
                        e.get("message", "")))
    return out


def spotbugs(path: Path, repo: Path) -> list:
    out = []
    for b in _xml(path).iter("BugInstance"):
        pr = int(b.get("priority", b.get("rank", "3")) or 3)
        sev = "error" if pr == 1 else "warning" if pr == 2 else "info"
        sl = b.find("SourceLine")
        where = f"{sl.get('sourcepath', '?')}:{sl.get('start', '?')}" if sl is not None else b.get("type", "")
        msg = b.findtext("LongMessage") or b.findtext("ShortMessage") or b.get("type", "")
        out.append((sev, b.get("type", ""), where, msg))
    return out


def pmd(path: Path, repo: Path) -> list:
    out = []
    root = _xml(path)
    ns = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""
    for f in root.iter(f"{ns}file"):
        fname = _rel(f.get("name", ""), repo)
        for v in f.iter(f"{ns}violation"):
            pr = int(v.get("priority", "3") or 3)
            sev = "error" if pr <= 2 else "warning" if pr == 3 else "info"
            out.append((sev, v.get("rule", ""), f"{fname}:{v.get('beginline', '?')}", (v.text or "").strip()))
    return out


def sarif(path: Path, repo: Path) -> list:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise StaticError(f"{path.name}: {e}") from None
    out = []
    for run in data.get("runs", []) or []:
        tags = {r.get("id"): json.dumps(r.get("properties") or {}) for r in (run.get("tool", {}).get("driver", {}).get("rules") or [])}
        for res in run.get("results", []) or []:
            lvl = res.get("level", "warning")
            sev = "error" if lvl == "error" else "warning" if lvl == "warning" else "info"
            loc = ""
            locs = res.get("locations") or []
            if locs:
                pl = locs[0].get("physicalLocation", {})
                loc = f"{pl.get('artifactLocation', {}).get('uri', '?')}:{pl.get('region', {}).get('startLine', '?')}"
            text = (res.get("message") or {}).get("text", "")
            cwe = [f"CWE-{int(n)}" for n in dict.fromkeys(CWE.findall(tags.get(res.get("ruleId"), "")))][:3]
            text += "".join(f" [{c}]" for c in cwe if c not in text)
            out.append((sev, res.get("ruleId", ""), loc, text))
    return out


PARSERS = {"checkstyle": checkstyle, "spotbugs": spotbugs, "pmd": pmd, "sarif": sarif}


def to_cases(findings: list, fail_on: str) -> tuple:
    """(cases, xabar)."""
    failing = {"error"} if fail_on == "error" else {"error", "warning"}
    cases, counts = [], {"error": 0, "warning": 0, "info": 0}
    for sev, rule, where, msg in findings:
        counts[sev] = counts.get(sev, 0) + 1
        if sev in failing:
            cases.append(Case(name=redact(f"{rule} @ {where}"), status="failed", classname=sev,
                              message=redact(msg)[:MSG_LIMIT]))
    if not cases:
        cases.append(Case(name="statik tahlil", status="passed",
                          message="" if not findings else f"{fail_on} darajasidagi topilma yo'q"))
    msg = f"topilmalar: xato {counts['error']}, ogohlantirish {counts['warning']}, ma'lumot {counts['info']}"
    return cases, msg


def parse_junit(path: Path, repo: Path | None = None) -> list:
    """JUnit XML → Case'lar (yadro `junit` parser'i plagin reyestri orqali shu yerdan chaqiriladi)."""
    from ..junit import parse_file
    return parse_file(path)
