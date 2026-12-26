"""Run: konfiguratsiyadagi turlarni bajaradi, natijani yagona modelga yig'adi va saqlaydi.

Repo'lar parallel, bitta repo ichida turlar ketma-ket (bir xil build papkasi uchun).
Natija: ~/.local/share/sinovchi/runs/<loyiha>/<run_id>/ (results.json, logs/, junit/).
"""
import hashlib
import os
import re
import shlex
import shutil
import signal
import sys
import subprocess
import tempfile
import threading
import time
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import baseline as baseline_mod
from . import atlas, remember, study
from . import config, dismiss, gitguard, paths, plugins, results, standards
from .config import Config, KindConf
from .drivers import flutter, node, static, xcode
from .redact import redact

LATE = {"flaky", "coverage", "mutation"}      # testlarni o'zi qayta yuritadi: asosiy run bilan bir vaqtda bitta papkada yurmasin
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


_LIVE = set()                                              # hozir yurayotgan test jarayonlari (har biri o'z guruhida)
_GATE = threading.Lock()
_STOP = threading.Event()
GRACE = 5                                                  # ilova va server 8 soniyadan keyin majburan o'chiradi: undan oldin tugasin


def _kill(procs) -> None:
    """Jarayon guruhlarini to'xtatadi: avval SIGTERM, GRACE soniyada tugamasa SIGKILL."""
    end = time.monotonic() + GRACE
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for p in procs:
            try:
                os.killpg(p.pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
        while sig == signal.SIGTERM and any(p.poll() is None for p in procs) and time.monotonic() < end:
            time.sleep(0.05)


def stop() -> None:
    """Run to'xtatildi: yurayotgan testlar o'chadi, yangisi boshlanmaydi."""
    with _GATE:
        _STOP.set()
        live = list(_LIVE)
    _kill(live)


def _exec(k: KindConf, cwd: Path, log: Path):
    """(exit_code | None, xabar)."""
    env = {**os.environ, **k.env}
    with open(log, "wb") as fh:
        with _GATE:
            if _STOP.is_set():
                raise KeyboardInterrupt
            try:
                proc = subprocess.Popen([*k.wrap, *k.cmd], cwd=cwd, env=env, stdout=fh, stderr=subprocess.STDOUT,
                                        stdin=subprocess.DEVNULL, start_new_session=True)
            except FileNotFoundError:
                return None, f"buyruq topilmadi: {k.cmd[0]}"
            except PermissionError:
                return None, f"buyruqni ishga tushirib bo'lmadi (ruxsat yo'q): {k.cmd[0]}"
            _LIVE.add(proc)
        try:
            return proc.wait(timeout=k.timeout), ""
        except subprocess.TimeoutExpired:
            _kill([proc])
            proc.wait()
            return None, f"vaqt tugadi ({k.timeout} s)"
        except BaseException:                              # asosiy oqimda yurayotgan testga signal keldi
            _kill([proc])
            raise
        finally:
            _LIVE.discard(proc)


OUT = "{out}"                                              # buyruq va reports da: repo'dan tashqaridagi vaqtinchalik papka
VITEST = "vitest.json"


def _fresh_reports(repo: Path, patterns, since: float, place: Path | None = None) -> list:
    """Shu run'da yozilgan hisobot fayllari (eskilari hisobga olinmaydi)."""
    out, seen = [], set()
    for pat in patterns:
        inside = pat.removeprefix(OUT + "/")
        for p in sorted((place if inside != pat and place else repo).glob(inside)):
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


def valid_cases(cases, who: str) -> list:
    """Plagin qaytargan Case'lar: noto'g'ri turdagi qiymat — ValueError (results.json sxemasi buzilmasin)."""
    cases = list(cases or [])
    for c in cases:
        if not isinstance(c, results.Case) or c.status not in results.STATUSES or not c.name:
            raise ValueError(f"{who}: Case emas yoki holati noto'g'ri — {c!r:.120}")
    return cases


def run_builtin(cfg: Config, k: KindConf, cache: dict, run_dir: Path | None = None) -> results.Suite:
    """Ichki tekshiruv (driver) — plagin reyestridagi check funksiyasi."""
    suite = results.Suite(kind=k.kind, repo=k.repo or "_all", cmd=f"(ichki: {k.driver})")
    t0 = time.time()
    found = plugins.registry().checks().get(k.driver)
    if found is None:
        suite.status, suite.message = "error", f"check «{k.driver}» topilmadi (plagin yuklanmadimi? sinovchi plugins check)"
        return suite
    pl, spec = found
    ctx = plugins.CheckContext(
        kind=k.kind, id=k.id, repo=k.repo, repo_path=cfg.repos[k.repo].path if k.repo in cfg.repos else None,
        options=dict(k.options), fail_on=k.fail_on, project=cfg.name, cache=cache, config=cfg,
        repos={n: r.path for n, r in cfg.repos.items()}, run_dir=run_dir,
        targets={n: {"kind": t.kind, "location": t.location} for n, t in cfg.targets.items()})
    try:
        out = plugins.function(pl, spec["function"])(ctx)
        if isinstance(out, dict):
            cases, msg, status = out.get("cases"), out.get("message", ""), out.get("status")
            suite.repo = out.get("repo", suite.repo)
        else:
            (cases, msg), status = out, None
        suite.cases = valid_cases(cases, f"check {k.driver}")
        suite.covers = [str(x) for x in ctx.covers]
        if status is not None and status not in results.STATUSES:
            raise ValueError(f"check {k.driver}: holat noto'g'ri — {status!r}")
    except Exception as e:  # noqa: BLE001 — check plagin kodi
        suite.cases, suite.covers, status, msg = [], [], "error", f"check {k.driver}: {type(e).__name__}: {e}"
    suite.duration = time.time() - t0
    suite.message = redact(str(msg or ""))
    suite.status = status or (results.suite_status(suite.cases) if suite.cases else "not_applicable")
    return suite


def _sig(k: KindConf) -> str:
    return hashlib.sha256(repr((k.cmd, k.parser, sorted(k.env.items()), sorted((str(a), str(b)) for a, b in k.options.items()))).encode()).hexdigest()[:16]


def _langs(k: KindConf) -> set:
    """Buyruqqa test fayllari ro'yxatini berish mumkin bo'lgan vositalar."""
    if k.parser == "flutter":
        return atlas.DART
    if k.parser == "pytest" and any(Path(c).name == "pytest" for c in k.cmd):
        return atlas.PY
    if k.parser == "unittest" and _discover(k.cmd):
        return atlas.PY
    if k.parser == "jest-json" and {"jest", "vitest"} & {Path(c).name for c in k.cmd}:
        return atlas.JS
    return set()


def _discover(cmd: list) -> tuple | None:
    """`python -m unittest discover [-s papka] [-p naqsh] [-v …]` → (buyruq boshi, papka, bayroqlar, naqsh). Boshqa sozlama bo'lsa — None."""
    if cmd[1:4] != ["-m", "unittest", "discover"]:
        return None
    start, flags, pattern, rest = ".", [], "test*.py", list(cmd[4:])
    while rest:
        x = rest.pop(0)
        if x in ("-s", "--start-directory") and rest:
            start = rest.pop(0)
        elif x in ("-p", "--pattern") and rest:
            pattern = rest.pop(0)
        elif x in ("-v", "-q", "-f", "-b", "--verbose", "--quiet", "--failfast", "--buffer"):
            flags.append(x)
        else:
            return None
    return cmd[:3], Path(start).as_posix(), flags, pattern


def _modules(repo: Path, start: str, pattern: str = "test*.py") -> dict:
    """{fayl: modul} — `discover` topadigan test fayllari (ichki papka faqat paket bo'lsa)."""
    top, out = repo / start, {}
    for f in sorted(top.rglob(pattern)):
        up = f.relative_to(top).parts[:-1]
        if all((top.joinpath(*up[:i + 1]) / "__init__.py").is_file() for i in range(len(up))):
            out[f.relative_to(repo).as_posix()] = ".".join([*up, f.stem])
    return out


def _runnable(r: str, langs: set) -> bool:
    n = Path(r).name
    if langs is atlas.DART:
        return n.endswith("_test.dart")
    if langs is atlas.PY:
        return n.startswith("test_") or n.endswith("_test.py")
    return bool(re.search(r"\.(?:test|spec)\.\w+$", n)) or "__tests__" in Path(r).parts


def narrow(cfg: Config, k: KindConf, maps: dict) -> tuple:
    """(test fayllari | None — to'liq, izoh). Asos — shu turning oxirgi TO'LIQ run'i: o'zgarishlar yig'ilib boradi, oldin yiqilgani qayta yuradi."""
    langs = _langs(k)
    if not langs:
        return None, "bu vosita bilan testlarni tanlab bo'lmaydi"
    last = (remember.read(cfg.name).get("full") or {}).get(k.id)
    was = remember.base(cfg.name, last["run"]) if last else None
    if not was:
        return None, "hali to'liq yurmagan"
    if last["sig"] != _sig(k):
        return None, "buyruq yoki sozlamasi o'zgargan"
    path = cfg.repos[k.repo].path
    root = next((p for p in maps if path == p or path.is_relative_to(p)), None)
    if root is None or str(root) not in was:
        return None, "manba xaritasi yo'q"
    new, old = maps[root]["files"], was[str(root)]
    diff = [r for r in set(new) | set(old) if (new.get(r) or {}).get("h") != (old.get(r) or {}).get("h")]
    tests, why = atlas.pick(new, old, sorted(diff), langs)
    if tests is None:
        return None, why
    pre = "" if path == root else path.relative_to(root).as_posix() + "/"
    own = sorted(r[len(pre):] for r in new if r.startswith(pre) and _runnable(r, langs))
    if k.parser == "flutter":
        own = flutter.select_files(path, k.options.get("select", flutter.DEFAULT_SELECT.get(k.kind, "all")), k.options.get("test_dir", "test"))
    elif k.parser == "unittest":
        own = list(_modules(path, *_discover(k.cmd)[1::2]))
    failed = set(last["failed"])
    if not failed <= set(own):
        return None, "oldin yiqilgan testning fayli aniqlanmadi"
    if langs is atlas.JS and any(re.search(r"[^\w./-]", r) for r in own):
        return None, "test fayli nomida maxsus belgi bor"
    want = {r[len(pre):] for r in tests if r.startswith(pre)} | failed
    files = [r for r in own if r in want]
    return files, f"qisman: {len(files)}/{len(own)} test fayli — {last['run']} dan beri o'zgargan {len(diff)} fayl va oldin yiqilganlar bo'yicha (importlar asosida)"


def _full_record(k: KindConf, s: results.Suite, repo: Path) -> dict:
    out = set()
    mods = _modules(repo, *_discover(k.cmd)[1::2]) if k.parser == "unittest" else {}
    for c in s.cases:
        if c.status in ("failed", "error", "flaky") and mods:
            out.add(next((f for f, m in mods.items() if c.classname == m or c.classname.startswith(m + ".")), c.classname or c.name))
        elif c.status in ("failed", "error", "flaky"):
            f = Path(c.classname.split("::")[0])
            out.add(f.relative_to(repo).as_posix() if f.is_absolute() and f.is_relative_to(repo) else f.as_posix())
    return {"sig": _sig(k), "failed": sorted(out)}


def _attempt(cfg: Config, k: KindConf, run_dir: Path, before, files=None, tag="") -> results.Suite:
    """Buyruq `{out}` so'rasa, unga vaqtinchalik papka beriladi: hisobot va build repo'da iz qoldirmaydi, run'dan keyin o'chadi."""
    if k.parser == "jest-json" and any(Path(c).name == "vitest" for c in k.cmd) and not any(c.startswith("--outputFile") for c in k.cmd):
        k = replace(k, cmd=[*k.cmd, f"--outputFile={OUT}/{VITEST}"])         # Vitest 5 natijani terminalga emas, repo ichiga yozadi
    if not any(OUT in c for c in k.cmd):
        return _once(cfg, k, run_dir, before, files, tag)
    with tempfile.TemporaryDirectory(prefix="sinovchi-out-", ignore_cleanup_errors=True) as d:
        place = Path(d).resolve()
        return _once(cfg, replace(k, cmd=[c.replace(OUT, str(place)) for c in k.cmd]), run_dir, before, files, tag, place)


def _last_line(log: Path) -> str:
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    lines = [x.strip() for x in re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text).splitlines() if x.strip()]
    built = next((x for x in lines if re.search(r":\d+: (?:fatal )?error:", x)), "")      # kompilyator: oxirgi satr emas, birinchi xato muhim
    return (built or lines[-1])[:200] if lines else ""


