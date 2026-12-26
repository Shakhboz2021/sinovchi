"""«Bu xato emas»: noto'g'ri topilmani sababi bilan yopish.

Belgilar loyiha konfiguratsiyasi yonida (`<nom>.dismissed.json`) — tekshirilayotgan repoga yozilmaydi. Faqat
«qoida @ joy» ko'rinishidagi topilmalar yopiladi, yiqilgan test yopilmaydi. Bitta belgi bitta topilmaga ketadi va xabari
aynan mos bo'lishi kerak: ortiqcha yoki o'zgargan topilma yana ko'rinadi. Qator raqami hisobga olinmaydi.
"""
import copy
import json
import os
import re
from datetime import datetime

from . import baseline, paths, results
from .redact import redact

BAD = ("failed", "error")
_LINE = re.compile(r":\d+$")
_NOTE = re.compile(r"(?:; )?xato emas deb yopilgan: \d+(?:, ochiq qolgan xato: \d+)?$")


def path(project: str):
    return paths.projects_dir() / f"{project.partition('@')[0]}.dismissed.json"      # commit run'lari (`nom@commit`) shu loyihaniki


def load(project: str) -> list:
    try:
        return json.loads(path(project).read_text(encoding="utf-8"))["items"]
    except FileNotFoundError:
        return []


def _write(f, text: str) -> None:
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, f)


def save(project: str, items: list) -> None:
    f = path(project)
    f.parent.mkdir(parents=True, exist_ok=True)
    _write(f, json.dumps({"schema": 1, "items": items}, ensure_ascii=False, indent=2) + "\n")


def is_finding(name: str) -> bool:
    return " @ " in name


def _key(kind: str, repo: str, c) -> tuple:
    return kind, repo, c.classname, _LINE.sub("", c.name), c.message


def _item_key(x: dict) -> tuple:
    return x["kind"], x["repo"], x["classname"], x["name"], x["message"]


def _short(name: str) -> str:
    """«qoida @ repo/yo'l» → «qoida @ yo'l»: bir nechta repo'li loyihaning bitta repo'si yurganda topilma nomida repo bo'lmaydi."""
    rule, _, where = name.partition(" @ ")
    return f"{rule} @ {where.partition('/')[2]}" if "/" in where else name


def apply(project: str, suites: list) -> int:
    """Belgilarni suite'larga qo'llaydi (avvalgilarini olib tashlab). → yopilgan topilmalar soni."""
    items, used, reopened = load(project), set(), []
    if "@" in project:                                   # commit run'i: belgi to'liq loyihada ham, bitta repo'da ham qo'yilgan bo'lishi mumkin
        items = items + [{**x, "name": _short(x["name"]), "at": _short(x["at"])} for x in items if _short(x["name"]) != x["name"]]
    for s in suites:
        s.message = _NOTE.sub("", s.message)
        before = any(c.status in BAD or c.was in BAD for c in s.cases)
        for c in s.cases:
            if c.was:
                c.status, c.was, c.dismissed = c.was, "", ""
        if before and s.status not in BAD:
            s.status = "failed"
        reopened.append(before)
    # avval aynan shu qatordagisi, keyin qatori siljigani
    for exact in (True, False):
        for s in suites:
            for c in s.cases:
                if not is_finding(c.name) or c.status not in (*BAD, "skipped"):
                    continue
                k = _key(s.kind, s.repo, c)
                i = next((i for i, x in enumerate(items) if i not in used and _item_key(x) == k and (not exact or x["at"] == c.name)), None)
                if i is not None:
                    used.add(i)
                    c.was, c.status, c.dismissed = c.status, "not_applicable", items[i]["reason"]
    for s, before in zip(suites, reopened):
        closed = sum(1 for c in s.cases if c.dismissed)
        if closed:
            s.message += ("; " if s.message else "") + f"xato emas deb yopilgan: {closed}, ochiq qolgan xato: {sum(c.status in BAD for c in s.cases)}"
        # «error» suite (buyruq yoki repo xatosi) belgilar bilan yopilmaydi
        if before and s.status == "failed" and not any(c.status in BAD for c in s.cases):
            s.status = "passed"
    return len(used)


def status(project: str, suite) -> str:
    """Belgilar qo'llangandagi holat — jurnal uchun, suite o'zgarmaydi."""
    s = copy.deepcopy(suite)
    apply(project, [s])
    return s.status


def _match(data: dict, name: str, kind: str | None, repo: str | None) -> list:
    return [(s, c) for s in data["suites"] for c in s["cases"]
            if c["name"] == name and kind in (None, s["kind"]) and repo in (None, s["repo"]) and s["kind"] != "regression"]


def add(project: str, data: dict, name: str, why: str, kind=None, repo=None) -> int:
    why = redact(" ".join(why.split()))[:300]
    if not why:
        raise ValueError("sababi kerak: --reason \"…\"")
    if not is_finding(name):
        raise ValueError("faqat «qoida @ joy» topilmasi yopiladi; yiqilgan testni «xato emas» deb bo'lmaydi")
    found = [(s, c) for s, c in _match(data, name, kind, repo) if c["status"] in (*BAD, "skipped")]
    if not found:
        raise ValueError(f"bu run'da ochiq topilma yo'q: {name}")
    items = load(project)
    items += [{"kind": s["kind"], "repo": s["repo"], "classname": c.get("classname", ""), "name": _LINE.sub("", name), "at": name,
               "message": c.get("message", ""), "reason": why, "when": datetime.now().astimezone().isoformat(timespec="seconds")} for s, c in found]
    save(project, items)
    return len(found)


def undo(project: str, data: dict, name: str, kind=None, repo=None) -> int:
    items, n = load(project), 0
    for s, c in _match(data, name, kind, repo):
        k = (s["kind"], s["repo"], c.get("classname", ""), _LINE.sub("", name), c.get("message", ""))
        same = [i for i, x in enumerate(items) if _item_key(x) == k]
        i = next((i for i in same if items[i]["at"] == name), same[0] if same else None)
        if c.get("dismissed") and i is not None:
            items.pop(i)
            n += 1
    if not n:
        raise ValueError(f"belgi topilmadi: {name}")
    save(project, items)
    return n


def reapply(project: str, run_dir) -> dict:
    """Bor run'ning natijasi va xulosasini belgilar bilan qayta hisoblaydi (testlar yurmaydi)."""
    run = results.from_dict(results.read(run_dir / "results.json"))
    reg = run.regression or {}
    run.suites = [s for s in run.suites if s.kind != "regression"]
    old = results.read(run_dir / "results.json")["suites"]
    apply(project, run.suites)
    if reg.get("baseline") and (paths.runs_dir(project) / reg["baseline"] / "results.json").is_file():
        run.regression, suite = baseline.regression(project, run.to_dict(), reg["baseline"])
        run.regression["pinned"] = reg.get("pinned", False)
        run.suites.append(suite)
    else:
        run.suites += [s for s in results.from_dict({"suites": old}).suites if s.kind == "regression"]
    tmp = run_dir / "results.json.tmp"
    data = results.write(run, tmp)
    os.replace(tmp, run_dir / "results.json")
    return data
