"""Loyihaçi adapteri — yupqa qatlam: o'zi test bajarmaydi, Sinovçi yadrosini chaqiradi va natijani platformaga beradi.

Platformaga qaytish faqat `loyihachi` CLI orqali (state.db va panel API'siga murojaat yo'q):
- `loyihachi spec results set` — spec'dagi «## Test natijalari» jadvali;
- `loyihachi backlog add` — xavfsizlik topilmalari, yangi regressiyalar, bajarilmagan turlar;
- `<loyiha>/.workspace/plugins/qa/status.json` va hisobot nusxasi — panel bo'limi.

Muhit (platforma beradi): LOYIHACHI_PROJECT, LOYIHACHI_WORKSPACE, LOYIHACHI_SPEC, LOYIHACHI_REPOS, LOYIHACHI_LANG.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from datetime import datetime
from pathlib import Path

from sinovchi import config, detect, paths, report, results
from sinovchi import run as runner
from sinovchi import scenario as scen
from sinovchi import verify as verify_mod
from sinovchi.kinds import title
from sinovchi.redact import redact

PLUGIN = "qa"

# Sinovçi turi → Loyihaçi jadvalidagi «Tur» matni (platforma matn bo'yicha, katta-kichik harfsiz solishtiradi).
TUR = {
    "be.unit": "Unit", "be.integration": "Integratsion", "be.api": "API / contract", "be.security": "Xavfsizlik",
    "be.load": "Yuklama", "be.static": "Statik tahlil",
    "mob.unit": "Unit", "mob.widget": "Widget / UI", "mob.contract": "Contract (API)", "mob.golden": "Golden / snapshot",
    "mob.e2e": "Integratsion (E2E)", "mob.i18n": "Ko'p tillilik", "mob.static": "Statik tahlil",
    "web.unit": "Unit", "web.static": "Statik tahlil", "web.e2e": "Integratsion (E2E)", "regression": "Regressiya", "acceptance": "Qabul ssenariylari (QA)", "manual": "Qo'lda QA (dev stend)",
    "app.audit": "Ilova auditi",
}
NOTE_LIMIT = 150
BACKLOG_LIMIT = 20
T = {  # panel yorliqlari (uch tilda)
    "title": {"uz-Latn": "Sinovçi — QA", "ru": "Sinovçi — QA", "en": "Sinovçi — QA"},
    "verdict": {"uz-Latn": "Chiqarish mumkinmi", "ru": "Можно выпускать", "en": "Ready to release"},
    "tests": {"uz-Latn": "Testlar o'tdi", "ru": "Тесты пройдены", "en": "Tests passed"},
    "security": {"uz-Latn": "Xavfsizlik topilmalari", "ru": "Находки безопасности", "en": "Security findings"},
    "regress": {"uz-Latn": "Yangi yiqilganlar", "ru": "Новые падения", "en": "New failures"},
    "accept": {"uz-Latn": "Qabul mezonlari (AC)", "ru": "Критерии приёмки (AC)", "en": "Acceptance criteria (AC)"},
    "kind": {"uz-Latn": "Tur", "ru": "Тип", "en": "Kind"},
    "repo": {"uz-Latn": "Repo", "ru": "Репо", "en": "Repo"},
    "result": {"uz-Latn": "Natija", "ru": "Результат", "en": "Result"},
    "passed": {"uz-Latn": "O'tdi", "ru": "Прошло", "en": "Passed"},
    "note": {"uz-Latn": "Izoh", "ru": "Примечание", "en": "Note"},
    "report": {"uz-Latn": "QA hisoboti", "ru": "Отчёт QA", "en": "QA report"},
    "json": {"uz-Latn": "results.json", "ru": "results.json", "en": "results.json"},
}
TONE = {"passed": "ok", "flaky": "warn", "failed": "bad", "error": "bad", "skipped": "neutral", "not_applicable": "neutral"}


class AdapterError(Exception):
    pass


# --- muhit ---

def env_ctx() -> dict:
    ws = os.environ.get("LOYIHACHI_WORKSPACE")
    proj = os.environ.get("LOYIHACHI_PROJECT")
    if not ws or not proj:
        raise AdapterError("bu buyruq `loyihachi qa …` orqali ishga tushiriladi (LOYIHACHI_WORKSPACE / LOYIHACHI_PROJECT yo'q)")
    try:
        repos = json.loads(os.environ.get("LOYIHACHI_REPOS") or "{}")
    except ValueError:
        raise AdapterError("LOYIHACHI_REPOS JSON emas") from None
    if not isinstance(repos, dict):
        raise AdapterError("LOYIHACHI_REPOS obyekt emas")
    return {"workspace": Path(ws), "project": proj, "repos": repos, "spec": os.environ.get("LOYIHACHI_SPEC") or None,
            "slug": re.sub(r"[^a-z0-9-]+", "-", proj.lower()).strip("-")[:40] or "loyiha"}


def plugin_dir(ctx) -> Path:
    return ctx["workspace"] / ".workspace" / "plugins" / PLUGIN


# --- konfiguratsiya ---

def build_config(ctx) -> dict:
    """LOYIHACHI_REPOS + detect → sinovchi konfiguratsiyasi (repo kalitlari Loyihaçi'nikidek)."""
    data = {"project": {"name": ctx["slug"]}, "repos": {}, "kinds": {}}
    used = set()
    for key, info in ctx["repos"].items():
        path = Path(info.get("path", "")) if isinstance(info, dict) else Path(str(info))
        if not path.is_absolute():
            path = ctx["workspace"] / path
        safe = re.sub(r"[^A-Za-z0-9_-]+", "-", key)[:40] or "repo"
        while safe in used:
            safe += "-2"
        used.add(safe)
        d = detect.detect(path)
        data["repos"][safe] = {"path": str(path), "stack": d["stack"]}
        for kid, k in d["kinds"].items():
            if kid in data["kinds"]:
                continue
            entry = {"repo": safe}
            if k.get("driver"):
                entry["driver"] = k["driver"]
            else:
                entry["cmd"] = k["cmd"]
                if k.get("reports"):
                    entry["reports"] = k["reports"]
                entry["parser"] = k.get("parser") or ("junit" if k.get("reports") else "exit")
            for opt in ("env", "requires"):
                if k.get(opt):
                    entry[opt] = k[opt]
            if k.get("rerun"):
                entry["rerun"] = True
            if k.get("enabled") is False:
                entry["enabled"] = False
            data["kinds"][kid] = entry
    data["retention"] = {"keep_runs": 50, "keep_reports": 10}
    data["safety"] = {"allowed_hosts": list(config.DEFAULT_HOSTS)}
    return data


def ensure_config(ctx, force=False, out=print) -> Path:
    target = paths.project_config(ctx["slug"])
    if target.exists() and not force:
        return target
    data = build_config(ctx)
    text = ("# sinovchi konfiguratsiyasi — `loyihachi qa init` LOYIHACHI_REPOS dan yaratdi; qo'lda tahrirlash mumkin\n"
            + config.dumps(data))
    config.parse(tomllib.loads(text))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    out(f"Konfiguratsiya yozildi: {target}")
    return target


# --- platforma CLI ---

def loyihachi_bin() -> str:
    b = os.environ.get("SINOVCHI_LOYIHACHI_BIN") or shutil.which("loyihachi")
    if not b:
        raise AdapterError("`loyihachi` buyrug'i topilmadi")
    return b


def call(ctx, args, dry_run=False, out=print):
    """(ok, json|None, xato). dry_run — faqat chiqaradi."""
    argv = [loyihachi_bin()] + args
    if dry_run:
        out("[dry-run] " + " ".join(_q(a) for a in argv[1:]))
        return True, None, ""
    p = subprocess.run(argv, cwd=ctx["workspace"], capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        return False, None, (p.stderr or p.stdout).strip()[:300]
    try:
        return True, json.loads(p.stdout), ""
    except ValueError:
        return True, None, ""


def _q(a: str) -> str:
    return a if re.fullmatch(r"[\w./:=@%+-]+", a) else "'" + a.replace("'", "'\\''") + "'"


def _note(text: str) -> str:
    t = redact(re.sub(r"\s+", " ", text or "")).replace("|", "¦").strip()
    return t if len(t) <= NOTE_LIMIT else t[:NOTE_LIMIT - 1] + "…"


# --- natija → jadval ---

def rows_for(data: dict, full_run: bool, report_href: str | None) -> list:
    """[(repo, tur, result, note, cmd)]"""
    out = []
    for s in data["suites"]:
        tur = TUR.get(s["kind"])
        if not tur:
            continue
        cases = s["cases"]
        ok = sum(1 for c in cases if c["status"] in ("passed", "flaky"))
        flaky = sum(1 for c in cases if c["status"] == "flaky")
        st = s["status"]
        if s["kind"] == verify_mod.KIND and cases:
            bad = [c["name"].split(" — ")[0] for c in cases if c["status"] != "passed"]
            res = "pass" if not bad else "fail"
            note = f"AC {ok}/{len(cases)}" + (": " + ", ".join(bad) + " o'tmadi" if bad else "")
            out.append((s["repo"], tur, res, _note(note), "loyihachi qa verify"))
            continue
        if st in ("passed", "flaky"):
            res, note = "pass", f"{ok}/{len(cases)}" + (f", beqaror {flaky}" if flaky else "")
        elif st == "failed":
            bad = [c["name"] for c in cases if c["status"] in ("failed", "error")]
            res, note = "fail", f"{len(bad)}/{len(cases)}: " + "; ".join(bad[:3]) + (" …" if len(bad) > 3 else "")
        elif st == "error":
            res, note = "fail", "bajarilmadi: " + (s.get("message") or "")
        else:  # not_applicable / skipped
            res, note = "skip", s.get("message") or "bu repo'da taalluqli emas"
        cmd = f"loyihachi qa run -k {s['kind']}" if s["kind"] != "regression" else "loyihachi qa run"
        out.append((s["repo"], tur, res, _note(note), cmd))
    if full_run:
        out.append(("_all", TUR["manual"], "pending",
                    _note("hisobotni ko'rib chiqing" + (f": {report_href}" if report_href else "")), "loyihachi qa run"))
    return out


def table_repo(ctx, key: str) -> str:
    """Sinovçi repo kaliti → `--repo` qiymati. Jadvalda repo nomi (masalan «core-api») turadi, platforma esa
    rol kalitini (backend/mobile/source) ham taniydi — rol bo'lsa o'shani beramiz, bo'lmasa kalitning o'zini."""
    info = ctx["repos"].get(key)
    role = info.get("role") if isinstance(info, dict) else None
    return role if role in ("backend", "mobile", "source") else key


def publish_spec(ctx, spec, data, full_run, report_href, dry_run=False, out=print) -> list:
    errors = []
    day = data["started"][:10]
    for repo, tur, res, note, cmd in rows_for(data, full_run, report_href):
        args = ["spec", "results", "set", spec, "--repo", table_repo(ctx, repo), "--kind", tur, "--result", res, "--cmd", cmd,
                "--date", day, "--json"]
        if note:
            args += ["--note", note]
        ok, _, err = call(ctx, args, dry_run, out)
        if not ok:
            errors.append(f"spec {spec} · {repo} · {tur}: {err}")
    return errors


# --- backlog ---

def backlog_items(data: dict) -> list:
    """[(severity, problem, where)] — barqaror matn (dublikat platformada aniqlanadi)."""
    items = []
    for s in data["suites"]:
        if s["kind"] == "be.security":
            for c in s["cases"]:
                if c["status"] in ("failed", "error"):
                    items.append(("yuqori", f"Xavfsizlik: {c['name']}", s["repo"]))
        if s["kind"] == "app.audit":
            for c in s["cases"]:
                if c["status"] == "failed":
                    sev = "yuqori" if "[yuqori]" in c["name"] else "o'rta"
                    items.append((sev, f"Ilova auditi: {c['name']}", "" if s["repo"] == "_all" else s["repo"]))
        if s["status"] == "error" and s["kind"] not in ("regression", verify_mod.KIND):
            items.append(("o'rta", f"Sinovçi: {title(s['kind'])} ({s['repo']}) bajarilmadi", s["repo"]))
    for label in (data.get("regression") or {}).get("new_failures", []):
        items.append(("o'rta", f"Regressiya: {label}", label.split(" · ")[1] if " · " in label else ""))
    seen, uniq = set(), []
    for it in items:
        if it[1] not in seen:
            seen.add(it[1])
            uniq.append(it)
    return uniq


def publish_backlog(ctx, spec, data, dry_run=False, out=print) -> tuple:
    created, errors = [], []
    items = backlog_items(data)
    for sev, problem, where in items[:BACKLOG_LIMIT]:
        args = ["backlog", "add", "--severity", sev, "--problem", _note(problem), "--source", "qa", "--json"]
        if where:
            args += ["--where", table_repo(ctx, where)]
        if spec:
            args += ["--spec", spec]
        ok, js, err = call(ctx, args, dry_run, out)
        if not ok:
            errors.append(f"backlog: {err}")
        elif js and js.get("created"):
            created.append(js.get("id"))
    if len(items) > BACKLOG_LIMIT:
        out(f"backlog: {len(items) - BACKLOG_LIMIT} ta band qo'shilmadi (bir yugurishda ko'pi bilan {BACKLOG_LIMIT})")
    return created, errors


# --- panel: hisobot nusxasi va status.json ---

ALLOWED_SUFFIX = {".html", ".json", ".png", ".jpg", ".jpeg", ".svg", ".css", ".js", ".txt", ".mp4", ".webm"}
MAX_FILE = 512 * 1024 * 1024


def copy_report(ctx, run_dir: Path, data: dict, keep: int) -> str:
    """Hisobotni .workspace/plugins/qa/reports/<run_id>/ ga ko'chiradi; panelga havola (nisbiy) qaytaradi."""
    base = plugin_dir(ctx) / "reports"
    dest = base / data["run_id"]
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    copy = json.loads(json.dumps(data))
    for s in copy["suites"]:
        if s.get("log"):
            src = run_dir / s["log"]
            new = s["log"] + ".txt"  # panel .log turini bermaydi
            if src.is_file() and src.stat().st_size <= MAX_FILE:
                (dest / new).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dest / new)
                s["log"] = new
            else:
                s["log"] = ""
        for c in s["cases"]:
            kept = []
            for m in c.get("media", []):
                src = run_dir / m
                if src.suffix.lower() in ALLOWED_SUFFIX and src.is_file() and src.stat().st_size <= MAX_FILE:
                    (dest / m).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, dest / m)
                    kept.append(m)
            c["media"] = kept
    (dest / "results.json").write_text(json.dumps(copy, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (dest / "report.html").write_text(report.html_page(copy), encoding="utf-8")
    old = sorted(p.name for p in base.iterdir() if p.is_dir())
    for name in old[:-keep] if keep > 0 else []:
        shutil.rmtree(base / name, ignore_errors=True)
    return f"reports/{data['run_id']}/report.html"


def accept_card(data: dict) -> list:
    acc = next((s for s in data["suites"] if s["kind"] == verify_mod.KIND), None)
    if not acc or not acc["cases"]:
        return []
    ok = sum(1 for c in acc["cases"] if c["status"] == "passed")
    return [{"label": T["accept"], "value": f"{ok}/{len(acc['cases'])}", "tone": "ok" if ok == len(acc["cases"]) else "bad"}]


def status_doc(data: dict, report_href: str) -> dict:
    level, text, _ = report.verdict(data)
    s = data["summary"]
    ok = s["passed"] + s["flaky"]
    sec = sum(1 for su in data["suites"] if su["kind"] == "be.security"
              for c in su["cases"] if c["status"] in ("failed", "error"))
    reg = data.get("regression") or {}
    newf = len(reg.get("new_failures") or [])
    rows = []
    for su in data["suites"][:500]:
        n = len(su["cases"])
        p = sum(1 for c in su["cases"] if c["status"] in ("passed", "flaky"))
        rows.append([title(su["kind"]), su["repo"],
                     {"text": report.WORD[su["status"]], "tone": TONE[su["status"]]}, f"{p}/{n}",
                     _note(su.get("message") or "")])
    return {
        "schema": 1,
        "title": T["title"],
        "updated": int(datetime.fromisoformat(data.get("finished") or data["started"]).timestamp()),
        "cards": [
            {"label": T["verdict"], "value": text.split(" — ")[0],
             "tone": {"yes": "ok", "conditional": "warn", "no": "bad"}[level]},
        ] + accept_card(data) + [
            {"label": T["tests"], "value": f"{ok}/{s['cases']}", "tone": "ok" if ok == s["cases"] else "bad"},
            {"label": T["security"], "value": str(sec), "tone": "bad" if sec else "ok"},
            {"label": T["regress"], "value": str(newf) if reg.get("baseline") else "—",
             "tone": "bad" if newf else ("ok" if reg.get("baseline") else "neutral")},
        ],
        "table": {"columns": [T["kind"], T["repo"], T["result"], T["passed"], T["note"]], "rows": rows},
        "links": [{"label": T["report"], "href": report_href},
                  {"label": T["json"], "href": report_href.rsplit("/", 1)[0] + "/results.json"}],
    }


def write_status(ctx, doc: dict) -> Path:
    d = plugin_dir(ctx)
    d.mkdir(parents=True, exist_ok=True)
    p = d / "status.json"
    text = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    if len(text.encode()) > 256 * 1024:
        doc["table"]["rows"] = doc["table"]["rows"][:50]
        text = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(p)
    return p


# --- buyruqlar ---

def publish(ctx, cfg, run_dir: Path, data: dict, spec, full_run, dry_run=False, backlog=True, out=print) -> int:
    errors = []
    if dry_run:
        href = f"reports/{data['run_id']}/report.html"
        out(f"[dry-run] hisobot nusxasi → {plugin_dir(ctx) / href}")
        out(f"[dry-run] status.json → {plugin_dir(ctx) / 'status.json'}")
    else:
        href = copy_report(ctx, run_dir, data, cfg.keep_reports)
        write_status(ctx, status_doc(data, href))
        out(f"Panel: {plugin_dir(ctx) / 'status.json'}")
    if spec:
        errors += publish_spec(ctx, spec, data, full_run, f".workspace/plugins/{PLUGIN}/{href}", dry_run, out)
        if not dry_run and not errors:
            out(f"Spec {spec}: «Test natijalari» jadvali yangilandi")
    else:
        out("Spec berilmagan (--spec NNNN yoki LOYIHACHI_SPEC) — jadval yangilanmadi")
    if backlog:
        created, berr = publish_backlog(ctx, spec, data, dry_run, out)
        errors += berr
        if created:
            out(f"Backlog: yangi bandlar {', '.join(created)}")
    for e in errors:
        out(f"⚠️ {e}")
    return 3 if errors else 0


def cmd_run(args, ctx, out):
    cfg = config.load(ensure_config(ctx, out=out))
    spec = args.spec or ctx["spec"]
    prog = None if args.quiet else (lambda m: out(m))
    _, run_dir, data = runner.run(cfg, args.kind, None, progress=prog)
    out("")
    out(f"Chiqarish mumkinmi: {report.verdict(data)[1]}")
    out(f"Hisobot: {run_dir / 'report.html'}")
    pub = publish(ctx, cfg, run_dir, data, spec, full_run=not args.kind, dry_run=args.dry_run,
                  backlog=not args.no_backlog, out=out)
    if pub:
        return pub
    return 0 if data["status"] in ("passed", "flaky", "skipped", "not_applicable") else 1


def cmd_publish(args, ctx, out):
    cfg = config.load(ensure_config(ctx, out=out))
    run_dir = runner.find_run(cfg.name, args.run)
    data = results.read(run_dir / "results.json")
    full = {s["kind"] for s in data["suites"]} >= {k.id for k in cfg.kinds.values() if k.enabled}
    return publish(ctx, cfg, run_dir, data, args.spec or ctx["spec"], full_run=full, dry_run=args.dry_run,
                   backlog=not args.no_backlog, out=out)


def spec_file(ctx, spec: str | None) -> Path:
    if not spec:
        raise AdapterError("spec raqami kerak: --spec NNNN (yoki LOYIHACHI_SPEC)")
    if not re.fullmatch(r"\d{4}", spec):
        raise AdapterError(f"spec raqami 4 xonali bo'lsin: {spec}")
    found = sorted((ctx["workspace"] / "docs" / "specs").glob(f"{spec}-*.md"))
    if len(found) != 1:
        raise AdapterError(f"spec {spec}: " + ("topilmadi" if not found else
                           "bir nechta fayl — " + ", ".join(f.name for f in found)))
    return found[0]


def cmd_verify(args, ctx, out):
    cfg = config.load(ensure_config(ctx, out=out))
    spec = args.spec or ctx["spec"]
    sf = spec_file(ctx, spec)
    sdir = verify_mod.scenarios_dir(cfg.name, spec)
    prog = None if args.quiet else (lambda m: out(m))
    _, run_dir, data = verify_mod.verify(cfg, sf, sdir, regression=not args.no_regression, progress=prog)
    acc = next(s for s in data["suites"] if s["kind"] == verify_mod.KIND)
    out("")
    for c in acc["cases"]:
        out(f"{'✅' if c['status'] == 'passed' else ('❌' if c['status'] == 'failed' else '⚠️')} {c['name']}")
        if c["status"] != "passed" and c.get("message"):
            out("   " + c["message"].splitlines()[0])
    out(f"Chiqarish mumkinmi: {report.verdict(data)[1]}")
    out(f"Hisobot: {run_dir / 'report.html'}")
    pub = publish(ctx, cfg, run_dir, data, spec, full_run=False, dry_run=args.dry_run,
                  backlog=not args.no_backlog, out=out)
    if pub:
        return pub
    return 0 if data["status"] in ("passed", "flaky", "skipped", "not_applicable") else 1


def cmd_scenario(args, ctx, out):
    cfg = config.load(ensure_config(ctx, out=out))
    spec = args.spec or ctx["spec"]
    sf = spec_file(ctx, spec)
    sdir = verify_mod.scenarios_dir(cfg.name, spec)
    if args.action == "init":
        made = verify_mod.init_scenarios(sf, sdir, args.type)
        out(f"Papka: {sdir}")
        for f in made:
            out(f"  + {f.name}")
        out(f"Yangi qoralama: {len(made)} ta")
        return 0
    try:
        have = {s.ac for s in scen.load_dir(sdir)}
    except scen.ScenarioError as e:
        raise AdapterError(str(e)) from None
    out(f"Papka: {sdir}")
    missing = []
    for ac, text in scen.spec_acs(sf):
        out(f"  {'✅' if ac in have else '— '} {ac}: {text[:100]}")
        if ac not in have:
            missing.append(ac)
    if missing:
        out(f"Ssenariysiz AC: {', '.join(missing)}")
    return 1 if missing else 0


def cmd_init(args, ctx, out):
    p = paths.project_config(ctx["slug"])
    if p.exists() and not args.force:
        out(f"Konfiguratsiya bor: {p} (--force bilan qayta yaratiladi)")
        return 0
    ensure_config(ctx, force=True, out=out)
    cfg = config.load(p)
    out(f"Turlar: {', '.join(cfg.kinds) or 'yo‘q'}")
    out("API va xavfsizlik tekshiruvlari uchun [api] va [security] bo'limlarini qo'lda qo'shing (README).")
    return 0


def cmd_status(args, ctx, out):
    p = plugin_dir(ctx) / "status.json"
    if not p.is_file():
        out("Hali yugurish yo'q — `loyihachi qa run`")
        return 0
    doc = json.loads(p.read_text(encoding="utf-8"))
    upd = doc.get("updated")
    out(f"Yangilangan: {datetime.fromtimestamp(upd).isoformat(timespec='seconds') if isinstance(upd, int) else upd}")
    for c in doc.get("cards", []):
        out(f"  {c['label'].get('uz-Latn')}: {c['value']}")
    for ln in doc.get("links", []):
        out(f"  {ln['label'].get('uz-Latn')}: {plugin_dir(ctx) / ln['href']}")
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="loyihachi qa", description="Sinovçi — Loyihaçi plagini")
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("run", help="testlarni yuritish va natijani spec, backlog va panelga berish")
    sp.add_argument("--spec", help="spec raqami (sukut: LOYIHACHI_SPEC)")
    sp.add_argument("-k", "--kind", action="append", help="faqat shu tur")
    sp.add_argument("--dry-run", action="store_true", help="platformaga yozmasdan, nima qilinishini ko'rsatish")
    sp.add_argument("--no-backlog", action="store_true")
    sp.add_argument("-q", "--quiet", action="store_true")
    sp.set_defaults(fn=cmd_run)
    sp = sub.add_parser("publish", help="mavjud yugurish natijasini platformaga berish")
    sp.add_argument("run", nargs="?", default="latest")
    sp.add_argument("--spec")
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--no-backlog", action="store_true")
    sp.set_defaults(fn=cmd_publish)
    sp = sub.add_parser("verify", help="vazifani tekshirish: spec'dagi har AC uchun ssenariy (video/replay) + regressiya")
    sp.add_argument("--spec", help="spec raqami (sukut: LOYIHACHI_SPEC)")
    sp.add_argument("--no-regression", action="store_true", help="faqat qabul ssenariylari")
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--no-backlog", action="store_true")
    sp.add_argument("-q", "--quiet", action="store_true")
    sp.set_defaults(fn=cmd_verify)
    sp = sub.add_parser("scenario", help="qabul ssenariylari: init (qoralama) | check")
    sp.add_argument("action", choices=["init", "check"])
    sp.add_argument("--spec")
    sp.add_argument("--type", choices=["http", "web"], default="http")
    sp.set_defaults(fn=cmd_scenario)
    sp = sub.add_parser("init", help="LOYIHACHI_REPOS dan sinovchi konfiguratsiyasi")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(fn=cmd_init)
    sp = sub.add_parser("status", help="panel holati")
    sp.set_defaults(fn=cmd_status)
    return p


def main(argv=None, out=print) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args, env_ctx(), out)
    except (AdapterError, config.ConfigError, FileNotFoundError) as e:
        print(f"loyihachi qa: {e}", file=sys.stderr)
        return 2