def _once(cfg: Config, k: KindConf, run_dir: Path, before, files=None, tag="", place=None) -> results.Suite:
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
    if place:                                              # ko'rsatiladigan buyruq har run'da bir xil va qo'lda yuritsa bo'ladi
        suite.cmd = suite.cmd.replace(str(place), "/tmp/sinovchi-out")
    logs = run_dir / "logs"
    logs.mkdir(exist_ok=True)
    log = logs / f"{fid}.log"
    suite.log = str(log.relative_to(run_dir))

    t0 = time.time()
    code, err = _exec(k, repo.path, log)
    suite.duration = time.time() - t0
    suite.exit_code = code
    if place and (place / VITEST).is_file():
        with log.open("a", encoding="utf-8") as fh:
            fh.write("\n" + (place / VITEST).read_text(encoding="utf-8", errors="replace") + "\n")
    # natija asl matndan o'qiladi, keyin yashiriladi: niqob JSON ichidagi vaqt belgisini karta raqami deb olib, uni buzib qo'yardi
    text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    _redact_file(log)

    cases, problems, findings, static_msg = [], [], [], ""
    pl, spec = config.parsers().get(k.parser, (None, {"source": "core"}))
    produces = spec.get("produces", "")
    if k.parser == "flutter":
        moved = flutter.collect_failures(repo.path, test_dir, set(before or {}), t0,
                                         run_dir / "media" / fid)
        cases = flutter.parse_machine(text, repo.path)
        for c in cases:
            if c.status in ("failed", "error"):
                cdir = str(Path(c.classname).parent) if c.classname else ""
                c.media = [str(f.relative_to(run_dir)) for d, f in moved if cdir == d or cdir.startswith(d + "/")]
        if moved:
            problems.append(f"golden farq rasmlari: {len(moved)} ta (repo'dan natija papkasiga ko'chirildi)")
    elif spec["source"] == "log":
        try:
            out = plugins.function(pl, spec["function"])(text, repo.path)
        except Exception as e:  # noqa: BLE001 — parser plagin kodi
            out = None
            problems.append(redact(f"parser {k.parser}: {type(e).__name__}: {e}"))
        if produces == "tests":
            try:
                cases = valid_cases(out, f"parser {k.parser}")
            except ValueError as e:
                problems.append(str(e))
        elif out is not None:
            cases, static_msg = static.to_cases(out, k.fail_on)
    elif k.parser == "dart-analyze":
        findings = flutter.parse_analyze(text, repo.path)
        if findings or code == 0:
            cases, static_msg = static.to_cases(findings, k.fail_on)
    elif spec["source"] == "report":
        dest = run_dir / "reports" / fid
        parsed_any = False
        for i, rp in enumerate(_fresh_reports(repo.path, k.reports, t0, place)):
            try:
                got = plugins.function(pl, spec["function"])(rp, repo.path)
                if produces == "tests":
                    cases += valid_cases(got, f"parser {k.parser}")
                else:
                    findings += got
                parsed_any = True
            except Exception as e:  # noqa: BLE001 — hisobot buzuq yoki parser plagin kodi xato
                problems.append(f"{rp.name}: {e}")
                continue
            dest.mkdir(parents=True, exist_ok=True)
            out = dest / f"{i:03d}-{rp.name}"
            shutil.copyfile(rp, out)
            _redact_file(out)
            suite.reports.append(str(out.relative_to(run_dir)))
        if spec.get("post") and cases:
            try:
                plugins.function(pl, spec["post"])(cases, text, repo.path)
            except Exception as e:  # noqa: BLE001
                problems.append(f"parser {k.parser} (post): {type(e).__name__}: {e}")
        if produces == "findings" and parsed_any:
            cases, static_msg = static.to_cases(findings, k.fail_on)
    env = [c.name for c in cases if c.classname == xcode.ENV and k.parser == "xcodebuild"]
    if env:                                              # kompyuter sozlamasi: yiqilgan test emas, bajarilmagan tekshiruv
        cases = [c for c in cases if c.classname != xcode.ENV]
        problems += [redact(x) for x in env]
    if k.parser == "flutter" or spec["source"] == "log" or spec.get("post"):
        for c in cases:
            c.name, c.classname, c.message = redact(c.name), redact(c.classname), redact(c.message)
    suite.cases = cases

    if err:
        suite.status, suite.message = "error", err
    elif k.parser == "exit":
        st = "passed" if code == 0 else "failed"
        suite.cases = [results.Case(name=suite.cmd or k.id, status=st, duration=suite.duration,
                                    message="" if code == 0 else f"chiqish kodi {code} (log: {suite.log})")]
        suite.status = st
    elif env and not cases:
        suite.status, suite.message = "error", "; ".join(problems)
    elif not cases:
        suite.status = "error"
        what = f"hisobot topilmadi ({', '.join(k.reports).replace(OUT + '/', '')})" if k.reports else f"natija logdan o'qilmadi (log: {suite.log})"
        said = _last_line(log) if code else ""             # sabab odatda oxirgi satrda: «bundler: command not found»
        suite.message = f"{what}; chiqish kodi {code}" + (f"; sababi: {said}" if said else "") + (f"; {'; '.join(problems)}" if problems else "")
    elif k.parser == "dart-analyze" or produces == "findings":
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


