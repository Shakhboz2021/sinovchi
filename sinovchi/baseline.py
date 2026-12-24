"""Regressiya: joriy yugurishni bazaga (qadalgan baza yoki oldingi yugurish) solishtirish.

Faqat ikkala yugurishda ham bo'lgan (tur, repo) juftliklari solishtiriladi — `-k` bilan qisman yugurish
boshqa turlarni «o'chirilgan» deb ko'rsatmaydi. Statik topilmalarda qator raqami kalitga kirmaydi.
"""
import re

from . import paths, results, standards

BAD = ("failed", "error")
IDLE = ("skipped", "not_applicable")                     # test bor, lekin yurmadi
PARTIAL = "partial"                                      # yugurish papkasidagi belgi: `run --changed` testlarning bir qismini yuritgan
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


def choose(project: str, current: str, explicit: str | None = None, pairs: set | None = None):
    """(run_id | None, qadalganmi). `pairs` berilsa — turlari ko'proq mos kelgan eng yangi yugurish: orada faqat bitta tur
    yuritilgan bo'lsa ham to'liq tekshiruv oldingi to'liq tekshiruv bilan solishtiriladi."""
    if explicit:
        return explicit, False
    p = pinned(project)
    if p and p != current:
        return p, True
    base = paths.runs_dir(project)
    if not base.is_dir():
        return None, False
    prev = sorted(d.name for d in base.iterdir()
                  if d.is_dir() and d.name < current and (d / "results.json").is_file() and not (d / PARTIAL).exists())
    best, most = prev[-1] if prev else None, 0
    for rid in reversed(prev) if pairs else ():
        try:
            n = len(pairs & _pairs(results.read(base / rid / "results.json")))
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if n > most:
            best, most = rid, n
        if n == len(pairs):
            break
    return best, False


def _cases(data: dict) -> dict:
    """kalit → holatlar ro'yxati (bir faylda bir qoidadan bir nechta topilma bo'lishi mumkin)."""
    out = {}
    for s in data.get("suites", []):
        if s["kind"] == "regression":
            continue
        for c in s.get("cases", []):
            key = (s["kind"], s["repo"], c.get("classname", ""), _LINE.sub("", c["name"]))
            st = "dismissed" if c.get("dismissed") else "warning" if standards.is_warning(s["kind"], c) else c["status"]
            out.setdefault(key, []).append(st)
    return out


def _pairs(data: dict) -> set:
    return {(s["kind"], s["repo"]) for s in data.get("suites", []) if s["kind"] != "regression"}


def label(key: tuple) -> str:
    kind, repo, cls, name = key
    return f"{kind} · {repo} · " + (f"{cls} › {name}" if cls else name)


def compare(cur: dict, base: dict) -> dict:
    """Topilma («qoida @ joy») tuzatilsa ro'yxatdan yo'qoladi — tekshiruv bajarilgan bo'lsa bu «tuzaldi».
    Oddiy test esa yo'qolsa tuzalgan emas, o'chirilgan. «Xato emas» deb yopilgani ham tuzalgan emas.
    Oldin yurgan test endi o'tkazib yuborilsa — `stopped`: hech narsa isbotlanmadi, tuzalgan ham emas."""
    common = _pairs(cur) & _pairs(base)
    a = {k: v for k, v in _cases(base).items() if k[:2] in common}
    b = {k: v for k, v in _cases(cur).items() if k[:2] in common}
    ran = {(s["kind"], s["repo"]) for s in cur.get("suites", []) if s.get("status") not in ("error", "not_applicable")}
    new_fail, fixed, still, stopped = [], [], [], []
    for k in sorted(set(a) | set(b)):
        was, now = sum(v in BAD for v in a.get(k, [])), sum(v in BAD for v in b.get(k, []))
        if " @ " in k[3]:
            gone = was - now - b.get(k, []).count("dismissed") if k[:2] in ran else 0
            new_fail += [k] * max(0, now - was)
            fixed += [k] * max(0, gone)
            still += [k] * min(was, now)
        elif now:
            (still if was else new_fail).append(k)
        elif k in a and k in b and all(v in IDLE for v in b[k]) and not all(v in IDLE for v in a[k]):
            stopped.append(k)
        elif was and k in b:
            fixed.append(k)
    flaky = sorted(k for k, v in b.items() if "flaky" in v)
    tests_a, tests_b = ({k for k in x if " @ " not in k[3]} for x in (a, b))
    return {
        "new_failures": [label(k) for k in new_fail],
        "fixed": [label(k) for k in fixed],
        "still_failing": [label(k) for k in still],
        "flaky": [label(k) for k in flaky],
        "stopped": [label(k) for k in stopped],
        "new_tests": len(tests_b - tests_a),
        "removed_tests": len(tests_a - tests_b),
        "compared_suites": len(common),
    }


def regression(project: str, cur: dict, explicit: str | None = None) -> tuple:
    """(regression dict, Suite)."""
    rid, is_pinned = choose(project, cur["run_id"], explicit, _pairs(cur))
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
    if (paths.runs_dir(project) / cur["run_id"] / PARTIAL).exists():
        diff["removed_tests"] = 0                        # yurmagan test — yo'qolgan emas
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
                     f"flaky {len(diff['flaky'])}, yangi test {diff['new_tests']}, yo'qolgan {diff['removed_tests']}"
                     + (f", endi yurmagan {len(diff['stopped'])}" if diff["stopped"] else ""))
    return info, suite
