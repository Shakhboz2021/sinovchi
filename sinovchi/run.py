"""Yugurish: konfiguratsiyadagi turlarni bajaradi, natijani yagona modelga yig'adi va saqlaydi.

Repo'lar parallel, bitta repo ichida turlar ketma-ket (bir xil build papkasi uchun).
Natija: ~/.local/share/sinovchi/runs/<loyiha>/<run_id>/ (results.json, logs/, junit/).
"""
import os
import shlex
import shutil
import signal
import subprocess
import time
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import baseline as baseline_mod
from . import gitguard, junit, paths, report, results
from .config import STATIC_PARSERS, Config, KindConf
from .drivers import dotnet, flutter, golang, node, rust, static, swift
from .drivers import python as pyt
from .redact import redact

LOG_LIMIT = 20 * 1024 * 1024  # 20 MB dan katta log qisqartiriladi

# Natija logdan o'qiladigan parser'lar: (log matni, repo) → Case'lar ...
LOG_TESTS = {"unittest": lambda t, r: pyt.parse_unittest(t), "pytest": lambda t, r: pyt.parse_pytest(t),
             "jest-json": node.parse_jest_json, "go-test": lambda t, r: golang.parse_go_test(t),
             "cargo": lambda t, r: rust.parse_cargo(t)}
# ... yoki statik tahlil topilmalari; None — vosita ishlamadi (natija o'qilmadi)
LOG_FINDINGS = {"eslint": node.parse_eslint, "clippy": lambda t, r: rust.parse_clippy(t), "ruff": pyt.parse_ruff}
REPORT_TESTS = {"junit": junit.parse_file, "swift": junit.parse_file, "trx": dotnet.parse_trx}   # hisobot fayllaridan Case'lar


def _now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def new_run_dir(project: str) -> tuple:
    base = paths.runs_dir(project)
    base.mkdir(parents=True, exist_ok=True)
    rid = datetime.now().strftime("%Y%m%d-%H%M%S")
    cand, n = rid, 1
    while True:
        d = base / cand
        try:
            d.mkdir()
            return cand, d
        except FileExistsError:
            n += 1
            cand = f"{rid}-{n}"


def _redact_file(p: Path):
    try:
        data = p.read_bytes()
    except OSError:
        return
    if len(data) > LOG_LIMIT:
        data = data[:LOG_LIMIT // 2] + b"\n... (qisqartirildi) ...\n" + data[-LOG_LIMIT // 2:]
    p.write_text(redact(data.decode("utf-8", "replace")), encoding="utf-8")


def _exec(k: KindConf, cwd: Path, log: Path):
    """(exit_code | None, xabar)."""
    env = {**os.environ, **k.env}
    with open(log, "wb") as fh:
        try:
            proc = subprocess.Popen(k.cmd, cwd=cwd, env=env, stdout=fh, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, start_new_session=True)
        except FileNotFoundError:
            return None, f"buyruq topilmadi: {k.cmd[0]}"
        except PermissionError:
            return None, f"buyruqni ishga tushirib bo'lmadi (ruxsat yo'q): {k.cmd[0]}"
        try:
            return proc.wait(timeout=k.timeout), ""
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=10)
            except (subprocess.TimeoutExpired, ProcessLookupError):
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
            return None, f"vaqt tugadi ({k.timeout} s)"


def _fresh_reports(repo: Path, patterns, since: float) -> list:
    """Shu yugurishda yozilgan hisobot fayllari (eskilari hisobga olinmaydi)."""
    out, seen = [], set()
    for pat in patterns:
        for p in sorted(repo.glob(pat)):
            if p.is_file() and p not in seen:
                try:
                    if p.stat().st_mtime >= since - 1:
                        out.append(p)
                        seen.add(p)
                except OSError:
                    pass
    return out


def docker_ok():
    """(ishlayaptimi, sabab)."""
    try:
        p = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], capture_output=True, timeout=30)
    except FileNotFoundError:
        return False, "docker o'rnatilmagan"
    except subprocess.TimeoutExpired:
        return False, "docker javob bermadi (30 s)"
    if p.returncode != 0:
        return False, "Docker ishlamayapti (docker info xato qaytardi)"
    return True, ""


