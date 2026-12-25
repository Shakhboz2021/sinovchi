"""Loyiha konfiguratsiyasi (TOML): o'qish, tekshirish va yozish.

Fayl sukut bo'yicha ~/.config/sinovchi/projects/<nom>.toml da turadi — tekshirilayotgan repo'ga hech narsa yozilmaydi.
"""
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import paths
from . import plugins
from .kinds import all_kinds, base

NAME_RX = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
REPO_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
# Steklar va parser'lar plaginlardan keladi (sinovchi.plugins): stacks(), parsers().
APP_TARGETS = ("apk", "aab", "ipa", "ios-app")
OPTION_KEYS = {"select": str, "test_dir": str, "arb_dir": str, "template": str, "allow_same": list, "exclude": list, "private": list, "mirrors": list,
               "allow": list, "deny": list, "min": int, "max": int, "minutes": int, "times": int}
SELECTS = ("unit", "widget", "golden", "all")
REQUIRES = ("docker", "node_modules", "vendor")
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "*")

DEFAULT_HOSTS = ["localhost", "127.0.0.1", "::1"]


class ConfigError(Exception):
    pass


def stacks() -> tuple:
    return tuple(plugins.registry().stack_names()) + ("other",)


def parsers() -> dict:
    """parser nomi → (plagin, tavsif)."""
    return plugins.registry().parsers()


HINT = " (tashqi plagin bo'lsa — `sinovchi plugins check`)"


@dataclass
class Repo:
    name: str
    path: Path
    stack: str = "other"
    origin: str = ""        # git URL yoki arxiv — Sinovçi o'zi klon qilgan/ochgan bo'lsa (`sinovchi fetch` yangilaydi)
    origin_kind: str = ""   # "" (lokal papka) | git | archive
    ref: str = ""           # git branch/tag


@dataclass
class TargetConf:
    """Manba kodi bo'lmagan sinov obyekti: ilova, binary, alohida fayl, Docker image."""
    name: str
    kind: str
    location: str


TARGET_KINDS = ("apk", "aab", "ipa", "ios-app", "binary", "file", "image")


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
    driver: str = "command"
    requires: list = field(default_factory=list)
    fail_on: str = "error"
    options: dict = field(default_factory=dict)
    rerun: bool = False
    wrap: list = field(default_factory=list)      # buyruq oldiga qo'yiladigan himoya (konfiguratsiyadan olinmaydi)
    kind: str = ""          # tur ID («be.unit:api» kaliti uchun — «be.unit»)

    def __post_init__(self):
        self.kind = self.kind or base(self.id)


@dataclass
class ApiConf:
    spec: str
    base_url: str
    user: str | None = None
    allow_writes: bool = False
    timeout: int = 10
    params: dict = field(default_factory=dict)
    headers: dict = field(default_factory=dict)


@dataclass
class User:
    name: str
    role: str
    token_env: str | None = None


@dataclass
class SecurityConf:
    users: dict = field(default_factory=dict)
    public: list = field(default_factory=list)
    matrix: dict = field(default_factory=dict)
    ownership: list = field(default_factory=list)
    rate_limit: list = field(default_factory=list)
    unauth_status: list = field(default_factory=lambda: [401])
    forbidden_status: list = field(default_factory=lambda: [403])
    idor_status: list = field(default_factory=lambda: [403, 404])
    invalid_status: list = field(default_factory=lambda: [400, 422])


@dataclass
class Config:
    name: str
    repos: dict
    kinds: dict
    keep_runs: int = 50
    keep_reports: int = 10
    allowed_hosts: list = field(default_factory=lambda: list(DEFAULT_HOSTS))
    source: Path | None = None
    api: ApiConf | None = None
    security: SecurityConf | None = None
    web: "WebConf | None" = None
    targets: dict = field(default_factory=dict)