_PHONE = threading.Lock()                                # simulyator navbat bilan: parallel yurishlar bittasini talashmasin


def run_kind(cfg: Config, k: KindConf, run_dir: Path, ctx_cache=None, only=None) -> results.Suite:
    if k.driver != "command" or not any(xcode.SIMULATOR in c for c in k.cmd) or not cfg.repos[k.repo].path.is_dir():
        return _run_kind(cfg, k, run_dir, ctx_cache, only)
    with _PHONE:
        udid, why = xcode.simulator()
        if why:
            return results.Suite(kind=k.kind, repo=k.repo, cmd=redact(shlex.join(k.cmd)), status="error", message=why)
        try:
            return _run_kind(cfg, replace(k, cmd=[c.replace(xcode.SIMULATOR, udid) for c in k.cmd]), run_dir, ctx_cache, only)
        finally:
            xcode.close(udid)


def _run_kind(cfg: Config, k: KindConf, run_dir: Path, ctx_cache=None, only=None) -> results.Suite:
    if k.driver != "command":
        return run_builtin(cfg, k, ctx_cache if ctx_cache is not None else {}, run_dir)
    repo = cfg.repos[k.repo]
    suite = results.Suite(kind=k.kind, repo=k.repo, cmd=redact(shlex.join(k.cmd)))
    if "node_modules" in k.requires and not node.has_modules(repo.path):
        suite.status = "error"
        suite.message = ("bog'liqliklar o'rnatilmagan (node_modules yo'q) — avval npm ci / pnpm install / yarn install; "
                         "Sinovçi o'zi o'rnatmaydi")
        return suite
    if "vendor" in k.requires and not (repo.path / "vendor").is_dir():
        suite.status, suite.message = "error", "bog'liqliklar o'rnatilmagan (vendor yo'q) — avval composer install; Sinovçi o'zi o'rnatmaydi"
        return suite
    if "docker" in k.requires:
        ok, why = docker_ok()
        if not ok:
            suite.status, suite.message = "error", f"{why} — integratsion testlar (Testcontainers) uchun kerak"
            return suite
    if not repo.path.is_dir():
        suite.status, suite.message = "error", f"repo papkasi topilmadi: {repo.path}"
        return suite
    files = list(only) if only is not None else None
    if files and k.parser == "unittest":                 # discover ro'yxat olmaydi: modullar nomi bilan, papkasi import yo'lida
        head, start, flags, pattern = _discover(k.cmd)
        mods, old = _modules(repo.path, start, pattern), k.env.get("PYTHONPATH", os.environ.get("PYTHONPATH", ""))
        k = replace(k, cmd=[*head, *flags, *(mods[f] for f in files)], env={**k.env, "PYTHONPATH": os.pathsep.join(filter(None, [str(repo.path / start), old]))})
        files = None
    if k.parser == "flutter":
        test_dir = k.options.get("test_dir", "test")
        select = k.options.get("select", flutter.DEFAULT_SELECT.get(k.kind, "all"))
        files = flutter.select_files(repo.path, select, test_dir)
        if only is not None:
            files = [f for f in files if f in set(only)]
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
        if kinds and not {k.id, k.kind, f"={k.id}"} & set(kinds):
            continue
        if repos and k.repo not in repos:
            continue
        if not k.enabled and not kinds:
            continue
        out.append(k)
    return out


