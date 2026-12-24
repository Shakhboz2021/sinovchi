"""Tan olingan standartlarga bog'lash: topilma → CWE, OWASP, MASVS, WCAG raqami; tekshiruvlar → qaysi band qamraldi.

Ro'yxatlar `standards.json` da (rasmiy manbalardan). OWASP Top 10 bandi CWE'dan kelib chiqadi: moslikni OWASP'ning o'zi bergan.
Avtomatik tekshiruv bandning bir qismini ko'radi, shuning uchun «mos» degan holat yo'q: topildi, topilmadi (qisman),
bajarilmadi, avtomatik tekshiruv yo'q.
"""
import json
import re
from functools import lru_cache
from pathlib import Path

from .kinds import base

SOURCE_KINDS = ("src.", "sec.", "bin.", "image.", "app.", "web.smoke", "web.perf", "test.", "db.")
CWE = re.compile(r"\bCWE[-_ ]?0*(\d{1,4})\b", re.I)
PARENT = {"CWE-95": "CWE-94", "CWE-78": "CWE-77", "CWE-359": "CWE-200", "CWE-497": "CWE-200", "CWE-306": "CWE-287",
          "CWE-639": "CWE-863"}      # MITRE, view 1000 (ChildOf) — Top 25 dagi umumiyroq band

SAST = {"tls-tekshiruvsiz": "CWE-295", "kod-bajarish": "CWE-95", "buyruq-inyeksiya": "CWE-78", "sql-birlashtirish": "CWE-89",
        "xavfli-deserializatsiya": "CWE-502", "xss": "CWE-79", "zaif-kripto": "CWE-327", "zaif-tasodif": "CWE-338",
        "cors-ochiq": "CWE-942", "csrf-o'chirilgan": "CWE-352", "debug-rejim": "CWE-489", "webview": "CWE-749", "ochiq-http": "CWE-319",
        "jwt-tekshiruvsiz": "CWE-347", "eski-tls": "CWE-327", "oauth-eski-oqim": "RFC 9700"}
RFC_OF = {"jwt-tekshiruvsiz": ("RFC 8725",), "eski-tls": ("RFC 8996",)}
RFC = {"sec.dast": (9110, 9111, 6265, 6797, 7617, 9116, 8996, 9325, 9846, 5280, 9525), "be.security": (9110, 6750, 7519, 8725, 6585, 9457, 8259),
       "be.api": (9110, 8259, 3339, 9562, 3986, 9457), "src.formats": (8259,), "sec.sast": (8996, 8725, 9700)}
LEAK = {"pasport": "CWE-359", "telefon": "CWE-359", "pinfl": "CWE-359", "karta": "CWE-359", "env-git'da": "CWE-540", "kalit-fayli": "CWE-540"}
# sozlama qoidasi → CIS Docker Benchmark 1.6.0 bandi va CWE
INFRA = {"docker-root": ("CIS 4.1", "CWE-250"), "docker-teg": ("CIS 4.2",), "docker-update": ("CIS 4.7",), "docker-add": ("CIS 4.9",),
         "docker-sir": ("CIS 4.10", "CWE-798"), "docker-yuklama": ("CIS 4.11", "CWE-494"), "ssh-ichida": ("CIS 5.7",), "ortiqcha-huquq": ("CIS 5.4", "CWE-250"),
         "imtiyozli": ("CIS 5.5", "CWE-250"), "server-papkasi": ("CIS 5.6",), "host-network": ("CIS 5.10",), "xotira-chegarasiz": ("CIS 5.11", "CWE-770"),
         "ochiq-baza": ("CIS 5.14",), "host-pid": ("CIS 5.16",), "host-ipc": ("CIS 5.17",), "host-uts": ("CIS 5.21",), "himoya-ochirilgan": ("CIS 5.22",),
         "huquq-oshirish": ("CIS 5.26", "CWE-250"), "host-userns": ("CIS 5.31",), "docker-socket": ("CIS 5.32", "CWE-250"), "k8s-root": ("CIS 4.1", "CWE-250"),
         "k8s-hamma-huquq": ("CWE-269",), "ochiq-sir": ("CWE-798",), "actions-inyeksiya": ("CWE-94",), "actions-begona-kod": ("CWE-829",),
         "actions-versiya": ("CWE-829",), "actions-huquq": ("CWE-250",)}