@dataclass
class WebConf:
    base_url: str
    headless: bool = True
    timeout: int = 15          # bitta qadam uchun, soniya
    viewport: tuple = (1280, 720)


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
    _check_keys("ildiz", data, ("project", "repos", "targets", "kinds", "retention", "safety", "api", "security", "web"))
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
        _check_keys(where, r, ("path", "stack", "origin", "origin_kind", "ref"))
        if not isinstance(r.get("path"), str) or not r["path"]:
            raise ConfigError(f"{where}: path majburiy")
        stack = r.get("stack", "other")
        if stack not in stacks():
            raise ConfigError(f"{where}: stack — {', '.join(stacks())} dan biri" + HINT)
        ok_kind = r.get("origin_kind", "")
        if ok_kind not in ("", "git", "archive"):
            raise ConfigError(f"{where}: origin_kind — git yoki archive")
        for key in ("origin", "ref"):
            if not isinstance(r.get(key, ""), str):
                raise ConfigError(f"{where}: {key} — matn")
        if ok_kind and not r.get("origin"):
            raise ConfigError(f"{where}: origin_kind = {ok_kind} uchun origin kerak")
        if re.search(r"://[^/@\s]*:[^/@\s]*@", r.get("origin", "")):
            raise ConfigError(f"{where}: origin ichida login/parol — sir konfiguratsiyaga yozilmaydi")
        repos[rname] = Repo(rname, Path(r["path"]).expanduser(), stack, r.get("origin", ""), ok_kind, r.get("ref", ""))

    targets = {}
    for tname, tc in (data.get("targets") or {}).items():
        where = f"[targets.{tname}]"
        if not REPO_RX.match(tname) or tname in repos:
            raise ConfigError(f"{where}: nom harf, raqam, '_', '-' va [repos] dagidan farqli bo'lsin")
        if not isinstance(tc, dict):
            raise ConfigError(f"{where}: jadval bo'lishi kerak")
        _check_keys(where, tc, ("kind", "location"))
        if tc.get("kind") not in TARGET_KINDS:
            raise ConfigError(f"{where}: kind — {', '.join(TARGET_KINDS)}")
        if not isinstance(tc.get("location"), str) or not tc["location"]:
            raise ConfigError(f"{where}: location majburiy")
        targets[tname] = TargetConf(tname, tc["kind"], tc["location"])

    kinds = {}
    for kid, k in (data.get("kinds") or {}).items():
        where = f'[kinds."{kid}"]'
        kbase, sep, label = kid.partition(":")
        if kbase not in all_kinds():
            raise ConfigError(f"{where}: noma'lum test turi (ro'yxat: sinovchi kinds)" + HINT)
        if sep and not REPO_RX.match(label):
            raise ConfigError(f"{where}: «tur:nom» dagi nom — harf, raqam, '_' va '-' (1–40 belgi)")
        if not isinstance(k, dict):
            raise ConfigError(f"{where}: jadval bo'lishi kerak")
        _check_keys(where, k, ("repo", "cmd", "reports", "parser", "timeout", "enabled", "env", "driver",
                               "requires", "fail_on", "options", "rerun"))
        repo = k.get("repo")
        driver = k.get("driver", "command")
        if driver == "audit":
            repo = repo or ""
            if repo and (repo not in targets or targets[repo].kind not in APP_TARGETS):
                raise ConfigError(f"{where}: repo '{repo}' — [targets] dagi ilova (apk/aab/ipa/ios-app) bo'lsin yoki bo'sh")
        elif driver == "api" and not repo and not repos:
            repo = ""                           # faqat API manzili berilgan — manba kodi yo'q
        elif driver in ("command", "api", "security", "i18n") or not isinstance(repo, (str, type(None))):
            if repo not in repos:
                raise ConfigError(f"{where}: repo '{repo}' [repos] da yo'q")
        else:                                   # plagin check'i: repo, target yoki "" (hammasi)
            repo = repo or ""
            if repo and repo not in repos and repo not in targets:
                raise ConfigError(f"{where}: repo '{repo}' [repos] yoki [targets] da yo'q")
        drivers = ("command",) + tuple(plugins.registry().checks())
        if driver not in drivers:
            raise ConfigError(f"{where}: driver — {', '.join(drivers)} dan biri" + HINT)
        if driver == "command":
            cmd = _str_list(f"{where} cmd", k.get("cmd"))
            if not cmd:
                raise ConfigError(f"{where}: cmd bo'sh")
        else:
            if "cmd" in k:
                raise ConfigError(f"{where}: driver = {driver} uchun cmd kerak emas")
            cmd = []
        reports = _str_list(f"{where} reports", k.get("reports", []))
        for pat in reports:
            if pat.startswith(("/", "~")) or ".." in Path(pat).parts:
                raise ConfigError(f"{where} reports: «{pat}» — repo ichidagi nisbiy yo'l bo'lsin")
        parser = k.get("parser", "junit" if reports else "exit")
        known = parsers()
        if parser not in known:
            raise ConfigError(f"{where}: parser — {', '.join(known)} dan biri" + HINT)
        if known[parser][1]["source"] == "report" and not reports and driver == "command":
            raise ConfigError(f"{where}: parser = {parser} uchun reports kerak")
        requires = _str_list(f"{where} requires", k.get("requires", []))
        for r in requires:
            if r not in REQUIRES:
                raise ConfigError(f"{where}: requires — {', '.join(REQUIRES)}")
        fail_on = k.get("fail_on", "error")
        if fail_on not in ("error", "warning"):
            raise ConfigError(f"{where}: fail_on — error yoki warning")
        options = k.get("options", {})
        if not isinstance(options, dict):
            raise ConfigError(f"{where}: options — jadval")
        for ok_, ov in options.items():
            if ok_ not in OPTION_KEYS:
                raise ConfigError(f"{where}: options.{ok_} — noma'lum (bor: {', '.join(OPTION_KEYS)})")
            if OPTION_KEYS[ok_] is list:
                _str_list(f"{where} options.{ok_}", ov)
            elif OPTION_KEYS[ok_] is int:
                _int(f"{where} options.{ok_}", ov)
            elif not isinstance(ov, str) or not ov:
                raise ConfigError(f"{where}: options.{ok_} — matn")
        rerun = k.get("rerun", False)
        if not isinstance(rerun, bool):
            raise ConfigError(f"{where}: rerun — true/false")
        if "select" in options and options["select"] not in SELECTS:
            raise ConfigError(f"{where}: options.select — {', '.join(SELECTS)}")
        env = k.get("env", {})
        if not isinstance(env, dict) or not all(isinstance(a, str) and isinstance(b, str) for a, b in env.items()):
            raise ConfigError(f"{where}: env — matn → matn jadvali")
        enabled = k.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ConfigError(f"{where}: enabled — true/false")
        kinds[kid] = KindConf(kid, repo, cmd, reports, parser, _int(f"{where} timeout", k.get("timeout", 1800)),
                              enabled, dict(env), driver, requires, fail_on, dict(options), rerun)

    ret = data.get("retention") or {}
    _check_keys("[retention]", ret, ("keep_runs", "keep_reports"))
    safety = data.get("safety") or {}
    _check_keys("[safety]", safety, ("allowed_hosts",))
    hosts = _str_list("[safety] allowed_hosts", safety.get("allowed_hosts", DEFAULT_HOSTS))
    api = _parse_api(data["api"]) if "api" in data else None
    sec = _parse_security(data["security"]) if "security" in data else None
    for k in kinds.values():
        if k.driver in ("api", "security") and api is None:
            raise ConfigError(f'[kinds."{k.id}"]: driver = {k.driver} uchun [api] bo\'limi kerak')
        if k.driver in ("api", "security") and not api.spec:
            raise ConfigError(f'[kinds."{k.id}"]: driver = {k.driver} uchun [api] spec kerak')
        if k.driver == "security" and sec is None:
            raise ConfigError(f'[kinds."{k.id}"]: driver = security uchun [security] bo\'limi kerak')
    if api and sec:
        if api.user and api.user not in sec.users:
            raise ConfigError(f"[api] user '{api.user}' [security.users] da yo'q")
    elif api and api.user:
        raise ConfigError("[api] user uchun [security.users] kerak")
    return Config(name, repos, kinds,
                  _int("[retention] keep_runs", ret.get("keep_runs", 50)),
                  _int("[retention] keep_reports", ret.get("keep_reports", 10)),
                  hosts, source, api, sec, _parse_web(data["web"]) if "web" in data else None, targets)


