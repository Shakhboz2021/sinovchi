"""Regressiya: joriy yugurishni bazaga (qadalgan baza yoki oldingi yugurish) solishtirish.

Faqat ikkala yugurishda ham bo'lgan (tur, repo) juftliklari solishtiriladi — `-k` bilan qisman yugurish
boshqa turlarni «o'chirilgan» deb ko'rsatmaydi. Statik topilmalarda qator raqami kalitga kirmaydi.
"""
import re

from . import paths, results

BAD = ("failed", "error")
_LINE = re.compile(r":\d+$")


def pinned(project: str) -> str | None:
    f = paths.runs_dir(project) / "baseline"
    try:
        rid = f.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return rid if (paths.runs_dir(project) / rid / "results.json").is_file() else None


def pin(project: str, run_id: str) -> None:
    if not (paths.runs_dir(project) / run_id / "results.json").is_file():
        raise FileNotFoundError(f"yugurish topilmadi: {run_id}")
    (paths.runs_dir(project) / "baseline").write_text(run_id + "\n", encoding="utf-8")


def unpin(project: str) -> None:
    try:
        (paths.runs_dir(project) / "baseline").unlink()
    except FileNotFoundError:
        pass


def choose(project: str, current: str, explicit: str | None = None):
    """(run_id | None, qadalganmi)."""
    if explicit:
        return explicit, False
    p = pinned(project)
    if p and p != current:
        return p, True
    base = paths.runs_dir(project)
    if not base.is_dir():
        return None, False
    prev = sorted(d.name for d in base.iterdir()
                  if d.is_dir() and d.name < current and (d / "results.json").is_file())
    return (prev[-1], False) if prev else (None, False)


def _cases(data: dict) -> dict:
    out = {}
    for s in data.get("suites", []):
        if s["kind"] == "regression":
            continue
        for c in s.get("cases", []):
            key = (s["kind"], s["repo"], c.get("classname", ""), _LINE.sub("", c["name"]))
            out[key] = c["status"]
    return out


def _pairs(data: dict) -> set:
    return {(s["kind"], s["repo"]) for s in data.get("suites", []) if s["kind"] != "regression"}


def label(key: tuple) -> str:
    kind, repo, cls, name = key
    return f"{kind} · {repo} · " + (f"{cls} › {name}" if cls else name)


def compare(cur: dict, base: dict) -> dict:
    common = _pairs(cur) & _pairs(base)
    a = {k: v for k, v in _cases(base).items() if k[:2] in common}
    b = {k: v for k, v in _cases(cur).items() if k[:2] in common}
    new_fail = sorted(k for k, v in b.items() if v in BAD and a.get(k) not in BAD)
    fixed = sorted(k for k, v in b.items() if v not in BAD and a.get(k) in BAD)
    still = sorted(k for k, v in b.items() if v in BAD and a.get(k) in BAD)
    flaky = sorted(k for k, v in b.items() if v == "flaky")
    return {
        "new_failures": [label(k) for k in new_fail],
        "fixed": [label(k) for k in fixed],
        "still_failing": [label(k) for k in still],
        "flaky": [label(k) for k in flaky],
        "new_tests": len(set(b) - set(a)),
        "removed_tests": len(set(a) - set(b)),
        "compared_suites": len(common),
    }


def regression(project: str, cur: dict, explicit: str | None = None) -> tuple:
    """(regression dict, Suite)."""
    rid, is_pinned = choose(project, cur["run_id"], explicit)
    suite = results.Suite(kind="regression", repo="_all", cmd="(ichki: regression)")
    info = {"baseline": rid, "pinned": is_pinned}
    if rid is None:
        suite.status = "not_applicable"
        suite.message = "baza yo'q — birinchi yugurish"
        return info, suite
    try:
        base = results.read(paths.runs_dir(project) / rid / "results.json")
    except (OSError, ValueError) as e:
        suite.status, suite.message = "error", f"baza o'qilmadi ({rid}): {e}"
        return info, suite
    diff = compare(cur, base)
    info.update(diff)
    if not diff["compared_suites"]:
        suite.status = "not_applicable"
        suite.message = f"baza {rid} bilan umumiy tur yo'q"
        return info, suite
    suite.cases = [results.Case(name=f"yangi yiqilish · {n}", status="failed") for n in diff["new_failures"]]
    if not suite.cases:
        suite.cases = [results.Case(name="yangi yiqilish yo'q", status="passed")]
    suite.status = results.suite_status(suite.cases)
    suite.message = (f"baza {rid}{' (qadalgan)' if is_pinned else ''}: yangi yiqilgan {len(diff['new_failures'])}, "
                     f"tuzalgan {len(diff['fixed'])}, hali yiqilgan {len(diff['still_failing'])}, "
                     f"flaky {len(diff['flaky'])}, yangi test {diff['new_tests']}, yo'qolgan {diff['removed_tests']}")
    return info, suite