def run_builtin(cfg: Config, k: KindConf, ctx_cache: dict) -> results.Suite:
    from .drivers import api, apictx, i18n, security
    suite = results.Suite(kind=k.kind, repo=k.repo, cmd=f"(ichki: {k.driver})")
    t0 = time.time()
    if k.driver == "audit":
        return audit_suite(cfg, k, suite, t0)
    if k.driver == "i18n":
        repo = cfg.repos[k.repo].path
        if not repo.is_dir():
            suite.status, suite.message = "error", f"repo papkasi topilmadi: {repo}"
            return suite
        cases, msg = i18n.run(repo, k.options)
        suite.duration, suite.cases, suite.message = time.time() - t0, cases, redact(msg)
        suite.status = results.suite_status(cases) if cases else "not_applicable"
        return suite
    try:
        if "ctx" not in ctx_cache:
            ctx_cache["ctx"] = apictx.ApiContext(cfg)
        ctx = ctx_cache["ctx"]
        cases, msg = (api.run if k.driver == "api" else security.run)(ctx)
    except apictx.ContextError as e:
        suite.status, suite.message, suite.duration = "error", redact(str(e)), time.time() - t0
        return suite
    suite.duration = time.time() - t0
    suite.cases = cases
    suite.message = redact(msg)
    if not cases:
        suite.status = "not_applicable"
    else:
        suite.status = results.suite_status(cases)
    return suite


def audit_suite(cfg: Config, k: KindConf, suite: results.Suite, t0: float) -> results.Suite:
    from .config import APP_TARGETS
    from .drivers import appaudit
    names = [k.repo] if k.repo else [t.name for t in cfg.targets.values() if t.kind in APP_TARGETS]
    suite.repo = k.repo or "_all"
    if not names:
        suite.status, suite.message = "not_applicable", "[targets] da ilova (apk/aab/ipa/ios-app) yo'q"
        return suite
    msgs = []
    for n in names:
        t = cfg.targets[n]
        try:
            found, info = appaudit.audit(Path(t.location), t.kind, k.options)
        except (appaudit.AuditError, OSError, KeyError, ValueError) as e:
            suite.cases.append(results.Case(name=f"{n}: audit", classname=n, status="error",
                                            message=redact(str(e))[:results.MSG_LIMIT]))
            msgs.append(f"{n}: xato")
            continue
        cases, msg = appaudit.to_cases(found, info, k.fail_on)
        for c in cases:
            c.name = f"{n}: {c.name}" if len(names) > 1 else c.name
            c.classname = f"{n}.{c.classname}"
        suite.cases += cases
        msgs.append(f"{n}: {msg}" if len(names) > 1 else msg)
    suite.duration = time.time() - t0
    suite.status = results.suite_status(suite.cases)
    if all(c.status == "error" for c in suite.cases):
        suite.status = "error"                     # birorta ham ilova o'qilmadi
    suite.message = redact("; ".join(msgs + [c.message for c in suite.cases if c.status == "error"]))
    return suite