def _str_map(where, v):
    if not isinstance(v, dict) or not all(isinstance(a, str) and isinstance(b, (str, int)) for a, b in v.items()):
        raise ConfigError(f"{where}: matn → matn jadvali bo'lishi kerak")
    return {a: str(b) for a, b in v.items()}


def _status_list(where, v):
    if not isinstance(v, list) or not v or not all(isinstance(x, int) and 100 <= x <= 599 for x in v):
        raise ConfigError(f"{where}: HTTP status kodlari ro'yxati")
    return list(v)


def check_op(where, op: str) -> str:
    """'GET /api/x/{id}' yoki '* /api/admin/**' ko'rinishi."""
    parts = op.split(None, 1) if isinstance(op, str) else []
    if len(parts) != 2 or parts[0].upper() not in METHODS or not parts[1].startswith("/"):
        raise ConfigError(f"{where}: '{op}' — 'METOD /yo'l' ko'rinishida bo'lishi kerak")
    return f"{parts[0].upper()} {parts[1]}"


def _parse_api(a) -> ApiConf:
    if not isinstance(a, dict):
        raise ConfigError("[api]: jadval bo'lishi kerak")
    _check_keys("[api]", a, ("spec", "base_url", "user", "allow_writes", "timeout", "params", "headers"))
    if not isinstance(a.get("base_url"), str) or not a["base_url"]:
        raise ConfigError("[api] base_url majburiy")
    if "spec" in a and (not isinstance(a["spec"], str) or not a["spec"]):
        raise ConfigError("[api] spec — OpenAPI fayl yoki URL")
    if not re.match(r"^https?://", a["base_url"]):
        raise ConfigError("[api] base_url http:// yoki https:// bilan boshlanadi")
    aw = a.get("allow_writes", False)
    if not isinstance(aw, bool):
        raise ConfigError("[api] allow_writes — true/false")
    user = a.get("user")
    if user is not None and not isinstance(user, str):
        raise ConfigError("[api] user — matn")
    return ApiConf(a.get("spec", ""), a["base_url"].rstrip("/"), user, aw, _int("[api] timeout", a.get("timeout", 10)),
                   _str_map("[api.params]", a.get("params", {})), _str_map("[api.headers]", a.get("headers", {})))


