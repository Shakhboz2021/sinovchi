"""Standart formatlar: junit.xml (CI), findings.sarif (kod tahlili ko'rinishi, IDE), ctrf.json (umumiy test hisoboti)."""
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from . import standards

BAD_XML = re.compile("[^\t\n\r -퟿-�\U00010000-\U0010ffff]")
LOCATED = re.compile(r"^(?P<rule>.+?) @ (?P<path>.+?)(?::(?P<line>\d+))?(?::\d+)?$")
FINDING_KINDS = re.compile(r"\.(static|audit|secrets|formats|inventory|security|sast|deps|dast|smoke)$")


def _x(s) -> str:
    return BAD_XML.sub("?", str(s or ""))


def _own(data):
    return [s for s in data["suites"] if s["kind"] != "regression"]


def junit(data: dict, run_dir: Path):
    root = ET.Element("testsuites", name=_x(data["project"]), time=f"{data['duration']:.3f}")
    total = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    for s in _own(data):
        cases = s["cases"] or [{"name": s["kind"], "status": s["status"], "message": s.get("message", "")}]
        if s["cases"] and s["status"] == "error":        # suite xatosi (masalan repo'da iz) case'larda ko'rinmaydi
            cases = cases + [{"name": f"{s['kind']}: bajarish", "status": "error", "message": s.get("message", "")}]
        n = {"tests": len(cases), "failures": sum(c["status"] == "failed" for c in cases),
             "errors": sum(c["status"] == "error" for c in cases),
             "skipped": sum(c["status"] in ("skipped", "not_applicable") for c in cases)}
        el = ET.SubElement(root, "testsuite", name=_x(f"{s['kind']} ({s['repo']})"), time=f"{s['duration']:.3f}",
                           **{k: str(v) for k, v in n.items()})
        for k, v in n.items():
            total[k] += v
        for c in cases:
            tc = ET.SubElement(el, "testcase", name=_x(c["name"]), classname=_x(c.get("classname") or s["kind"]),
                               time=f"{c.get('duration', 0):.3f}")
            tag = {"failed": "failure", "error": "error", "skipped": "skipped", "not_applicable": "skipped"}.get(c["status"])
            if tag:
                msg = _x(c.get("message"))
                ET.SubElement(tc, tag, message=(msg.splitlines() or [""])[0][:300]).text = msg
    for k, v in total.items():
        root.set(k, str(v))
    ET.ElementTree(root).write(run_dir / "junit.xml", encoding="utf-8", xml_declaration=True)


def sarif(data: dict, run_dir: Path):
    rules, out = {}, []
    for s in _own(data):
        if not FINDING_KINDS.search(s["kind"]):
            continue
        for c in s["cases"]:
            if c["status"] not in ("failed", "skipped", "error"):
                continue
            m = LOCATED.match(c["name"])
            rid = s["kind"] + "/" + (m["rule"] if m else c.get("classname") or "topilma")
            rules.setdefault(rid, {"id": rid, "shortDescription": {"text": m["rule"] if m else c["name"]}})
            cwe = [x for x in c.get("refs") or [] if x.startswith("CWE-")]
            if c.get("refs") and "properties" not in rules[rid]:
                rules[rid]["properties"] = {"tags": ["security"] * bool(cwe) + [f"external/cwe/cwe-{int(x[4:]):03}" for x in cwe]
                                            + [x for x in c["refs"] if x not in cwe]}
                rules[rid]["helpUri"] = standards.url(c["refs"][0])
            r = {"ruleId": rid, "level": "warning" if c["status"] == "skipped" else "error",
                 "message": {"text": c.get("message") or c["name"]}}
            if m:
                loc = {"artifactLocation": {"uri": m["path"].replace("\\", "/").replace(" ", "%20")}}
                if m["line"] and int(m["line"]) > 0:
                    loc["region"] = {"startLine": int(m["line"])}
                r["locations"] = [{"physicalLocation": loc}]
            out.append(r)
    doc = {"$schema": "https://json.schemastore.org/sarif-2.1.0.json", "version": "2.1.0", "runs": [{
        "tool": {"driver": {"name": "sinovchi", "version": data["version"], "rules": list(rules.values())}}, "results": out}]}
    (run_dir / "findings.sarif").write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _ms(iso: str) -> int:
    try:
        return int(datetime.fromisoformat(iso).timestamp() * 1000)
    except ValueError:
        return 0


def ctrf(data: dict, run_dir: Path):
    st = {"passed": "passed", "flaky": "passed", "failed": "failed", "error": "failed", "skipped": "skipped"}
    tests = []
    for s in _own(data):
        for c in s["cases"]:
            t = {"name": c["name"], "status": st.get(c["status"], "other"), "duration": round(c.get("duration", 0) * 1000),
                 "suite": f"{s['kind']} ({s['repo']})"}
            if c["status"] == "flaky":
                t["flaky"] = True
            if c.get("message") and t["status"] == "failed":
                t["message"] = c["message"]
            tests.append(t)
    n = {k: sum(t["status"] == k for t in tests) for k in ("passed", "failed", "skipped", "pending", "other")}
    doc = {"results": {"tool": {"name": "sinovchi", "version": data["version"]},
                       "summary": {"tests": len(tests), **n, "start": _ms(data["started"]), "stop": _ms(data["finished"])},
                       "tests": tests}}
    (run_dir / "ctrf.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