def _attempt(cfg: Config, k: KindConf, run_dir: Path, before, files=None, tag="") -> results.Suite:
    """Buyruqni bir marta bajarib, natijani o'qiydi (gitguard tekshiruvisiz)."""
    repo = cfg.repos[k.repo]
    test_dir = k.options.get("test_dir", "test")
    suite = results.Suite(kind=k.kind, repo=k.repo, cmd="")
    fid = k.id.replace(":", "-") + f".{k.repo}" + (f".{tag}" if tag else "")   # fayl nomi uchun
    if files:
        shown = files if len(files) <= 5 else [f"({len(files)} fayl)"]
        suite.cmd = redact(shlex.join(list(k.cmd) + shown))
        k = replace(k, cmd=list(k.cmd) + list(files))
    else:
        suite.cmd = redact(shlex.join(k.cmd))
    logs = run_dir / "logs"
    logs.mkdir(exist_ok=True)
    log = logs / f"{fid}.log"
    suite.log = str(log.relative_to(run_dir))

    t0 = time.time()
    code, err = _exec(k, repo.path, log)
    suite.duration = time.time() - t0
    suite.exit_code = code
    _redact_file(log)

    cases, problems, findings, static_msg = [], [], [], ""
    if k.parser == "flutter":
        moved = flutter.collect_failures(repo.path, test_dir, set(before or {}), t0,
                                         run_dir / "media" / fid)
        cases = flutter.parse_machine(log.read_text(encoding="utf-8", errors="replace"), repo.path)
        for c in cases:
            if c.status in ("failed", "error"):
                cdir = str(Path(c.classname).parent) if c.classname else ""
                c.media = [str(f.relative_to(run_dir)) for d, f in moved if cdir == d or cdir.startswith(d + "/")]
        if moved:
            problems.append(f"golden farq rasmlari: {len(moved)} ta (repo'dan natija papkasiga ko'chirildi)")
    elif k.parser in LOG_TESTS:
        cases = LOG_TESTS[k.parser](log.read_text(encoding="utf-8", errors="replace"), repo.path)
    elif k.parser == "dart-analyze":
        findings = flutter.parse_analyze(log.read_text(encoding="utf-8", errors="replace"), repo.path)
        if findings or code == 0:
            cases, static_msg = static.to_cases(findings, k.fail_on)
    elif k.parser in LOG_FINDINGS:
        found = LOG_FINDINGS[k.parser](log.read_text(encoding="utf-8", errors="replace"), repo.path)
        if found is not None:
            cases, static_msg = static.to_cases(found, k.fail_on)
    elif k.parser != "exit":
        dest = run_dir / "reports" / fid
        parsed_any = False
        for i, rp in enumerate(_fresh_reports(repo.path, k.reports, t0)):
            try:
                if k.parser in REPORT_TESTS:
                    cases += REPORT_TESTS[k.parser](rp)
                else:
                    findings += static.PARSERS[k.parser](rp, repo.path)
                parsed_any = True
            except (junit.JUnitError, static.StaticError, dotnet.TrxError, OSError) as e:
                problems.append(f"{rp.name}: {e}")
                continue
            dest.mkdir(parents=True, exist_ok=True)
            out = dest / f"{i:03d}-{rp.name}"
            shutil.copyfile(rp, out)
            _redact_file(out)
            suite.reports.append(str(out.relative_to(run_dir)))
        if k.parser == "swift":
            swift.enrich(cases, log.read_text(encoding="utf-8", errors="replace"), repo.path)
        if k.parser in STATIC_PARSERS and parsed_any:
            cases, static_msg = static.to_cases(findings, k.fail_on)
    suite.cases = cases

    if err:
        suite.status, suite.message = "error", err
    elif k.parser == "exit":
        st = "passed" if code == 0 else "failed"
        suite.cases = [results.Case(name=suite.cmd or k.id, status=st, duration=suite.duration,
                                    message="" if code == 0 else f"chiqish kodi {code} (log: {suite.log})")]
        suite.status = st
    elif not cases:
        suite.status = "error"
        what = f"hisobot topilmadi ({', '.join(k.reports)})" if k.reports else f"natija logdan o'qilmadi (log: {suite.log})"
        suite.message = f"{what}; chiqish kodi {code}" + (f"; {'; '.join(problems)}" if problems else "")
    elif k.parser in STATIC_PARSERS + ("dart-analyze",) + tuple(LOG_FINDINGS):
        suite.status = results.suite_status(cases)
        suite.message = "; ".join(filter(None, [static_msg] + problems))
    else:
        suite.status = results.suite_status(cases)
        if code not in (0, None) and suite.status in ("passed", "flaky", "skipped"):
            suite.status = "error"
            suite.message = f"testlar o'tdi, lekin buyruq {code} kodi bilan tugadi (log: {suite.log})"
        if problems:
            suite.message = "; ".join(filter(None, [suite.message] + problems))
    return suite


def _key(c) -> tuple:
    return (c.classname, c.name)


