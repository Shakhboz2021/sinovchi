"""Qabul ssenariylari: spec'dagi har AC uchun TOML fayl (repo'dan tashqarida saqlanadi).

    ac = "AC1"
    title = "Ariza yuboriladi"
    type = "http"            # yoki "web"
    [vars]                   # ixtiyoriy boshlang'ich qiymatlar (sintetik)
    login = "qa-sinov"

    [[steps]]                # http
    name = "Ariza yaratish"
    request = { method = "POST", path = "/api/applications", user = "alice", json = { amount = 100 } }
    expect = { status = 201, json = { "$.status" = "NEW" }, contains = ["id"] }
    save = { id = "$.id" }

    [[steps]]                # web: bitta amal
    goto = "/login"          # click / fill / press / expect_text / expect_url / wait

`{{nom}}` — vars yoki oldingi qadamda saqlangan qiymat.
"""
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .config import METHODS, ConfigError

AC_ID = re.compile(r"^AC\d+[a-z]?$")
AC_LINE = re.compile(r"^-\s+(?:\[( |x|X)\]\s+)?\*\*(AC\d+[a-z]?)\*\*\s*[—–-]?\s*(.*)$", re.M)
TYPES = ("http", "web")
WEB_ACTIONS = ("goto", "click", "fill", "press", "expect_text", "expect_url", "wait")
EXPECT_KEYS = ("status", "json", "contains", "absent")
VAR = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


class ScenarioError(ConfigError):
    pass


@dataclass
class Scenario:
    ac: str
    title: str
    type: str
    steps: list
    vars: dict = field(default_factory=dict)
    file: str = ""


def spec_acs(path: Path) -> list:
    """Spec'dagi qabul mezonlari: [(id, matn)]. `- [ ] **AC1** — …` va `- **AC1** …` ikkalasi ham."""
    text = Path(path).read_text(encoding="utf-8")
    seen, out = set(), []
    for _, ac, body in AC_LINE.findall(text):
        if ac not in seen:
            seen.add(ac)
            out.append((ac, body.strip()))
    return out


def _step(where: str, kind: str, s) -> dict:
    if not isinstance(s, dict):
        raise ScenarioError(f"{where}: jadval bo'lishi kerak")
    name = s.get("name", "")
    if not isinstance(name, str):
        raise ScenarioError(f"{where}: name — matn")
    if kind == "http":
        extra = set(s) - {"name", "request", "expect", "save"}
        if extra:
            raise ScenarioError(f"{where}: noma'lum kalit: {', '.join(sorted(extra))}")
        r = s.get("request")
        if not isinstance(r, dict):
            raise ScenarioError(f"{where}: request majburiy")
        extra = set(r) - {"method", "path", "user", "json", "headers", "query"}
        if extra:
            raise ScenarioError(f"{where} request: noma'lum kalit: {', '.join(sorted(extra))}")
        if str(r.get("method", "")).upper() not in METHODS:
            raise ScenarioError(f"{where} request: method — {', '.join(METHODS)}")
        if not isinstance(r.get("path"), str) or not r["path"].startswith("/"):
            raise ScenarioError(f"{where} request: path «/» bilan boshlanadi")
        e = s.get("expect", {})
        if not isinstance(e, dict) or set(e) - set(EXPECT_KEYS):
            raise ScenarioError(f"{where} expect: faqat {', '.join(EXPECT_KEYS)}")
        if "status" in e and not (isinstance(e["status"], int) or
                                  (isinstance(e["status"], list) and all(isinstance(x, int) for x in e["status"]))):
            raise ScenarioError(f"{where} expect.status — son yoki sonlar ro'yxati")
        for key in ("contains", "absent"):
            if key in e and not (isinstance(e[key], list) and all(isinstance(x, str) for x in e[key])):
                raise ScenarioError(f"{where} expect.{key} — matnlar ro'yxati")
        if "json" in e and not (isinstance(e["json"], dict) and all(k.startswith("$") for k in e["json"])):
            raise ScenarioError(f"{where} expect.json — {{\"$.yo'l\" = qiymat}}")
        sv = s.get("save", {})
        if not isinstance(sv, dict) or not all(isinstance(v, str) and v.startswith("$") for v in sv.values()):
            raise ScenarioError(f"{where} save — {{nom = \"$.yo'l\"}}")
        return s
    acts = [a for a in WEB_ACTIONS if a in s]
    extra = set(s) - set(WEB_ACTIONS) - {"name", "timeout"}
    if extra:
        raise ScenarioError(f"{where}: noma'lum kalit: {', '.join(sorted(extra))}")
    if len(acts) != 1:
        raise ScenarioError(f"{where}: bitta amal kerak — {', '.join(WEB_ACTIONS)}")
    a, v = acts[0], s[acts[0]]
    if a in ("fill", "press"):
        need = "value" if a == "fill" else "key"
        if not (isinstance(v, dict) and isinstance(v.get("selector"), str) and isinstance(v.get(need), str)
                and not set(v) - {"selector", need}):
            raise ScenarioError(f"{where}: {a} = {{ selector = \"…\", {need} = \"…\" }}")
    elif a == "wait":
        if not isinstance(v, int) or not 0 <= v <= 60_000:
            raise ScenarioError(f"{where}: wait — millisekund (≤ 60000)")
    elif not isinstance(v, str) or not v:
        raise ScenarioError(f"{where}: {a} — matn")
    if a == "goto" and not v.startswith("/"):
        raise ScenarioError(f"{where}: goto — «/» bilan boshlanadigan yo'l (base_url [web] da)")
    if "timeout" in s and not (isinstance(s["timeout"], int) and 1 <= s["timeout"] <= 120):
        raise ScenarioError(f"{where}: timeout — 1…120 soniya")
    return s