OTHER = {"root": "CWE-250", "env-sir": "CWE-526", "tarixda-sir": "CWE-538", "mahalliy-kutubxona": "CWE-426",
         "imzosiz": "A08:2025", "imzo-buzuq": "A08:2025"}
NOT_SECRET = {"topilmadi", "o'qilmadi"}
# mobil loyihada manba kodidagi topilma qaysi MASVS bandiga tegishli
MOBILE = {"CWE-295": "MASVS-NETWORK-1", "CWE-319": "MASVS-NETWORK-1", "CWE-327": "MASVS-CRYPTO-1", "CWE-338": "MASVS-CRYPTO-1",
          "CWE-749": "MASVS-PLATFORM-2", "CWE-798": "MASVS-STORAGE-1", "CWE-89": "MASVS-CODE-4", "CWE-95": "MASVS-CODE-4", "CWE-1395": "MASVS-CODE-3"}
APP = {
    "android.debuggable": ("CWE-489", "MASVS-RESILIENCE-4"), "android.allowBackup": ("MASVS-STORAGE-2",),
    "android.cleartext": ("CWE-319", "MASVS-NETWORK-1"), "android.exported": ("CWE-926", "MASVS-PLATFORM-1"),
    "android.permissions": ("MASVS-PRIVACY-1",), "android.targetSdk": ("MASVS-CODE-1",),
    "ios.ats": ("CWE-319", "MASVS-NETWORK-1"), "ios.usage": ("MASVS-PRIVACY-1",), "ios.get-task-allow": ("CWE-489", "MASVS-RESILIENCE-4"),
    "secret": ("CWE-798", "MASVS-STORAGE-1"), "url.http": ("CWE-319", "MASVS-NETWORK-1"), "pii.text": ("CWE-359", "MASVS-STORAGE-1"),
}
API = (("401 ·", ("CWE-306", "API2:2023")), ("403 ·", ("CWE-862", "API5:2023")), ("ruxsat ·", ("CWE-862", "API5:2023")),
       ("IDOR ·", ("CWE-639", "API1:2023")), ("rate limit ·", ("CWE-770", "API4:2023", "RFC 6585")), ("400 ·", ("A10:2025",)))
COOKIE = {"httponly": "CWE-1004", "secure": "CWE-614", "samesite": "CWE-1275"}
# axe-core 4.14 avtomatik tekshira oladigan A/AA mezonlari
WCAG_AUTO = ("1.1.1", "1.2.1", "1.2.2", "1.3.1", "1.3.4", "1.3.5", "1.4.1", "1.4.2", "1.4.3", "1.4.4", "1.4.12", "2.1.1", "2.2.1", "2.2.2",
             "2.4.1", "2.4.2", "2.4.4", "2.5.3", "2.5.8", "3.1.1", "3.1.2", "3.3.2", "4.1.2")
ISO = {"functional": ("be.unit", "be.integration", "be.api", "mob.unit", "mob.widget", "mob.e2e", "web.unit", "web.e2e", "web.smoke", "acceptance"),
       "performance": ("be.load", "web.perf"), "compatibility": ("be.api", "mob.contract"), "interaction": ("web.smoke", "mob.i18n", "mob.golden"),
       "reliability": ("be.load", "db.migration", "test.flaky"), "security": ("src.secrets", "sec.sast", "sec.deps", "sec.dast", "sec.infra", "be.security", "app.audit", "bin.audit", "image.audit"),
       "maintainability": ("be.static", "mob.static", "web.static", "src.formats", "test.mutation", "test.coverage"), "flexibility": ("image.audit", "bin.audit"), "safety": ()}
# standart → u tegishli bo'ladigan turlar (bo'sh — har doim)
NEEDS = {"api": ("be.",), "masvs": ("mob.", "app."), "wcag": ("web.", "sec.dast"), "cis": ("sec.infra",)}
STATES = ("found", "clean", "off", "manual")