def merge_rerun(first: results.Suite, second: results.Suite) -> results.Suite:
    """Birinchi urinishda yiqilib, qayta urinishda o'tgan testlar — flaky."""
    again = {_key(c): c for c in second.cases}
    flaky = still = 0
    for c in first.cases:
        if c.status not in ("failed", "error"):
            continue
        c2 = again.get(_key(c))
        if c2 is not None and c2.status == "passed":
            c.message = f"1-urinishda yiqildi, qayta urinishda o'tdi: {c.message}"[:results.MSG_LIMIT]
            c.status = "flaky"
            flaky += 1
        else:
            still += 1
    first.status = results.suite_status(first.cases)
    first.message = "; ".join(filter(None, [first.message if still else "",
                                            f"qayta urinish: flaky {flaky}, yana yiqildi {still} (log: {second.log})"]))
    first.reports += second.reports
    first.duration += second.duration
    return first


def run_kind(cfg: Config, k: KindConf, run_dir: Path, ctx_cache=None) -> results.Suite:
    if k.driver != "command":
        return run_builtin(cfg, k, ctx_cache if ctx_cache is not None else {})
    repo = cfg.repos[k.repo]
    suite = results.Suite(kind=k.kind, repo=k.repo, cmd=redact(shlex.join(k.cmd)))
    if "node_modules" in k.requires and not node.has_modules(repo.path):
        suite.status = "error"
        suite.message = ("bog'liqliklar o'rnatilmagan (node_modules yo'q) — avval npm ci / pnpm install / yarn install; "
                         "Sinovçi o'zi o'rnatmaydi")
        return suite
    if "docker" in k.requires:
        ok, why = docker_ok()
        if not ok:
            suite.status, suite.message = "error", f"{why} — integratsion testlar (Testcontainers) uchun kerak"
            return suite
    if not repo.path.is_dir():
        suite.status, suite.message = "error", f"repo papkasi topilmadi: {repo.path}"
        return suite
    files = None
    if k.parser == "flutter":
        test_dir = k.options.get("test_dir", "test")
        select = k.options.get("select", flutter.DEFAULT_SELECT.get(k.kind, "all"))
        files = flutter.select_files(repo.path, select, test_dir)
        if not files:
            suite.status = "not_applicable"
            suite.message = f"{test_dir}/ da «{select}» turidagi test fayli yo'q"
            return suite

    before = gitguard.snapshot(repo.path)
    suite = _attempt(cfg, k, run_dir, before, files)
    failed = [c for c in suite.cases if c.status in ("failed", "error")]
    if k.rerun and failed and suite.exit_code is not None and k.parser in ("junit", "flutter"):
        again_files = sorted({c.classname for c in failed if c.classname}) if k.parser == "flutter" else None
        if k.parser != "flutter" or again_files:
            second = _attempt(cfg, k, run_dir, before, again_files, tag="rerun")
            suite = merge_rerun(suite, second)

    changes = gitguard.diff(before, gitguard.snapshot(repo.path))
    if changes:
        suite.repo_changes = changes[:50]
        suite.status = "error"
        suite.message = "; ".join(filter(None, [suite.message,
                                               f"repo'da kuzatiladigan fayllar o'zgardi ({len(changes)} ta) — iz qolmasligi kerak"]))
    suite.message = redact(suite.message)
    return suite


def select(cfg: Config, kinds=None, repos=None) -> list:
    out = []
    for k in cfg.kinds.values():
        if kinds and k.id not in kinds and k.kind not in kinds:
            continue
        if repos and k.repo not in repos:
            continue
        if not k.enabled and not kinds:
            continue
        out.append(k)
    return out


EXPECTED = {
    "gradle": ("be.unit", "be.integration", "be.api", "be.security", "be.static"),
    "maven": ("be.unit", "be.integration", "be.api", "be.security", "be.static"),
    "flutter": ("mob.unit", "mob.widget", "mob.i18n", "mob.static"),
    "python": ("be.unit",),
    "go": ("be.unit", "be.static"),
    "rust": ("be.unit", "be.static"),
    "dotnet": ("be.unit",),
    "swift": ("be.unit",),
}


