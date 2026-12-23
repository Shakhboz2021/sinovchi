"""Plaginlar: steklar (aniqlash), parser'lar, ichki tekshiruvlar (check), eksport va yangi tur ID'lari.

Plagin — TOML tavsif (`[plugin]` bo'limi bilan) va ixtiyoriy Python modul. Yuklanish tartibi:
1. ichki — `sinovchi/plugins/*.toml`;
2. foydalanuvchi — `<config_dir>/plugins/*.toml` yoki `<config_dir>/plugins/<nom>/plugin.toml`;
3. o'rnatilgan paketlar — `importlib.metadata.entry_points(group="sinovchi.plugins")` (modul yonida `plugin.toml`).

Tekshirilayotgan repo ichidan plagin hech qachon yuklanmaydi. `SINOVCHI_PLUGINS=builtin` — faqat ichki plaginlar.
Modullar kerak bo'lganda (lazy) import qilinadi; buzuq plagin o'tkazib yuboriladi, sababi `problems` da.
"""
import importlib
import importlib.util
import os
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import paths

API_VERSION = 1
BUILTIN_DIR = Path(__file__).parent / "plugins"
ENTRY_GROUP = "sinovchi.plugins"
NAME_RX = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
SOURCES = {"builtin": "ichki", "user": "foydalanuvchi", "package": "paket"}
PARSER_SOURCES = ("log", "report", "core")
PRODUCES = ("tests", "findings")


class PluginError(Exception):
    pass


@dataclass
class CheckContext:
    """check plagini funksiyasiga beriladi: `fn(ctx)` → `(cases, xabar)` yoki
    `{"cases", "message", "status", "repo"}` (ixtiyoriy kalitlar; status bo'lmasa — case'lardan hisoblanadi)."""
    kind: str                  # tur ID (masalan be.license)
    id: str                    # konfiguratsiya kaliti («be.license:api»)
    repo: str                  # [repos]/[targets] dagi nom yoki "" (hammasi)
    repo_path: Path | None     # manba papkasi ([repos] dagi bo'lsa)
    options: dict
    fail_on: str
    targets: dict              # nom → {"kind", "location"}
    project: str
    repos: dict                # nom → Path ([repos])
    run_dir: Path              # natija papkasi (media/ va h.k. shu yerga)
    cache: dict                # bitta yugurish ichida check'lar uchun umumiy
    covers: list = field(default_factory=list)   # ko'rib chiqilgan standart bandlari (CWE-89, MASVS-CODE-1 …) — ixtiyoriy
    config: object = None      # ichki Config — shartnoma emas, faqat ichki plaginlar uchun


@dataclass
class Plugin:
    name: str
    source: str                       # builtin | user | package
    path: Path                        # tavsif fayli
    api: int = API_VERSION
    description: str = ""
    module: str = ""                  # "sinovchi.drivers.x" yoki plagin papkasiga nisbiy "x.py"
    stack: dict | None = None         # {name, markers, gate, priority, function, kinds, notes, expected}
    parsers: dict = field(default_factory=dict)     # nom → {source, produces, function, post}
    checks: dict = field(default_factory=dict)      # nom → {function}
    exporters: dict = field(default_factory=dict)   # nom → {function}
    kinds_catalog: dict = field(default_factory=dict)
    _mod: object = None

    def provides(self) -> list:
        out = [f"stek {self.stack['name']}"] if self.stack else []
        out += [f"parser {p}" for p in self.parsers] + [f"check {c}" for c in self.checks]
        out += [f"exporter {e}" for e in self.exporters] + [f"tur {k}" for k in self.kinds_catalog]
        return out


# --- tavsifni o'qish va tekshirish ---

def _keys(where, d, allowed):
    if not isinstance(d, dict):
        raise PluginError(f"{where}: jadval bo'lishi kerak")
    extra = sorted(set(d) - set(allowed))
    if extra:
        raise PluginError(f"{where}: noma'lum kalit(lar): {', '.join(extra)}")


