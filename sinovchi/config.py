"""Loyiha konfiguratsiyasi (TOML): o'qish, tekshirish va yozish.

Fayl sukut bo'yicha ~/.config/sinovchi/projects/<nom>.toml da turadi — tekshirilayotgan repo'ga hech narsa yozilmaydi.
"""
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import paths
from .kinds import KINDS

NAME_RX = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
REPO_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
STACKS = ("gradle", "maven", "flutter", "web", "other")
PARSERS = ("junit", "exit")

DEFAULT_HOSTS = ["localhost", "127.0.0.1", "::1"]


class ConfigError(Exception):
    pass


@dataclass
class Repo:
    name: str
    path: Path
    stack: str = "other"


@dataclass
class KindConf:
    id: str
    repo: str
    cmd: list
    reports: list = field(default_factory=list)
    parser: str = "junit"
    timeout: int = 1800
    enabled: bool = True
    env: dict = field(default_factory=dict)


@dataclass
class Config:
    name: str
    repos: dict
    kinds: dict
    keep_runs: int = 50
    keep_reports: int = 10
    allowed_hosts: list = field(default_factory=lambda: list(DEFAULT_HOSTS))
    source: Path | None = None


def _check_keys(where, data, allowed):
    extra = sorted(set(data) - set(allowed))
    if extra:
        raise ConfigError(f"{where}: noma'lum kalit(lar): {', '.join(extra)}")


def _str_list(where, v):
    if not isinstance(v, list) or not all(isinstance(x, str) and x for x in v):
        raise ConfigError(f"{where}: bo'sh bo'lmagan matnlar ro'yxati bo'lishi kerak")
    return list(v)


def _int(where, v, lo=1):
    if not isinstance(v, int) or isinstance(v, bool) or v < lo:
        raise ConfigError(f"{where}: {lo} yoki undan katta butun son bo'lishi kerak")
    return v


def parse(data: dict, source: Path | None = None) -> Config:
    _check_keys("ildiz", data, ("project", "repos", "kinds", "retention", "safety"))
    proj = data.get("project")
    if not isinstance(proj, dict):
        raise ConfigError("[project] bo'limi yo'q")
    _check_keys("[project]", proj, ("name",))
    name = proj.get("name")
    if not isinstance(name, str) or not NAME_RX.match(name):
        raise ConfigError("project.name: kichik lotin harflari, raqam va '-' (1–40 belgi)")

    repos = {}
    for rname, r in (data.get("repos") or {}).items():
        where = f"[repos.{rname}]"
        if not REPO_RX.match(rname):
            raise ConfigError(f"{where}: nom faqat harf, raqam, '_' va '-'")
        if not isinstance(r, dict):
            raise ConfigError(f"{where}: jadval bo'lishi kerak")
        _check_keys(where, r, ("path", "stack"))
        if not isinstance(r.get("path"), str) or not r["path"]:
            raise ConfigError(f"{where}: path majburiy")
        stack = r.get("stack", "other")
        if stack not in STACKS:
            raise ConfigError(f"{where}: stack — {', '.join(STACKS)} dan biri")
        repos[rname] = Repo(rname, Path(r["path"]).expanduser(), stack)

    kinds = {}
    for kid, k in (data.get("kinds") or {}).items():
        where = f'[kinds."{kid}"]'
        if kid not in KINDS:
            raise ConfigError(f"{where}: noma'lum test turi (ro'yxat: sinovchi kinds)")
        if not isinstance(k, dict):
            raise ConfigError(f"{where}: jadval bo'lishi kerak")
        _check_keys(where, k, ("repo", "cmd", "reports", "parser", "timeout", "enabled", "env"))
        repo = k.get("repo")
        if repo not in repos:
            raise ConfigError(f"{where}: repo '{repo}' [repos] da yo'q")
        cmd = _str_list(f"{where} cmd", k.get("cmd"))
        if not cmd:
            raise ConfigError(f"{where}: cmd bo'sh")
        reports = _str_list(f"{where} reports", k.get("reports", []))
        parser = k.get("parser", "junit" if reports else "exit")
        if parser not in PARSERS:
            raise ConfigError(f"{where}: parser — {', '.join(PARSERS)} dan biri")
        if parser == "junit" and not reports:
            raise ConfigError(f"{where}: parser = junit uchun reports kerak")
        env = k.get("env", {})
        if not isinstance(env, dict) or not all(isinstance(a, str) and isinstance(b, str) for a, b in env.items()):
            raise ConfigError(f"{where}: env — matn → matn jadvali")
        enabled = k.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ConfigError(f"{where}: enabled — true/false")
        kinds[kid] = KindConf(kid, repo, cmd, reports, parser, _int(f"{where} timeout", k.get("timeout", 1800)),
                              enabled, dict(env))

    ret = data.get("retention") or {}
    _check_keys("[retention]", ret, ("keep_runs", "keep_reports"))
    safety = data.get("safety") or {}
    _check_keys("[safety]", safety, ("allowed_hosts",))
    hosts = _str_list("[safety] allowed_hosts", safety.get("allowed_hosts", DEFAULT_HOSTS))
    return Config(name, repos, kinds,
                  _int("[retention] keep_runs", ret.get("keep_runs", 50)),
                  _int("[retention] keep_reports", ret.get("keep_reports", 10)),
                  hosts, source)


def load(path: Path) -> Config:
    path = Path(path).expanduser()
    if not path.is_file():
        raise ConfigError(f"konfiguratsiya topilmadi: {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: TOML xatosi: {e}") from None
    return parse(data, path)


def resolve(config: str | None = None, project: str | None = None) -> Config:
    """-c fayl, -p loyiha nomi yoki (yagona bo'lsa) yagona loyiha konfiguratsiyasi."""
    if config:
        return load(Path(config))
    if project:
        return load(paths.project_config(project))
    found = sorted(paths.projects_dir().glob("*.toml")) if paths.projects_dir().is_dir() else []
    if len(found) == 1:
        return load(found[0])
    if not found:
        raise ConfigError("loyiha konfiguratsiyasi yo'q — avval: sinovchi init <repo yo'li>")
    raise ConfigError("bir nechta loyiha bor — -p <nom> bilan tanlang: " + ", ".join(p.stem for p in found))


# --- yozish (oddiy TOML: matn, son, bool, matnlar ro'yxati, matn jadvali) ---

def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _v(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return _q(v)
    if isinstance(v, list):
        return "[" + ", ".join(_v(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{_q(a)} = {_v(b)}" for a, b in v.items()) + " }"
    raise TypeError(type(v))


def dumps(data: dict) -> str:
    out = []
    for section, body in data.items():
        if section in ("repos", "kinds"):
            for name, tbl in body.items():
                key = name if REPO_RX.match(name) and "." not in name else _q(name)
                out.append(f"[{section}.{key}]")
                out += [f"{k} = {_v(v)}" for k, v in tbl.items()]
                out.append("")
        else:
            out.append(f"[{section}]")
            out += [f"{k} = {_v(v)}" for k, v in body.items()]
            out.append("")
    return "\n".join(out)