def gaps(cfg: Config) -> list:
    """Repo stack'iga ko'ra kutilgan, lekin konfiguratsiyada yo'q (yoki o'chirilgan) MVP turlari."""
    have = {k.kind for k in cfg.kinds.values() if k.enabled}
    want = []
    for r in cfg.repos.values():
        for kid in EXPECTED.get(r.stack, ()):
            if kid not in have and kid not in want:
                want.append(kid)
    return want


def run(cfg: Config, kinds=None, repos=None, progress=None, baseline=None, extra=None, only_extra=False) -> tuple:
    """(Run, run_dir, results dict). extra(run_dir, progress) → [Suite] — oldin yuritiladi (qabul ssenariylari);
    only_extra — sozlangan turlarsiz, faqat extra."""
    chosen = [] if only_extra else select(cfg, kinds, repos)
    rid, run_dir = new_run_dir(cfg.name)
    run = results.Run(project=cfg.name, run_id=rid, started=_now_iso())
    t0 = time.time()
    first = list(extra(run_dir, progress)) if extra else []
    from . import targets as tg
    used = {k.repo for k in chosen if k.repo in cfg.repos}
    # monorepo: ichki loyiha yo'li git/arxiv ildizi ichida bo'lsa — ildiz manbasi ham qayta olinadi
    roots = {r.name for r in cfg.repos.values() if r.origin_kind
             and any(cfg.repos[u].path.is_relative_to(r.path) for u in used)}
    for rname in sorted(used | roots):
        err = tg.ensure(cfg.repos[rname], cfg.name)
        if err and progress:
            progress(f"⚠️ {rname}: manba olinmadi — {err}")
    groups = {}
    for k in chosen:
        groups.setdefault(k.repo, []).append(k)

    ctx_cache = {}

    def do_repo(items):
        out = []
        for k in items:
            if progress:
                progress(f"→ {k.id} ({k.repo or 'barcha ilovalar'})")
            s = run_kind(cfg, k, run_dir, ctx_cache)
            if progress:
                progress(f"  {k.id} ({k.repo or 'barcha ilovalar'}): {s.status}")
            out.append(s)
        return out

    if groups:
        with ThreadPoolExecutor(max_workers=len(groups)) as ex:
            for suites in ex.map(do_repo, groups.values()):
                run.suites += suites
    order = {}
    for i, k in enumerate(chosen):
        order.setdefault(k.kind, i)
    run.suites.sort(key=lambda s: (order.get(s.kind, 0), s.repo))
    run.suites = first + run.suites
    run.gaps = gaps(cfg) if not kinds and not repos and not only_extra else []
    run.regression, reg_suite = baseline_mod.regression(cfg.name, run.to_dict(), baseline)
    run.suites.append(reg_suite)
    run.duration = time.time() - t0
    run.finished = _now_iso()
    data = results.write(run, run_dir / "results.json")
    report.write(data, run_dir)
    (paths.runs_dir(cfg.name) / "latest").write_text(rid + "\n", encoding="utf-8")
    return run, run_dir, data


def list_runs(project: str) -> list:
    base = paths.runs_dir(project)
    if not base.is_dir():
        return []
    return sorted(p.name for p in base.iterdir() if p.is_dir() and (p / "results.json").is_file())


def find_run(project: str, ref: str | None) -> Path:
    runs = list_runs(project)
    if not runs:
        raise FileNotFoundError(f"'{project}' uchun yugurish yo'q")
    if ref in (None, "", "latest"):
        return paths.runs_dir(project) / runs[-1]
    if ref in runs:
        return paths.runs_dir(project) / ref
    raise FileNotFoundError(f"yugurish topilmadi: {ref}")


def clean(project: str, keep: int, dry_run=False) -> list:
    """Eng yangi `keep` tadan tashqari yugurishlarni o'chiradi; o'chiriladiganlar ro'yxati."""
    runs = list_runs(project)
    old = runs[:-keep] if keep > 0 else runs
    keep_id = baseline_mod.pinned(project)
    old = [r for r in old if r != keep_id]  # qadalgan baza o'chirilmaydi
    if not dry_run:
        for r in old:
            shutil.rmtree(paths.runs_dir(project) / r, ignore_errors=True)
    return old