def _strs(where, v):
    if not isinstance(v, list) or not all(isinstance(x, str) and x for x in v):
        raise PluginError(f"{where}: matnlar ro'yxati bo'lishi kerak")
    return list(v)


def _fn(where, d):
    f = d.get("function")
    if not isinstance(f, str) or not re.match(r"^[A-Za-z_]\w*$", f):
        raise PluginError(f"{where}: function — modul ichidagi funksiya nomi")
    return f


def parse(data: dict, path: Path, source: str) -> Plugin:
    where = path.name if source == "builtin" else str(path)
    _keys(where, data, ("plugin", "stack", "parsers", "checks", "exporters", "kinds_catalog"))
    meta = data.get("plugin")
    _keys(f"{where} [plugin]", meta, ("name", "api", "description", "module"))
    name = meta.get("name")
    if not isinstance(name, str) or not NAME_RX.match(name):
        raise PluginError(f"{where}: plugin.name — kichik lotin harfi bilan boshlanadi (harf, raqam, '-', '_')")
    api = meta.get("api")
    if api != API_VERSION:
        raise PluginError(f"{where}: api = {api!r} — Sinovçi API {API_VERSION} ni qo'llaydi")
    p = Plugin(name, source, path, api, str(meta.get("description", "")), str(meta.get("module", "")))
    needs_module = False

    if "stack" in data:
        st = data["stack"]
        _keys(f"{where} [stack]", st, ("name", "markers", "gate", "priority", "function", "kinds", "notes", "expected"))
        sname = st.get("name", name)
        if not isinstance(sname, str) or not NAME_RX.match(sname):
            raise PluginError(f"{where} [stack]: name noto'g'ri")
        kinds = st.get("kinds", {})
        _keys(f"{where} [stack.kinds]", kinds, kinds.keys())
        for kid, k in kinds.items():
            _keys(f'{where} [stack.kinds."{kid}"]', k, ("cmd", "reports", "parser", "env", "requires", "driver",
                                                       "enabled", "rerun", "timeout", "options"))
        if "function" in st:
            _fn(f"{where} [stack]", st)
            needs_module = True
        elif not kinds:
            raise PluginError(f"{where} [stack]: kinds yoki function kerak")
        p.stack = {"name": sname, "markers": _strs(f"{where} [stack] markers", st.get("markers", [])),
                   "gate": bool(st.get("gate", True)), "priority": int(st.get("priority", 100)),
                   "function": st.get("function", ""), "kinds": kinds,
                   "notes": _strs(f"{where} [stack] notes", st.get("notes", [])),
                   "expected": _strs(f"{where} [stack] expected", st.get("expected", []))}
        if p.stack["gate"] and not p.stack["markers"]:
            raise PluginError(f"{where} [stack]: markers kerak (yoki gate = false)")

    for pname, spec in (data.get("parsers") or {}).items():
        w = f"{where} [parsers.{pname}]"
        _keys(w, spec, ("source", "produces", "function", "post"))
        if spec.get("source") not in PARSER_SOURCES:
            raise PluginError(f"{w}: source — {', '.join(PARSER_SOURCES)}")
        if spec["source"] != "core":
            if spec.get("produces") not in PRODUCES:
                raise PluginError(f"{w}: produces — {', '.join(PRODUCES)}")
            _fn(w, spec)
            needs_module = True
        elif source != "builtin":
            raise PluginError(f"{w}: source = core faqat ichki plaginlarda")
        p.parsers[pname] = dict(spec)
    for section in ("checks", "exporters"):
        for cname, spec in (data.get(section) or {}).items():
            w = f"{where} [{section}.{cname}]"
            _keys(w, spec, ("function",))
            _fn(w, spec)
            needs_module = True
            getattr(p, section)[cname] = dict(spec)
    for kid, k in (data.get("kinds_catalog") or {}).items():
        w = f'{where} [kinds_catalog."{kid}"]'
        _keys(w, k, ("title", "area"))
        if not re.match(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$", kid):
            raise PluginError(f"{w}: tur ID — «hudud.nom» (masalan be.license)")
        p.kinds_catalog[kid] = {"title": str(k.get("title", kid)), "area": str(k.get("area", "common"))}
    if needs_module and not p.module:
        raise PluginError(f"{where}: function ishlatilgan — [plugin] module kerak")
    return p


def read(path: Path, source: str) -> Plugin:
    try:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise PluginError(f"{path}: o'qib bo'lmadi — {e}") from None
    return parse(data, Path(path), source)


# --- modul va funksiyalar ---

def module(p: Plugin):
    if p._mod is not None:
        return p._mod
    if p.module.endswith(".py"):
        f = (p.path.parent / p.module).resolve()
        if not f.is_file() or not f.is_relative_to(p.path.parent.resolve()):
            raise PluginError(f"{p.name}: modul topilmadi — {p.module}")
        spec = importlib.util.spec_from_file_location(f"sinovchi_plugin_{p.name.replace('-', '_')}", f)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        try:
            spec.loader.exec_module(mod)
        except Exception as e:  # noqa: BLE001 — plagin kodi istalgan xato berishi mumkin
            sys.modules.pop(spec.name, None)
            raise PluginError(f"{p.name}: modul yuklanmadi — {type(e).__name__}: {e}") from None
    else:
        try:
            mod = importlib.import_module(p.module)
        except Exception as e:  # noqa: BLE001
            raise PluginError(f"{p.name}: modul yuklanmadi — {type(e).__name__}: {e}") from None
    p._mod = mod
    return mod


def function(p: Plugin, name: str):
    fn = getattr(module(p), name, None)
    if not callable(fn):
        raise PluginError(f"{p.name}: modulda «{name}» funksiyasi yo'q")
    return fn


# --- reyestr ---

@dataclass
class Registry:
    plugins: dict = field(default_factory=dict)      # nom → Plugin
    problems: list = field(default_factory=list)     # buzuq plaginlar (o'tkazib yuborilgan)
    warnings: list = field(default_factory=list)     # almashtirilgan ichki plaginlar va h.k.

    def stacks(self) -> list:
        """[(Plugin, stack)] — ustuvorlik bo'yicha (birinchi topilgan — repo'ning asosiy steki)."""
        out = [(p, p.stack) for p in self.plugins.values() if p.stack]
        return sorted(out, key=lambda x: (x[1]["priority"], x[0].name))

    def stack_names(self) -> list:
        return [s["name"] for _, s in self.stacks()]

    def parsers(self) -> dict:
        return {n: (p, spec) for p in self.plugins.values() for n, spec in p.parsers.items()}

    def checks(self) -> dict:
        return {n: (p, spec) for p in self.plugins.values() for n, spec in p.checks.items()}

    def exporters(self) -> list:
        return [(p, n, spec) for p in self.plugins.values() for n, spec in p.exporters.items()]

    def kinds(self) -> dict:
        return {k: v for p in self.plugins.values() for k, v in p.kinds_catalog.items()}

    def expected(self) -> dict:
        return {s["name"]: s["expected"] for _, s in self.stacks() if s["expected"]}


def mode() -> str:
    return "builtin" if os.environ.get("SINOVCHI_PLUGINS", "").strip().lower() == "builtin" else "all"


def user_dir() -> Path:
    return paths.config_dir() / "plugins"


def _user_files(d: Path) -> list:
    if not d.is_dir():
        return []
    return sorted([f for f in d.glob("*.toml") if f.is_file()] + [f for f in d.glob("*/plugin.toml") if f.is_file()])


def _package_files() -> tuple:
    files, problems = [], []
    try:
        from importlib.metadata import entry_points
        eps = entry_points(group=ENTRY_GROUP)
    except Exception as e:  # noqa: BLE001
        return [], [f"paket plaginlari ro'yxati olinmadi: {e}"]
    for ep in eps:
        try:
            spec = importlib.util.find_spec(ep.value.split(":")[0])
        except (ImportError, ValueError) as e:
            problems.append(f"paket plagini {ep.name}: {e}")
            continue
        origin = Path(spec.origin).parent if spec and spec.origin else None
        f = origin / "plugin.toml" if origin else None
        if f is None or not f.is_file():
            problems.append(f"paket plagini {ep.name}: plugin.toml topilmadi")
            continue
        files.append(f)
    return files, problems


def _add(reg: Registry, p: Plugin):
    old = reg.plugins.get(p.name)
    if old is not None:
        if old.source == "builtin" and p.source != "builtin":
            reg.warnings.append(f"{p.name}: ichki plagin {SOURCES[p.source]} plagini bilan almashtirildi ({p.path})")
            del reg.plugins[p.name]
        else:
            reg.problems.append(f"{p.path}: «{p.name}» nomi band ({old.path}) — yuklanmadi")
            return
    taken = {
        "parser": {n for q in reg.plugins.values() for n in q.parsers},
        "check": {n for q in reg.plugins.values() for n in q.checks},
        "exporter": {n for q in reg.plugins.values() for n in q.exporters},
        "tur": {n for q in reg.plugins.values() for n in q.kinds_catalog},
        "stek": {q.stack["name"] for q in reg.plugins.values() if q.stack},
    }
    mine = {"parser": set(p.parsers), "check": set(p.checks), "exporter": set(p.exporters),
            "tur": set(p.kinds_catalog), "stek": {p.stack["name"]} if p.stack else set()}
    from .kinds import KINDS
    clash = [f"{what} {n}" for what in mine for n in sorted(mine[what] & taken[what])]
    clash += [f"tur {n}" for n in sorted(mine["tur"] & set(KINDS))]
    if clash:
        reg.problems.append(f"{p.path}: band nom(lar) — {', '.join(clash)}; yuklanmadi")
        return
    reg.plugins[p.name] = p


def load(include_external: bool | None = None) -> Registry:
    reg = Registry()
    external = mode() != "builtin" if include_external is None else include_external
    groups = [("builtin", sorted(BUILTIN_DIR.glob("*.toml")))]
    if external:
        pkg_files, pkg_problems = _package_files()
        reg.problems += pkg_problems
        groups += [("package", pkg_files), ("user", _user_files(user_dir()))]
    for source, files in groups:
        for f in files:
            try:
                _add(reg, read(f, source))
            except PluginError as e:
                if source == "builtin":
                    raise                      # ichki plagin buzuq — dasturdagi xato
                reg.problems.append(str(e))
    return reg


_CACHE: dict = {}


def registry() -> Registry:
    """Joriy reyestr (konfiguratsiya papkasi va rejim o'zgarsa — qayta yuklanadi)."""
    files = _user_files(user_dir()) if mode() != "builtin" else []
    key = (str(user_dir()), mode(), tuple((str(f), f.stat().st_mtime_ns) for f in files))
    if key not in _CACHE:
        _CACHE.clear()
        _CACHE[key] = load()
    return _CACHE[key]


def reset():
    _CACHE.clear()


def verify(p: Plugin) -> list:
    """Plagin to'liq tekshiruvi (modul import qilinadi): xatolar ro'yxati."""
    names = [s["function"] for s in p.parsers.values() if s.get("function")]
    names += [s["post"] for s in p.parsers.values() if s.get("post")]
    names += [s["function"] for s in list(p.checks.values()) + list(p.exporters.values())]
    if p.stack and p.stack["function"]:
        names.append(p.stack["function"])
    errors = []
    for n in names:
        try:
            function(p, n)
        except PluginError as e:
            errors.append(str(e))
            if "modul" in str(e):
                break
    if p.stack:
        from .kinds import KINDS
        known = set(KINDS) | {k for q in registry().plugins.values() for k in q.kinds_catalog} | set(p.kinds_catalog)
        parsers_known = set(registry().parsers()) | set(p.parsers)
        for kid, k in p.stack["kinds"].items():
            if kid.split(":", 1)[0] not in known:
                errors.append(f"{p.name}: [stack.kinds] — noma'lum tur «{kid}»")
            if k.get("parser") and k["parser"] not in parsers_known:
                errors.append(f"{p.name}: [stack.kinds.\"{kid}\"] — noma'lum parser «{k['parser']}»")
    return errors
