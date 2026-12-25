"""Ruby: RSpec (o'z JSON hisoboti), Minitest va `rails test` (`-v` matni), RuboCop yoki Standard (JSON)."""
import json
import re
from pathlib import Path

from ..redact import redact
from ..results import MSG_LIMIT, Case

_MT_LINE = re.compile(r"^(\S+?)#(.+) = (\d+\.\d+) s = ([.FES])$")
_MT_HEAD = re.compile(r"^(?:\s*\d+\) )?(Failure|Error|Skipped):$")
_MT_ID = re.compile(r"^(\S+?)#(.+?)(?: \[(.*)\])?:$")
_MT_END = re.compile(r"^(?:\d+ runs, |rails test |bin/rails test )")
_MT = {".": "passed", "F": "failed", "E": "error", "S": "skipped"}
_RSPEC = {"passed": "passed", "failed": "failed", "pending": "skipped"}


def _text(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")[:200_000]
    except OSError:
        return ""


def _has(text: str, *gems) -> bool:
    return any(re.search(rf"""^\s*(?:gem|\w+\.add_(?:development_)?dependency)[ (]+["']{re.escape(g)}["']""", text, re.M) for g in gems)


def detect(repo: Path) -> dict | None:
    deps = "\n".join(_text(p) for p in [repo / "Gemfile", *repo.glob("*.gemspec")])
    if not deps.strip():
        return None
    kinds, notes = {}, ["Ruby: paketlar bo'lmasa tur «error» (Sinovçi o'rnatmaydi: bundle install)"]
    if _has(deps, "rspec", "rspec-rails", "rspec-core") and any((repo / "spec").rglob("*_spec.rb")):
        kinds["be.unit"] = {"cmd": ["bundle", "exec", "rspec", "--no-color", "--format", "json", "--out", "{out}/rspec.json"],
                            "reports": ["{out}/rspec.json"], "parser": "rspec"}
    elif (repo / "test").is_dir() and any((repo / "test").rglob("*_test.rb")) and (repo / "bin/rails").is_file():
        kinds["be.unit"] = {"cmd": ["bin/rails", "test", "-v"], "parser": "minitest"}
    elif (repo / "Rakefile").is_file() and any(f for pat in ("*_test.rb", "test_*.rb") for f in (repo / "test").rglob(pat)):
        kinds["be.unit"] = {"cmd": ["bundle", "exec", "rake", "test"], "parser": "minitest", "env": {"TESTOPTS": "-v"}}
    else:
        notes.append("Ruby: RSpec yoki Minitest testlari topilmadi")
    if _has(deps, "standard"):
        kinds["be.static"] = {"cmd": ["bundle", "exec", "standardrb", "--format", "json"], "parser": "rubocop"}
    elif _has(deps, "rubocop", "rubocop-rails", "rubocop-rails-omakase") or (repo / ".rubocop.yml").is_file():
        kinds["be.static"] = {"cmd": ["bundle", "exec", "rubocop", "--format", "json", "--cache", "false"], "parser": "rubocop"}
    return {"kinds": kinds, "notes": notes}


def parse_rspec(report: Path, repo: Path) -> list:
    d = json.loads(report.read_text(encoding="utf-8"))
    cases = []
    for x in d["examples"]:
        e = x.get("exception") or {}
        kind = "" if "ExpectationNotMet" in str(e.get("class")) else e.get("class")      # oddiy yiqilish: kutilgani va chiqqani yetarli
        msg = x.get("pending_message") or "\n".join(filter(None, [kind, str(e.get("message", "")).strip()]))
        cases.append(Case(name=str(x.get("full_description") or x.get("description")), classname=str(x.get("file_path", "")).removeprefix("./"),
                          status=_RSPEC.get(x.get("status"), "error"), duration=round(float(x.get("run_time") or 0), 3), message=redact(msg)[:MSG_LIMIT]))
    if (d.get("summary") or {}).get("errors_outside_of_examples_count"):      # spec fayli yuklanmadi: testlar yo'qoldi
        cases.append(Case(name="yuklanish", classname="rspec", status="error", message=redact("\n".join(d.get("messages") or []))[:MSG_LIMIT]))
    return cases


def parse_minitest(text: str, repo=None) -> list:
    cases, lines = {}, text.splitlines()
    for line in lines:
        m = _MT_LINE.match(line)
        if m:
            cases[m[1], m[2]] = Case(name=m[2], classname=m[1], status=_MT[m[4]], duration=float(m[3]))
    i = 0
    while i < len(lines) - 1:
        if not _MT_HEAD.match(lines[i]) or not (m := _MT_ID.match(lines[i + 1].strip())):
            i += 1
            continue
        body, i = [m[3]] if m[3] else [], i + 2
        while i < len(lines) and not (_MT_HEAD.match(lines[i]) or _MT_LINE.match(lines[i]) or _MT_END.match(lines[i])):
            body.append(lines[i])
            i += 1
        c = cases.get((m[1], m[2]))
        if c is not None and not c.message:
            c.message = redact("\n".join(body).strip())[:MSG_LIMIT]
    return list(cases.values())


def parse_rubocop(text: str, repo=None) -> list | None:
    """→ [(daraja, qoida, joy, xabar)]; JSON bo'lmasa None (RuboCop ishlamadi)."""
    at = text.find('{"metadata"')
    if at < 0:
        return None
    try:
        d, _ = json.JSONDecoder().raw_decode(text, at)
    except ValueError:
        return None
    level = {"error": "error", "fatal": "error", "warning": "warning"}
    return [(level.get(o.get("severity"), "info"), str(o.get("cop_name")), f"{f.get('path')}:{(o.get('location') or {}).get('line', 0)}",
             redact(str(o.get("message", "")))) for f in d.get("files") or [] for o in f.get("offenses") or []]