def parse(data: dict, file: str = "") -> Scenario:
    where = file or "ssenariy"
    extra = set(data) - {"ac", "title", "type", "vars", "steps"}
    if extra:
        raise ScenarioError(f"{where}: noma'lum kalit: {', '.join(sorted(extra))}")
    ac = data.get("ac")
    if not isinstance(ac, str) or not AC_ID.match(ac):
        raise ScenarioError(f"{where}: ac — «AC1» ko'rinishida")
    kind = data.get("type", "http")
    if kind not in TYPES:
        raise ScenarioError(f"{where}: type — {', '.join(TYPES)}")
    title = data.get("title", "")
    if not isinstance(title, str):
        raise ScenarioError(f"{where}: title — matn")
    vs = data.get("vars", {})
    if not isinstance(vs, dict) or not all(isinstance(v, (str, int, float, bool)) for v in vs.values()):
        raise ScenarioError(f"{where}: vars — oddiy qiymatlar jadvali")
    steps = data.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ScenarioError(f"{where}: kamida bitta [[steps]] kerak")
    if len(steps) > 100:
        raise ScenarioError(f"{where}: 100 qadamdan oshmasin")
    return Scenario(ac, title, kind, [_step(f"{where} qadam {i + 1}", kind, s) for i, s in enumerate(steps)],
                    dict(vs), file)


def load_dir(d: Path) -> list:
    """Papkadagi *.toml ssenariylar (fayl nomi tartibida). Xato bo'lsa — ScenarioError."""
    d = Path(d)
    if not d.is_dir():
        return []
    out = []
    for f in sorted(d.glob("*.toml")):
        try:
            data = tomllib.loads(f.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
            raise ScenarioError(f"{f.name}: TOML xato — {e}") from None
        out.append(parse(data, f.name))
    return out


def render(value, variables: dict):
    """`{{nom}}` ni qiymat bilan almashtiradi (ichma-ich jadval va ro'yxatlarda ham). Butun qiymat bitta
    `{{nom}}` bo'lsa — turi saqlanadi (son son bo'lib qoladi)."""
    if isinstance(value, str):
        m = VAR.fullmatch(value.strip())
        if m and m.group(1) in variables:
            return variables[m.group(1)]

        def sub(mm):
            if mm.group(1) not in variables:
                raise ScenarioError(f"o'zgaruvchi topilmadi: {{{{{mm.group(1)}}}}}")
            return str(variables[mm.group(1)])
        return VAR.sub(sub, value)
    if isinstance(value, dict):
        return {k: render(v, variables) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, variables) for v in value]
    return value


_TOKEN = re.compile(r"\.([A-Za-z_][\w-]*)|\[(\d+)\]|\[\"([^\"]+)\"\]")


def json_path(doc, path: str):
    """`$.a.b[0]["c d"]` → qiymat; topilmasa KeyError."""
    if not path.startswith("$"):
        raise KeyError(path)
    rest, cur = path[1:], doc
    pos = 0
    while pos < len(rest):
        m = _TOKEN.match(rest, pos)
        if not m:
            raise KeyError(path)
        key = m.group(1) or m.group(3)
        if key is not None:
            if not isinstance(cur, dict) or key not in cur:
                raise KeyError(path)
            cur = cur[key]
        else:
            i = int(m.group(2))
            if not isinstance(cur, list) or i >= len(cur):
                raise KeyError(path)
            cur = cur[i]
        pos = m.end()
    return cur


def skeleton(ac: str, text: str, kind: str = "http") -> str:
    """Bo'sh ssenariy qoralamasi — QA sessiyasi to'ldiradi."""
    t = text.replace('"', "'")
    head = f'# {ac}: {t}\n# Ma\'lumotlar faqat sintetik bo\'lsin.\nac = "{ac}"\ntitle = "{t[:120]}"\ntype = "{kind}"\n\n'
    if kind == "web":
        return head + '[[steps]]\nname = "Sahifani ochish"\ngoto = "/"\n\n[[steps]]\nexpect_text = "TODO"\n'
    return head + ('[[steps]]\nname = "TODO"\nrequest = { method = "GET", path = "/TODO" }\n'
                   'expect = { status = 200 }\n')
