"""`verify`: vazifa spec'idagi har AC uchun qabul ssenariysi + (ixtiyoriy) loyihaning sozlangan turlari — bitta yugurish.

Ssenariylar repo'dan tashqarida: sukut bo'yicha ~/.config/sinovchi/projects/<loyiha>/scenarios/<spec>/.
"""
import re
import time
from pathlib import Path

from . import paths, replay, results
from . import run as runner
from .config import Config
from .drivers import accept
from .redact import redact
from .scenario import ScenarioError, load_dir, spec_acs

KIND = "acceptance"


def spec_id(spec_file: Path) -> str:
    m = re.match(r"^(\d{4})", Path(spec_file).name)
    return m.group(1) if m else Path(spec_file).stem


def scenarios_dir(project: str, spec: str) -> Path:
    return paths.projects_dir() / project / "scenarios" / spec


def acceptance_suite(cfg: Config, spec_file: Path, scen_dir: Path, run_dir: Path, progress=None) -> results.Suite:
    suite = results.Suite(kind=KIND, repo="_all", cmd=f"(ichki: qabul ssenariylari {spec_id(spec_file)})")
    t0 = time.time()
    try:
        acs = spec_acs(spec_file)
    except OSError as e:
        suite.status, suite.message = "error", f"spec o'qilmadi: {e}"
        return suite
    try:
        scs = load_dir(scen_dir)
    except ScenarioError as e:
        suite.status, suite.message = "error", f"ssenariy xato: {e}"
        return suite
    if not acs:
        suite.status, suite.message = "error", f"spec'da qabul mezonlari (**AC1** …) topilmadi: {spec_file}"
        return suite
    by_ac = {}
    for sc in scs:
        by_ac.setdefault(sc.ac, []).append(sc)
    known = {a for a, _ in acs}
    stray = sorted(set(by_ac) - known)
    media_dir = run_dir / "media" / KIND
    media_dir.mkdir(parents=True, exist_ok=True)
    for ac, text in acs:
        name = f"{ac} — {redact(text)[:150]}"
        items = by_ac.get(ac, [])
        if not items:
            suite.cases.append(results.Case(name=name, status="error",
                                            message=f"ssenariy yo'q ({scen_dir}/{ac}.toml) — AC tekshirilmadi"))
            continue
        case = results.Case(name=name, status="passed")
        msgs = []
        c0 = time.time()
        for n, sc in enumerate(items, 1):
            if progress:
                progress(f"  {ac}: {sc.title or sc.file} ({sc.type})")
            out = accept.run_http(sc, cfg) if sc.type == "http" else accept.run_web(sc, cfg, media_dir, run_dir)
            tag = ac if len(items) == 1 else f"{ac}-{n}"
            page = media_dir / f"{tag}.html"
            page.write_text(replay.page(ac, text, sc.title, sc.type, out.status, out.message, out.events, out.media,
                                        media_dir, run_dir), encoding="utf-8")
            case.media += [str(page.relative_to(run_dir))] + out.media
            if out.status != "passed":
                msgs.append((f"[{sc.file}] " if len(items) > 1 else "") + out.message)
                if case.status == "passed" or out.status == "failed":
                    case.status = out.status
        case.duration = time.time() - c0
        case.message = redact("\n".join(msgs))[:results.MSG_LIMIT]
        suite.cases.append(case)
    suite.duration = time.time() - t0
    suite.status = results.suite_status(suite.cases)
    ok = sum(1 for c in suite.cases if c.status == "passed")
    suite.message = f"AC: {ok}/{len(acs)} o'tdi" + (f"; spec'da yo'q AC uchun ssenariy: {', '.join(stray)}" if stray else "")
    return suite


def verify(cfg: Config, spec_file: Path, scen_dir: Path | None = None, regression=True, progress=None,
           baseline=None) -> tuple:
    """(Run, run_dir, data)."""
    spec_file = Path(spec_file)
    scen_dir = Path(scen_dir) if scen_dir else scenarios_dir(cfg.name, spec_id(spec_file))

    def extra(run_dir, prog):
        if prog:
            prog(f"→ {KIND} ({spec_id(spec_file)})")
        s = acceptance_suite(cfg, spec_file, scen_dir, run_dir, prog)
        if prog:
            prog(f"  {KIND}: {s.status} — {s.message}")
        return [s]

    return runner.run(cfg, progress=progress, baseline=baseline, extra=extra, only_extra=not regression)


def init_scenarios(spec_file: Path, scen_dir: Path, kind="http") -> list:
    """Ssenariysi yo'q har AC uchun qoralama fayl; yaratilganlar ro'yxati."""
    from .scenario import skeleton
    scen_dir.mkdir(parents=True, exist_ok=True)
    have = {sc.ac for sc in load_dir(scen_dir)}
    made = []
    for ac, text in spec_acs(spec_file):
        f = scen_dir / f"{ac}.toml"
        if ac in have or f.exists():
            continue
        f.write_text(skeleton(ac, text, kind), encoding="utf-8")
        made.append(f)
    return made
