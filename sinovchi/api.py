"""Sinovçi'ning ochiq API'si — tashqi integratsiyalar (platforma adapterlari, GUI ilovalar) faqat shu modulni ishlatadi.

Ichki modullar (run, detect, config, report …) erkin qayta tuziladi; bu yerdagi nomlar va ularning ma'nosi
`API_VERSION` ichida barqaror. Ma'lumot shartnomasi — `results.json` (`schema/results.schema.json`).

`load_config()` qaytaradigan obyektdan integratsiya faqat `name`, `keep_reports` va `kinds`
(qiymatlarida `id`, `kind`, `repo`, `enabled`) maydonlarini o'qiydi.
"""
from pathlib import Path

from . import __version__ as VERSION
from . import config as _config
from . import detect as _detect
from . import paths as _paths
from . import report as _report
from . import results as _results
from . import run as _run
from . import scenario as _scenario
from . import verify as _verify
from .drivers.static import to_cases as _to_cases
from .kinds import title as kind_title
from .plugins import API_VERSION
from .redact import redact
from .results import Case
ConfigError = _config.ConfigError
ScenarioError = _scenario.ScenarioError
ACCEPTANCE_KIND = _verify.KIND
STATUS_WORD = dict(_report.WORD)
OK_STATUSES = ("passed", "flaky", "skipped", "not_applicable")   # yugurish «o'tdi» deb hisoblanadigan holatlar

__all__ = ["API_VERSION", "VERSION", "ConfigError", "ScenarioError", "ACCEPTANCE_KIND", "STATUS_WORD", "OK_STATUSES",
           "Case", "findings_to_cases", "kind_title", "redact", "config_path", "propose_config", "write_config", "load_config", "run", "verify",
           "find_run", "read_results", "verdict", "render_html", "scenarios_dir", "init_scenarios", "load_scenarios",
           "spec_acs"]


def findings_to_cases(findings: list, fail_on: str = "error") -> tuple:
    """Statik tahlil topilmalari [(daraja: error|warning|info, qoida, joy, xabar)] → (Case'lar, xulosa matni).
    Plagin parser'lari topilmalarni shu ko'rinishda qaytaradi."""
    return _to_cases(findings, fail_on)


def config_path(name: str) -> Path:
    """Loyiha konfiguratsiyasining sukut joyi (`~/.config/sinovchi/projects/<nom>.toml`)."""
    return _paths.project_config(name)


def propose_config(name: str, repos: dict) -> dict:
    """{repo kaliti: papka} → konfiguratsiya lug'ati. Kalitlar o'zgarmaydi (integratsiyaning o'z nomlari);
    repo'dagi barcha steklar olinadi, bir tur bir nechta repo'da bo'lsa — «tur:repo»."""
    data = {"project": {"name": name}, "repos": {}, "kinds": {}}
    for key, path in repos.items():
        d = _detect.detect(Path(path))
        data["repos"][key] = {"path": str(path), "stack": d["stack"]}
        _detect.add_kinds(data["kinds"], d, key)
    data["retention"] = {"keep_runs": 50, "keep_reports": 10}
    data["safety"] = {"allowed_hosts": list(_config.DEFAULT_HOSTS)}
    return data


def write_config(data: dict, target: Path, header: str = "") -> Path:
    """Tekshirib yozadi; noto'g'ri bo'lsa ConfigError (fayl yozilmaydi)."""
    import tomllib
    text = (f"# {header}\n" if header else "") + _config.dumps(data)
    _config.parse(tomllib.loads(text))
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def load_config(path: Path):
    return _config.load(Path(path))


def run(cfg, kinds=None, progress=None) -> tuple:
    """(run_dir, results lug'ati). `kinds` — tur ID'lari yoki «tur:nom» kalitlari."""
    _, run_dir, data = _run.run(cfg, kinds, None, progress=progress)
    return run_dir, data


def verify(cfg, spec_file: Path, scen_dir: Path | None = None, regression=True, progress=None) -> tuple:
    """Qabul ssenariylari (+ regressiya): (run_dir, results lug'ati)."""
    _, run_dir, data = _verify.verify(cfg, Path(spec_file), scen_dir, regression=regression, progress=progress)
    return run_dir, data


def find_run(project: str, ref: str | None = None) -> Path:
    """Yugurish papkasi: ID yoki None/«latest». Topilmasa FileNotFoundError."""
    return _run.find_run(project, ref)


def read_results(run_dir: Path) -> dict:
    return _results.read(Path(run_dir) / "results.json")


def verdict(data: dict) -> tuple:
    """(daraja: yes|no|warn, matn, sabablar) — «Chiqarish mumkinmi»."""
    return _report.verdict(data)


def render_html(data: dict) -> str:
    """O'zi yetarli (tashqi resurssiz) HTML hisobot."""
    return _report.html_page(data)


def scenarios_dir(project: str, spec: str) -> Path:
    return _verify.scenarios_dir(project, spec)


def init_scenarios(spec_file: Path, scen_dir: Path, kind: str = "http") -> list:
    return _verify.init_scenarios(Path(spec_file), Path(scen_dir), kind)


def load_scenarios(scen_dir: Path) -> list:
    """Ssenariylar (har birida `.ac`); xato bo'lsa ScenarioError."""
    return _scenario.load_dir(Path(scen_dir))


def spec_acs(spec_file: Path) -> list:
    """[(AC, matn)] — spec'dagi qabul mezonlari."""
    return _scenario.spec_acs(Path(spec_file))