def _parse_web(w) -> WebConf:
    if not isinstance(w, dict):
        raise ConfigError("[web]: jadval bo'lishi kerak")
    _check_keys("[web]", w, ("base_url", "headless", "timeout", "viewport"))
    if not isinstance(w.get("base_url"), str) or not re.match(r"^https?://", w["base_url"]):
        raise ConfigError("[web] base_url — http:// yoki https:// bilan")
    if not isinstance(w.get("headless", True), bool):
        raise ConfigError("[web] headless — true/false")
    vp = w.get("viewport", [1280, 720])
    if not (isinstance(vp, list) and len(vp) == 2 and all(isinstance(x, int) and 200 <= x <= 4000 for x in vp)):
        raise ConfigError("[web] viewport — [kenglik, balandlik]")
    timeout = _int("[web] timeout", w.get("timeout", 15))
    if timeout > 120:
        raise ConfigError("[web] timeout — 120 soniyadan oshmasin")
    return WebConf(w["base_url"].rstrip("/"), w.get("headless", True), timeout, tuple(vp))


def _parse_security(s) -> SecurityConf:
    if not isinstance(s, dict):
        raise ConfigError("[security]: jadval bo'lishi kerak")
    _check_keys("[security]", s, ("users", "public", "matrix", "ownership", "rate_limit", "unauth_status",
                                  "forbidden_status", "idor_status", "invalid_status"))
    sc = SecurityConf()
    for name, u in (s.get("users") or {}).items():
        where = f"[security.users.{name}]"
        if not isinstance(u, dict):
            raise ConfigError(f"{where}: jadval bo'lishi kerak")
        _check_keys(where, u, ("role", "token_env"))
        if not isinstance(u.get("role"), str) or not u["role"]:
            raise ConfigError(f"{where}: role majburiy")
        te = u.get("token_env")
        if te is not None and not (isinstance(te, str) and re.match(r"^[A-Z_][A-Z0-9_]*$", te)):
            raise ConfigError(f"{where}: token_env — muhit o'zgaruvchisi nomi (token qiymati konfiguratsiyaga yozilmaydi)")
        sc.users[name] = User(name, u["role"], te)
    sc.public = [check_op("[security] public", x) for x in _str_list("[security] public", s.get("public", []))]
    for pat, roles in (s.get("matrix") or {}).items():
        sc.matrix[check_op("[security.matrix]", pat)] = _str_list(f"[security.matrix] {pat}", roles)
    for i, o in enumerate(s.get("ownership") or []):
        where = f"[[security.ownership]] #{i + 1}"
        if not isinstance(o, dict):
            raise ConfigError(f"{where}: jadval bo'lishi kerak")
        _check_keys(where, o, ("op", "owner", "params", "others"))
        if o.get("owner") not in sc.users:
            raise ConfigError(f"{where}: owner [security.users] da yo'q")
        others = _str_list(f"{where} others", o.get("others", [])) if "others" in o else None
        for x in others or []:
            if x not in sc.users:
                raise ConfigError(f"{where}: others — '{x}' [security.users] da yo'q")
        sc.ownership.append({"op": check_op(where, o.get("op")), "owner": o["owner"],
                             "params": _str_map(f"{where} params", o.get("params", {})), "others": others})
    for i, r in enumerate(s.get("rate_limit") or []):
        where = f"[[security.rate_limit]] #{i + 1}"
        if not isinstance(r, dict):
            raise ConfigError(f"{where}: jadval bo'lishi kerak")
        _check_keys(where, r, ("op", "limit", "params", "body", "user"))
        if r.get("user") is not None and r["user"] not in sc.users:
            raise ConfigError(f"{where}: user [security.users] da yo'q")
        body = r.get("body")
        if body is not None and not isinstance(body, str):
            raise ConfigError(f"{where}: body — JSON matn")
        limit = _int(f"{where} limit", r.get("limit"))
        if limit > 1000:
            raise ConfigError(f"{where}: limit 1000 dan oshmasin (bu yuklama testi emas)")
        sc.rate_limit.append({"op": check_op(where, r.get("op")), "limit": limit,
                              "params": _str_map(f"{where} params", r.get("params", {})), "body": body,
                              "user": r.get("user")})
    for key in ("unauth_status", "forbidden_status", "idor_status", "invalid_status"):
        if key in s:
            setattr(sc, key, _status_list(f"[security] {key}", s[key]))
    return sc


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
        if section in ("repos", "kinds", "targets"):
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
