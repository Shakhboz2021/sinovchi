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

from . import gitguard, junit, paths, results
from .config import STATIC_PARSERS, Config, KindConf
from .drivers import flutter, static
from .redact import redact

LOG_LIMIT = 20 * 1024 * 1024  # 20 MB dan katta log qisqartiriladi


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
    suite = results.Suite(kind=k.id, repo=k.repo, cmd=f"(ichki: {k.driver})")
    t0 = time.time()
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


def run_kind(cfg: Config, k: KindConf, run_dir: Path, ctx_cache=None) -> results.Suite:
    if k.driver != "command":
        return run_builtin(cfg, k, ctx_cache if ctx_cache is not None else {})
    repo = cfg.repos[k.repo]
    suite = results.Suite(kind=k.id, repo=k.repo, cmd=redact(shlex.join(k.cmd)))
    if "docker" in k.requires:
        ok, why = docker_ok()
        if not ok:
            suite.status, suite.message = "error", f"{why} — integratsion testlar (Testcontainers) uchun kerak"
            return suite
    if not repo.path.is_dir():
        suite.status, suite.message = "error", f"repo papkasi topilmadi: {repo.path}"
        return suite
    test_dir = k.options.get("test_dir", "test")
    if k.parser == "flutter":
        select = k.options.get("select", flutter.DEFAULT_SELECT.get(k.id, "all"))
        files = flutter.select_files(repo.path, select, test_dir)
        if not files:
            suite.status = "not_applicable"
            suite.message = f"{test_dir}/ da «{select}» turidagi test fayli yo'q"
            return suite
        k = replace(k, cmd=list(k.cmd) + files)
        suite.cmd = redact(shlex.join(k.cmd if len(files) <= 5 else list(k.cmd[:-len(files)]) + [f"({len(files)} fayl)"]))
    logs = run_dir / "logs"
    logs.mkdir(exist_ok=True)
    log = logs / f"{k.id}.{k.repo}.log"
    suite.log = str(log.relative_to(run_dir))

    before = gitguard.snapshot(repo.path)
    t0 = time.time()
    code, err = _exec(k, repo.path, log)
    suite.duration = time.time() - t0
    suite.exit_code = code
    _redact_file(log)

    cases, problems, findings, static_msg = [], [], [], ""
    if k.parser == "flutter":
        moved = flutter.collect_failures(repo.path, test_dir, set(before or {}), t0,
                                         run_dir / "media" / f"{k.id}.{k.repo}")
        cases = flutter.parse_machine(log.read_text(encoding="utf-8", errors="replace"), repo.path)
        for c in cases:
            if c.status in ("failed", "error"):
                cdir = str(Path(c.classname).parent) if c.classname else ""
                c.media = [str(f.relative_to(run_dir)) for d, f in moved if cdir == d or cdir.startswith(d + "/")]
        if moved:
            problems.append(f"golden farq rasmlari: {len(moved)} ta (repo'dan natija papkasiga ko'chirildi)")
    elif k.parser == "dart-analyze":
        findings = flutter.parse_analyze(log.read_text(encoding="utf-8", errors="replace"), repo.path)
        if findings or code == 0:
            cases, static_msg = static.to_cases(findings, k.fail_on)
    elif k.parser != "exit":
        dest = run_dir / "reports" / f"{k.id}.{k.repo}"
        parsed_any = False
        for i, rp in enumerate(_fresh_reports(repo.path, k.reports, t0)):
            try:
                if k.parser == "junit":
                    cases += junit.parse_file(rp)
                else:
                    findings += static.PARSERS[k.parser](rp, repo.path)
                parsed_any = True
            except (junit.JUnitError, static.StaticError, OSError) as e:
                problems.append(f"{rp.name}: {e}")
                continue
            dest.mkdir(parents=True, exist_ok=True)
            out = dest / f"{i:03d}-{rp.name}"
            shutil.copyfile(rp, out)
            _redact_file(out)
            suite.reports.append(str(out.relative_to(run_dir)))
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
    elif k.parser in STATIC_PARSERS + ("dart-analyze",):
        suite.status = results.suite_status(cases)
        suite.message = "; ".join(filter(None, [static_msg] + problems))
    else:
        suite.status = results.suite_status(cases)
        if code not in (0, None) and suite.status in ("passed", "flaky", "skipped"):
            suite.status = "error"
            suite.message = f"testlar o'tdi, lekin buyruq {code} kodi bilan tugadi (log: {suite.log})"
        if problems:
            suite.message = "; ".join(filter(None, [suite.message] + problems))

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
        if kinds and k.id not in kinds:
            continue
        if repos and k.repo not in repos:
            continue
        if not k.enabled and not kinds:
            continue
        out.append(k)
    return out


def run(cfg: Config, kinds=None, repos=None, progress=None) -> tuple:
    """(Run, run_dir, results dict)."""
    chosen = select(cfg, kinds, repos)
    rid, run_dir = new_run_dir(cfg.name)
    run = results.Run(project=cfg.name, run_id=rid, started=_now_iso())
    t0 = time.time()
    groups = {}
    for k in chosen:
        groups.setdefault(k.repo, []).append(k)

    ctx_cache = {}

    def do_repo(items):
        out = []
        for k in items:
            if progress:
                progress(f"→ {k.id} ({k.repo})")
            s = run_kind(cfg, k, run_dir, ctx_cache)
            if progress:
                progress(f"  {k.id} ({k.repo}): {s.status}")
            out.append(s)
        return out

    if groups:
        with ThreadPoolExecutor(max_workers=len(groups)) as ex:
            for suites in ex.map(do_repo, groups.values()):
                run.suites += suites
    order = {k.id: i for i, k in enumerate(chosen)}
    run.suites.sort(key=lambda s: (order.get(s.kind, 0), s.repo))
    run.duration = time.time() - t0
    run.finished = _now_iso()
    data = results.write(run, run_dir / "results.json")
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
    if not dry_run:
        for r in old:
            shutil.rmtree(paths.runs_dir(project) / r, ignore_errors=True)
    return old
