"""JUnit XML o'quvchi: Surefire/Failsafe, Gradle, Schemathesis, Playwright va boshqa JUnit shakllari."""
import xml.etree.ElementTree as ET
from pathlib import Path

from .redact import redact
from .results import MSG_LIMIT, Case


class JUnitError(Exception):
    pass


def _f(v) -> float:
    try:
        return max(0.0, float(str(v).replace(",", "")))
    except (TypeError, ValueError):
        return 0.0


def _msg(el) -> str:
    text = (el.get("message") or "").strip()
    body = (el.text or "").strip()
    if body and body not in text:
        text = f"{text}\n{body}" if text else body
    return redact(text)[:MSG_LIMIT]


def parse_text(text: str) -> list:
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise JUnitError(f"XML xatosi: {e}") from None
    if root.tag not in ("testsuites", "testsuite"):
        raise JUnitError(f"JUnit emas: ildiz <{root.tag}>")
    cases = []
    for tc in root.iter("testcase"):
        name = tc.get("name") or "(nomsiz)"
        st, msg = "passed", ""
        failure = tc.find("failure")
        error = tc.find("error")
        skipped = tc.find("skipped")
        flaky = tc.find("flakyFailure") if tc.find("flakyFailure") is not None else tc.find("flakyError")
        if failure is not None:
            st, msg = "failed", _msg(failure)
        elif error is not None:
            st, msg = "error", _msg(error)
        elif skipped is not None:
            st, msg = "skipped", _msg(skipped)
        elif flaky is not None:
            st, msg = "flaky", _msg(flaky)
        cases.append(Case(name=redact(name), status=st, classname=redact(tc.get("classname") or ""),
                          duration=_f(tc.get("time")), message=msg))
    return cases


def parse_file(path: Path, repo=None) -> list:
    return parse_text(Path(path).read_text(encoding="utf-8", errors="replace"))