@lru_cache(maxsize=1)
def catalog() -> dict:
    return json.loads((Path(__file__).parent / "standards.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _index() -> tuple:
    """(id → band, CWE raqami → [OWASP bandi])."""
    items, by = {}, {}
    for s in catalog()["standards"]:
        for i in s["items"]:
            items.setdefault(i["id"], i)
            for n in i.get("cwe", ()):
                by.setdefault(f"CWE-{n}", []).append(i["id"])
    return items, by


def url(ref: str) -> str:
    if ref.startswith("CWE-"):
        return f"https://cwe.mitre.org/data/definitions/{ref[4:]}.html"
    return _index()[0].get(ref, {}).get("url", "")


def expand(refs, mobile: bool = False) -> list:
    """CWE'ga tegishli OWASP (va mobil loyihada MASVS) bandlarini qo'shadi. Tartib: CWE, OWASP, API, MASVS, WCAG."""
    out = list(dict.fromkeys(refs))
    for r in list(out):
        out += _index()[1].get(r, [])
        if mobile and r in MOBILE:
            out.append(MOBILE[r])
    rank = ("CWE", "A0", "A1", "API", "MASVS", "CIS", "WCAG", "RFC")
    return sorted(dict.fromkeys(out), key=lambda r: next((i for i, p in enumerate(rank) if r.startswith(p)), 9))


def _rule(name: str) -> str:
    return name.split(" @ ", 1)[0] if " @ " in name else ""


def case_refs(kind: str, name: str, classname: str = "", message: str = "") -> list:
    """Bitta natijaning bevosita raqamlari (kengaytirilmagan)."""
    kb, rule = base(kind), _rule(name)
    if kb == "sec.sast":
        return [SAST[rule], *RFC_OF.get(rule, ())] if rule in SAST else []
    if kb == "sec.infra":
        return list(INFRA.get(rule, ()))
    if kb == "src.formats":
        return ["RFC 8259"] if rule == "json-takror-kalit" or rule == "format-xato" and name.lower().endswith(".json") else []
    if kb == "src.secrets":
        return [LEAK.get(rule, "CWE-798")] if rule and rule not in NOT_SECRET else []
    if kb in ("bin.audit", "image.audit"):
        return ["CWE-798"] if rule.startswith("ichida-") else [OTHER[rule]] if rule in OTHER else []
    if kb == "sec.deps":
        return ["CWE-1395"] if rule and rule not in ("o'qilmadi", "versiyasi-noma'lum") else []
    if kb == "app.audit":
        return next((list(v) for k, v in APP.items() if re.search(rf"(^|\.){re.escape(k)}(\.|$)", classname)), [])
    if kb == "be.security":
        return next((list(v) for k, v in API if name.startswith(k)), [])
    if kb == "sec.dast":
        if name.startswith("yopiq: "):
            return ["CWE-552" if re.search(r"/\.git|/\.env|heapdump", name) else "CWE-497"]
        if name.startswith("cookie bayroqlari"):
            return [v for k, v in COOKIE.items() if not message or k in message.lower()] + ["RFC 6265"]
        return {"CORS": ["CWE-942"], "versiya oshkor emas": ["CWE-497"], "HTTPS": ["CWE-319"]}.get(name, [])
    if kb == "web.smoke":
        return ["A02:2025"] if name == "xavfsizlik sarlavhalari" else []
    if rule:                                                  # tashqi tahlil vositasi o'zi CWE yozgan bo'lsa
        return [f"CWE-{int(n)}" for n in dict.fromkeys(CWE.findall(f"{rule} {message}"))][:3]
    return []


def is_warning(kind: str, case: dict) -> bool:
    return case["status"] == "skipped" and bool(case.get("message")) and (kind.startswith(SOURCE_KINDS) or case.get("name", "").startswith("RFC "))


def annotate(suites: list) -> None:
    """Suite'larga `covers`, case'larga `refs` yozadi. Plagin o'zi yozganlari saqlanadi."""
    mobile = any(s.kind.startswith(("mob.", "app.")) for s in suites)
    for s in suites:
        if s.kind == "regression":
            continue
        seen = list(s.covers)
        for c in s.cases:
            c.refs = expand(c.refs or case_refs(s.kind, c.name, c.classname, c.message), mobile)
            done = c.status in ("passed", "failed", "flaky") or c.dismissed or is_warning(s.kind, {"status": c.status, "message": c.message, "name": c.name})
            if done:
                seen += c.refs
        s.covers = expand(seen, mobile)


def _known() -> dict:
    """Band → uni tekshira oladigan turlar."""
    out = {}

    def put(kind, refs, mobile=False):
        for r in expand(refs, mobile):
            for x in (r, PARENT.get(r)):
                if x and kind not in out.setdefault(x, []):
                    out[x].append(kind)
    put("sec.sast", SAST.values(), True)
    put("src.secrets", ["CWE-798", *LEAK.values()], True)
    put("sec.deps", ["CWE-1395"], True)
    put("app.audit", [r for v in APP.values() for r in v])
    put("be.security", [r for _, v in API for r in v])
    put("sec.dast", ["CWE-552", "CWE-497", "CWE-942", "CWE-319", *COOKIE.values()])
    put("image.audit", ["CWE-250", "CWE-526", "CWE-538"])
    put("bin.audit", ["CWE-426", "CWE-798", "A08:2025"])
    put("sec.infra", [r for v in INFRA.values() for r in v])
    put("web.smoke", ["A02:2025", *(f"WCAG {n}" for n in WCAG_AUTO)])
    for k, nums in RFC.items():
        put(k, [f"RFC {n}" for n in nums])
    for k, kinds in ISO.items():
        for x in kinds:
            put(x, [f"ISO {k}"])
    return out


def coverage(data: dict) -> list:
    """Har standart bo'yicha: [{key, name, version, url, relevant, rows: [{id, title, url, state, bad, warn, kinds, places}], counts}]."""
    suites = [s for s in data["suites"] if s["kind"] != "regression"]
    ran, hits = {}, {}
    for s in suites:
        kb = base(s["kind"])
        done = any(c["status"] not in ("error", "skipped", "not_applicable") or c.get("dismissed") or is_warning(s["kind"], c) for c in s["cases"])
        iso = [f"ISO {k}" for k, v in ISO.items() if kb in v]
        for r in (s.get("covers") or []) + (iso if done else []):
            for x in (r, PARENT.get(r)):
                if x and kb not in ran.setdefault(x, []):
                    ran[x].append(kb)
        for c in s["cases"]:
            bad = c["status"] == "failed"              # error — tekshirib bo'lmadi, topilma emas
            if not bad and not is_warning(s["kind"], c):
                continue
            refs = list(c.get("refs") or []) + (iso if done else [])
            for x in dict.fromkeys(y for r in refs for y in (r, PARENT.get(r)) if y):
                h = hits.setdefault(x, {"bad": 0, "warn": 0, "places": []})
                h["bad" if bad else "warn"] += 1
                h["places"].append(c["name"].split(" @ ", 1)[-1])
    known, kinds, out = _known(), [s["kind"] for s in suites if s["kind"] != "sec.infra" or s["status"] != "not_applicable"] + list(data.get("gaps") or []), []
    for st in catalog()["standards"]:
        need = NEEDS.get(st["key"])
        rows = []
        for i in st["items"]:
            h = hits.get(i["id"], {"bad": 0, "warn": 0, "places": []})
            state = "found" if h["bad"] or h["warn"] else "clean" if i["id"] in ran else "off" if i["id"] in known else "manual"
            rows.append({"id": i["id"], "title": i["title"], "url": i["url"], "level": i.get("level", ""), "state": state,
                         "bad": h["bad"], "warn": h["warn"], "places": list(dict.fromkeys(h["places"])),
                         "kinds": ran.get(i["id"]) or known.get(i["id"], [])})
        out.append({"key": st["key"], "name": st["name"], "version": st["version"], "url": st["url"], "rows": rows,
                    "relevant": not need or any(k.startswith(need) for k in kinds),
                    "counts": {s: sum(r["state"] == s for r in rows) for s in STATES}})
    return out


def has_marks(data: dict) -> bool:
    """Eski yugurishlarda qamrov yozilmagan."""
    return any("covers" in s for s in data["suites"])
