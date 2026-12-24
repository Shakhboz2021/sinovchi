"""Raqamlar nimani bildiradi: testlar darajasi bo'yicha, qoida tekshiruvlari — topilma va standart bo'yicha. Bir songa qo'shilmaydi."""
import re

from . import report, standards
from .kinds import base
from .lang import topic

TESTS = (("unit", ("be.unit", "mob.unit", "web.unit")), ("joint", ("be.integration", "be.api", "mob.contract")),
         ("ui", ("mob.widget", "mob.golden")), ("e2e", ("mob.e2e", "web.e2e", "acceptance")))
SKIP = ("regression", "manual")
FAMILY = ((r"CWE-", "CWE"), (r"A\d\d:", "OWASP Top 10"), (r"API\d+:", "OWASP API"), (r"MASVS", "OWASP MASVS"), (r"CIS ", "CIS Docker"),
          (r"WCAG ", "WCAG"), (r"RFC ", "RFC"))


def family(refs) -> list:
    return [name for rx, name in FAMILY if any(re.match(rx, r) for r in refs)]


def tests(data: dict) -> list:
    """[{id, ran, all, passed, failed, skipped, broken}] — to'rtala daraja; broken — build bo'lmagan yoki boshlanmagan modullar nomi."""
    out = []
    for key, kinds in TESTS:
        r = {"id": key, "ran": False, "all": 0, "passed": 0, "failed": 0, "skipped": 0, "broken": []}
        for s in data["suites"]:
            if base(s["kind"]) not in kinds or s["status"] == "not_applicable":
                continue
            r["ran"] = True
            built = [c for c in s["cases"] if topic(s["kind"], c["name"]) != "build"]
            if len(built) < len(s["cases"]) or (not s["cases"] and s["status"] == "error"):
                r["broken"].append(s["repo"])
            for c in built:
                k = "passed" if c["status"] in ("passed", "flaky") else "failed" if c["status"] in report.BAD else "skipped"
                r[k] += 1
                r["all"] += 1
        out.append(r)
    return out


def checks(data: dict) -> list:
    """Qoida tekshiruvlari: [{kind, bad, warn, broken, by}] — topilma bori oldinda."""
    own, out = {k for _, v in TESTS for k in v}, {}
    for s in data["suites"]:
        kb = base(s["kind"])
        if kb in own or kb in SKIP or s["status"] == "not_applicable":
            continue
        r = out.setdefault(kb, {"kind": kb, "bad": 0, "warn": 0, "broken": False, "refs": []})
        bad = sum(c["status"] in report.BAD for c in s["cases"])
        r["bad"] += bad
        r["warn"] += sum(standards.is_warning(s["kind"], c) for c in s["cases"])
        r["broken"] |= s["status"] == "error" and not bad
        r["refs"] += s.get("covers") or []
    for r in out.values():
        r["by"] = family(r.pop("refs"))
    return sorted(out.values(), key=lambda r: (not r["broken"], -r["bad"], -r["warn"]))


def used(data: dict) -> list:
    """Shu run'da bandi ko'rilgan standartlar: [{name, version, all, seen, found}]."""
    out = []
    for s in standards.coverage(data):
        n = s["counts"]
        if s["key"] != "iso" and s["relevant"] and n["found"] + n["clean"]:
            out.append({"name": s["name"], "version": s["version"], "all": len(s["rows"]), "seen": n["found"] + n["clean"], "found": n["found"]})
    return sorted(out, key=lambda x: -x["found"])


def of(kinds) -> str:
    """Yiqilgan testlar darajasi; aralash bo'lsa — foydalanuvchiga eng yaqini."""
    return next((key for key, own in reversed(TESTS) if any(base(k) in own for k in kinds)), "")