def gaps(cfg: Config) -> list:
    """Repo stack'iga ko'ra kutilgan, lekin konfiguratsiyada yo'q (yoki o'chirilgan) MVP turlari."""
    have = {k.kind for k in cfg.kinds.values() if k.enabled}
    phone = {k.repo for k in cfg.kinds.values() if k.enabled and k.kind == "mob.unit"}      # faqat iOS paketi: testi mobil
    want = []
    for r in cfg.repos.values():
        for kid in plugins.registry().expected().get(r.stack, ()):
            if kid not in have and kid not in want and not (kid == "be.unit" and r.name in phone):
                want.append(kid)
    return want


def run(cfg: Config, kinds=None, repos=None, progress=None, baseline=None, extra=None, only_extra=False, changed=False, commit=None) -> tuple:
    """(Run, run_dir, results dict). extra(run_dir, progress) → [Suite] — oldin yuritiladi (qabul ssenariylari);
    only_extra — sozlangan turlarsiz, faqat extra; changed — faqat o'zgarish ta'sir qilgan test fayllari (aniqlab bo'lmasa — to'liq)."""
    chosen = [] if only_extra else select(cfg, kinds, repos)
    rid, run_dir = new_run_dir(cfg.name)
    run = results.Run(project=cfg.name, run_id=rid, started=_now_iso(), commit=commit)
    t0 = time.time()
    _STOP.clear()
    first = list(extra(run_dir, progress)) if extra else []
    from . import targets as tg
    used = {k.repo for k in chosen if k.repo in cfg.repos}
    if any(not k.repo and k.driver != "audit" for k in chosen):     # barcha manbalarni o'qiydigan tekshiruvlar
        used = set(cfg.repos)
    # monorepo: ichki loyiha yo'li git/arxiv ildizi ichida bo'lsa — ildiz manbasi ham qayta olinadi
    roots = {r.name for r in cfg.repos.values() if r.origin_kind
             and any(cfg.repos[u].path.is_relative_to(r.path) for u in used)}
    for rname in sorted(used | roots):
        err = tg.ensure(cfg.repos[rname], cfg.name)
        if err and progress:
            progress(f"⚠️ {rname}: manba olinmadi — {err}")
    maps = {} if only_extra else study.look(cfg)         # testlardan oldingi holat
    full, partial = {}, []
    groups, late = {}, [k for k in chosen if k.driver in LATE]
    for k in chosen:
        if k.driver not in LATE:
            groups.setdefault(k.repo, []).append(k)

    ctx_cache = {}

    def do_repo(items):
        out = []
        for k in items:
            if progress:
                progress(f"→ {k.id} ({k.repo or 'hammasi'})")
            only, note = narrow(cfg, k, maps) if changed and k.driver == "command" else (None, "")
            if progress and note:
                progress(f"  {k.id}: {note if only is not None else 'to‘liq yuradi — ' + note}")
            if only == []:
                s = results.Suite(kind=k.kind, repo=k.repo, cmd=redact(shlex.join(k.cmd)), status="not_applicable")
            else:
                s = run_kind(cfg, k, run_dir, ctx_cache, only)
            if only is not None:
                partial.append(k.id)
                s.message = "; ".join(filter(None, [note, s.message]))
            elif _langs(k) and s.status not in ("error", "not_applicable") and k.repo in cfg.repos:
                full[k.id] = _full_record(k, s, cfg.repos[k.repo].path)
            if progress:
                progress(f"  {k.id} ({k.repo or 'hammasi'}): {dismiss.status(cfg.name, s)}")
            out.append(s)
        return out

    if groups:
        with ThreadPoolExecutor(max_workers=len(groups)) as ex:
            try:
                for suites in ex.map(do_repo, groups.values()):
                    run.suites += suites
            except BaseException:                          # aks holda `with` testlar o'zi tugashini kutib qoladi
                stop()
                raise
    run.suites += do_repo(late)
    order = {}
    for i, k in enumerate(chosen):
        order.setdefault(k.kind, i)
    run.suites.sort(key=lambda s: (order.get(s.kind, 0), s.repo))
    run.suites = first + run.suites
    run.gaps = gaps(cfg) if not kinds and not repos and not only_extra else []
    standards.annotate(run.suites)
    dismiss.apply(cfg.name, run.suites)
    if partial:
        (run_dir / baseline_mod.PARTIAL).write_text("\n".join(partial) + "\n", encoding="utf-8")
    run.regression, reg_suite = baseline_mod.regression(cfg.name, run.to_dict(), baseline)
    run.suites.append(reg_suite)
    run.duration = time.time() - t0
    run.finished = _now_iso()
    data = results.write(run, run_dir / "results.json")
    export(data, run_dir, progress)
    (paths.runs_dir(cfg.name) / "latest").write_text(rid + "\n", encoding="utf-8")
    if not only_extra:
        remember.keep_run(cfg, maps, rid, full)
        _leave(cfg, maps, data, run_dir)
    remember.keep_config(cfg)
    return run, run_dir, data


def _leave(cfg: Config, maps: dict, data: dict, run_dir: Path) -> None:
    """Oxirgi natija `.sinovchi` da ham tursin: yordamchi loyihani qayta o'qimay, nima yiqilganini bilsin."""
    bad = [(s, c) for s in data["suites"] if s["kind"] != "regression" for c in s["cases"] if c["status"] in ("failed", "error")]
    s = data["summary"]
    L = [f"# Oxirgi tekshiruv: {data['status']}", "", f"- run: {data['run_id']}, {data['finished']}",
         f"- jami {s['cases']}, o'tdi {s['passed']}, yiqildi {s['failed']}, xato {s['error']}, beqaror {s['flaky']}, o'tkazildi {s['skipped']}",
         f"- to'liq topshiriq: {run_dir / 'fix.md'}"]
    # run raqami niqoblanmaydi: 14 xonali son ba'zan karta raqamiga o'xshab qoladi
    L += [f"- {x['kind']}: {x['message']}" for x in data["suites"] if x.get("message", "").startswith("qisman:")]
    L += ["", "## Yiqilganlar"] * bool(bad) + [redact(f"- {x['kind']} · {(c.get('classname') or '') + ' › ' if c.get('classname') else ''}{c['name']}") for x, c in bad[:60]]
    text = "\n".join(L) + "\n"
    for root, m in maps.items():
        try:
            d = atlas.place(root) if atlas.load(root) is not None else atlas.save(root, m)
            (d / "last-run.md").write_text(text, encoding="utf-8")
        except OSError:
            continue
    remember.target_maps(cfg, "", {"id": data["run_id"], "status": data["status"], "summary": s, "failed": [redact(c["name"]) for _, c in bad[:60]]})


def export(data: dict, run_dir: Path, progress=None) -> list:
    """Exporter plaginlari (report.md/html va tashqilari). Xato run'ni buzmaydi — ogohlantirish. → xatolar."""
    errors = []
    for pl, name, spec in plugins.registry().exporters():
        try:
            plugins.function(pl, spec["function"])(data, run_dir)
        except Exception as e:  # noqa: BLE001 — exporter plagin kodi
            msg = f"⚠️ exporter {name}: {type(e).__name__}: {redact(str(e))}"
            errors.append(msg)
            (progress or (lambda m: print(m, file=sys.stderr)))(msg)
    return errors


def list_runs(project: str) -> list:
    base = paths.runs_dir(project)
    if not base.is_dir():
        return []
    return sorted(p.name for p in base.iterdir() if p.is_dir() and (p / "results.json").is_file())


def find_run(project: str, ref: str | None) -> Path:
    runs = list_runs(project)
    if not runs:
        raise FileNotFoundError(f"'{project}' uchun run yo'q")
    if ref in (None, "", "latest"):
        return paths.runs_dir(project) / runs[-1]
    if ref in runs:
        return paths.runs_dir(project) / ref
    raise FileNotFoundError(f"run topilmadi: {ref}")


def clean(project: str, keep: int, dry_run=False) -> list:
    """Eng yangi `keep` tadan tashqari run'larni o'chiradi; o'chiriladiganlar ro'yxati."""
    runs = list_runs(project)
    old = runs[:-keep] if keep > 0 else runs
    keep_id = baseline_mod.pinned(project)
    old = [r for r in old if r != keep_id]  # qadalgan baza o'chirilmaydi
    if not dry_run:
        for r in old:
            shutil.rmtree(paths.runs_dir(project) / r, ignore_errors=True)
    return old
