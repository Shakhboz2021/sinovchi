"""O'rganish: loyihani o'qib profil, yordamchi uchun qisqa kontekst va «nimani test qilish» takliflarini tuzadi.

Faqat o'qiydi: kod, build va testlar ishga tushirilmaydi, hech narsa tashqariga yuborilmaydi (web manzil bo'lsa —
o'sha stendning bosh sahifasiga bitta GET). `.env` o'qilmaydi. Natija:
`<ildiz>/.sinovchi/` (xarita, atlas.py), `<data_dir>/profiles/<loyiha>/profile.json` (ilova va skriptlar uchun) va `context.md` (yordamchi uchun).
"""
import json
import re
import shutil
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import atlas, http, paths
from .drivers import deps
from .drivers.infra import DOCKER
from .drivers.anyinput import is_env
from .drivers.sectest import GENERATED
from .kinds import base, title
from .redact import redact

SCHEMA = 1
LANGS = {".py": "Python", ".java": "Java", ".kt": "Kotlin", ".kts": "Kotlin", ".dart": "Dart", ".go": "Go", ".rs": "Rust",
         ".swift": "Swift", ".cs": "C#", ".php": "PHP", ".rb": "Ruby", ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript",
         ".cjs": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript", ".vue": "Vue", ".svelte": "Svelte", ".c": "C", ".h": "C/C++",
         ".cpp": "C++", ".cc": "C++", ".m": "Objective-C", ".scala": "Scala", ".ex": "Elixir", ".sh": "Shell", ".sql": "SQL"}
NOT_LOGIC = {".sh", ".sql", ".h", ".kts"}
MANIFESTS = {"package.json", "pubspec.yaml", "pyproject.toml", "requirements.txt", "build.gradle", "build.gradle.kts", "pom.xml",
             "go.mod", "Cargo.toml", "Gemfile", "composer.json", "Package.swift", "Podfile", "libs.versions.toml", "setup.py"}
# manifestdagi iz → (freymvork, sohasi)
FRAMEWORKS = [(re.compile(rx, re.I), n, a) for rx, n, a in (
    (r"spring-boot", "Spring Boot", "api"), (r"\bquarkus", "Quarkus", "api"), (r"\bktor", "Ktor", "api"),
    (r"\bfastapi\b", "FastAPI", "api"), (r"\bdjango\b", "Django", "api"), (r"\bflask\b", "Flask", "api"),
    (r'"express"', "Express", "api"), (r'"@nestjs/core"', "NestJS", "api"), (r'"fastify"', "Fastify", "api"),
    (r"gin-gonic/gin", "Gin", "api"), (r"labstack/echo", "Echo", "api"), (r"laravel/framework", "Laravel", "api"),
    (r"\brails\b", "Rails", "api"), (r"\baxum\b", "Axum", "api"), (r"actix-web", "Actix", "api"),
    (r'"react"', "React", "ui"), (r'"next"', "Next.js", "ui"), (r'"vue"', "Vue", "ui"), (r'"nuxt"', "Nuxt", "ui"),
    (r'"@angular/core"', "Angular", "ui"), (r'"svelte"', "Svelte", "ui"), (r"sdk:\s*flutter", "Flutter", "ui"),
    (r"androidx\.compose|compose-bom", "Jetpack Compose", "ui"), (r"com\.android\.application", "Android", "ui"),
    (r'"react-native"', "React Native", "ui"),
    (r"postgresql|psycopg|\"pg\"|jackc/pgx", "PostgreSQL", "db"), (r"ojdbc|oracledb", "Oracle", "db"), (r"mysql", "MySQL", "db"),
    (r"mongo", "MongoDB", "db"), (r"\bredis\b|jedis|lettuce", "Redis", "db"), (r"kafka", "Kafka", "queue"), (r"rabbitmq|amqp", "RabbitMQ", "queue"))]
ENDPOINT = re.compile(r"@(?:Get|Post|Put|Patch|Delete|Request)Mapping\b|@(?:app|router|api|bp|blueprint)\.(?:get|post|put|patch|delete|route)\("
                      r"|\b(?:app|router|r|e|g)\.(?:get|post|put|patch|delete|GET|POST|PUT|PATCH|DELETE)\(\s*['\"`]/|@(?:Get|Post|Put|Patch|Delete)\("
                      r"|\[Http(?:Get|Post|Put|Patch|Delete)|Route::(?:get|post|put|patch|delete)\(")
SCREEN = re.compile(r"(?:screen|page|view|activity|fragment|dialog)\.(?:dart|kt|swift|tsx|jsx|vue|svelte)$|(^|/)(?:pages|screens|views|app)/.*\.(?:tsx|jsx|vue|svelte)$", re.I)
TEST = re.compile(r"(^|/)(?:tests?|__tests__|androidTest|integration_test|e2e|cypress|Tests|\w+Tests)/|(^|/)test_[^/]+$|(?:_test|_spec|\.test|\.spec|Tests?|IT|Spec)\.\w+$")
BRANCH = re.compile(r"\b(?:if|elif|case|when|catch|except|while|for)\b|&&|\|\||\?\?")
# yo'l yoki nomdagi so'z → biznes soha
DOMAIN = [(re.compile(rx, re.I), n) for rx, n in (
    (r"payment|billing|invoice|checkout|to'?lov|transact", "to'lov"), (r"insurance|claim|benefit|sug'?urta|nafaqa", "sug'urta va nafaqa"),
    (r"salary|payroll|oylik", "ish haqi"), (r"calc|formula|hisobla", "hisob-kitob"), (r"tax|soliq|tariff|discount|price|pricing", "narx va soliq"),
    (r"order|cart|basket|buyurtma", "buyurtma"), (r"loan|credit|kredit|deposit|account|balance", "hisob raqami"),
    (r"auth|login|session|otp|token|sso", "kirish"), (r"role|permission|access|acl|policy", "huquqlar"),
    (r"approv|workflow|status|state", "jarayon holatlari"), (r"valid|rule|constraint", "qoidalar"), (r"report|statement|export", "hisobotlar"),
    (r"sync|offline|cache", "sinxronlash"), (r"notif|sms|push|mail", "xabarnoma"))]
DOCS = re.compile(r"^[A-Z][A-Z_]+\.md$|^docs/(?:.*/)?[^/]+\.md$", re.I)
OPENAPI = re.compile(r"(?:openapi|swagger)[^/]*\.(?:json|ya?ml)$", re.I)
CI = re.compile(r"^\.github/workflows/|^\.gitlab-ci\.yml$|^Jenkinsfile$|^azure-pipelines|^\.circleci/|^bitbucket-pipelines")
GROUPS = [("functional", "Funksional"), ("business", "Biznes logika"), ("api", "API"), ("ui", "UI/UX"),
          ("security", "Xavfsizlik"), ("performance", "Yuklama"), ("quality", "Sifat")]
WHY = {
    "src.inventory": "Nima borligi va ortiqcha katta fayllar ko'rinadi", "src.formats": "Buzuq JSON, XML, skript yoki rasm ilovani yiqitadi",
    "src.secrets": "Kodda qolgan token, kalit yoki shaxsiy ma'lumot eng tez-tez uchraydigan sizib chiqish",
    "sec.sast": "Kodni yurgizmasdan xavfli naqshlar: TLS, SQL, buyruq, XSS, zaif kripto",
    "sec.deps": "Tashqi paketlardagi ma'lum zaifliklar va zararli paketlar. Yurganda ochiq paketlarning nomi va versiyasi api.osv.dev ga yuboriladi, kod yuborilmaydi",
    "sec.dast": "Ishlab turgan stendda ochiq qolgan fayllar, cookie va CORS (faqat o'quvchi so'rovlar)",
    "be.security": "Tokensiz kirish (401), rollar (403), birovning ma'lumoti (IDOR)", "app.audit": "Manifest, ruxsatlar, ilova ichidagi sirlar",
    "bin.audit": "Himoya bayroqlari, imzo, ichidagi sirlar", "image.audit": "root, env sirlari, ochiq portlar",
    "web.smoke": "Kompyuter va telefon o'lchamida ochiladi, xato va sig'ishini ko'radi, skrinshot oladi",
    "web.perf": "Sahifa telefonda qancha tez ochilishi: LCP, CLS, FCP, TTFB, TBT (web.dev chegaralari)",
    "sec.infra": "Dockerfile, compose, Kubernetes, GitHub Actions: root, ochiq port, sir, begona amal (CIS, CWE)",
    "src.license": "Paketlar litsenziyasi va tarkib ro'yxati (SBOM, CycloneDX). Internetga chiqilmaydi",
    "db.migration": "Migratsiya ma'lumotni o'chirmaydimi, jadvalni qulflamaydimi, versiyalar takrorlanmaydimi",
    "test.mutation": "Nusxada kod ataylab buziladi: testlar sezmasa, o'sha joy aslida tekshirilmayapti. Sekin",
    "test.coverage": "Testlar kodning qaysi qatorlariga yetadi va qaysi murakkab fayl chetda qolgan. Testlar yana bir marta yuradi",
    "test.flaky": "Testlar besh marta yuritiladi: goh o'tib, goh yiqiladiganlari topiladi. Sekin",
    "be.api": "Javoblar OpenAPI sxemasiga mosligi",
}
GROUP_OF = {"be.api": "api", "mob.contract": "api", "be.load": "performance", "be.security": "security", "app.audit": "security",
            "bin.audit": "security", "image.audit": "security", "src.secrets": "security", "sec.sast": "security", "sec.deps": "security", "sec.dast": "security",
            "sec.infra": "security", "web.perf": "performance", "src.license": "quality", "db.migration": "quality",
            "test.mutation": "quality", "test.coverage": "quality", "test.flaky": "quality", "web.smoke": "ui", "web.e2e": "ui", "mob.widget": "ui", "mob.golden": "ui", "mob.e2e": "ui", "mob.i18n": "ui",
            "src.inventory": "quality", "src.formats": "quality", "be.static": "quality", "mob.static": "quality", "web.static": "quality"}
QUICK = {"src.inventory", "src.formats", "src.secrets", "sec.sast", "sec.deps", "sec.infra", "src.license", "db.migration", "app.audit", "bin.audit"}


PACKAGES = set(deps.FILES)
NEEDS_FILES = {"sec.infra": ("infra",), "db.migration": ("migrations",), "src.license": ("packages",)}
INFRA_FILE = re.compile(r"(^|/)(?:\.github/workflows/|(?:docker-)?compose[^/]*\.ya?ml$|(?:[^/]*(?:k8s|kube|helm|deploy|manifest|chart)[^/]*/).*\.ya?ml$)", re.I)


def profile_dir(project: str) -> Path:
    return paths.data_dir() / "profiles" / project


# --- profil ---

def _stem(name: str) -> str:
    """OrderServiceTest.java, order_service_test.py, order-service.spec.ts → orderservice."""
    s = name.split(".")[0]
    s = re.sub(r"^test_|_(?:test|spec)$|(?:Tests?|IT|Spec)$", "", s)
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _source_roots(cfg) -> list:
    out = [(n, r.path) for n, r in cfg.repos.items()]
    return [(n, p) for n, p in out if p.is_dir() and not any(p != q and p.is_relative_to(q) for _, q in out)]


LOCKS = ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "Cargo.lock", "go.sum", "pubspec.lock",
         "Gemfile.lock", "composer.lock", "gradle.lockfile", "Podfile.lock", "Package.resolved")


def facts(r: str, load) -> dict:
    """Bitta fayldan o'rganilgani — `.sinovchi` da saqlanadi, fayl o'zgarmasa qayta o'qilmaydi. load — matnni o'qiydi yoki None (katta fayl)."""
    name = r.rsplit("/", 1)[-1]
    ext = Path(name).suffix.lower()
    manifest = name in MANIFESTS
    if load is None or not manifest and ext not in LANGS and ext not in atlas.LINKED and r not in ("README.md", "readme.md"):
        return {}
    text = load()
    if text is None:
        return {}
    out = {}
    if manifest:
        out["fw"] = [[n, area] for rx, n, area in FRAMEWORKS if rx.search(text)]
        if name == "package.json":
            out.update(_npm(text))
        elif name == "pubspec.yaml":
            m = re.search(r"^name:\s*['\"]?(\w+)", text, re.M)
            out["pub"] = m.group(1) if m else ""
    if r.lower() == "readme.md":
        out["sum"] = _intro(text)
    if TEST.search(r):
        out["test"] = 1
    out["l"] = atlas.links(ext, text)
    if ext not in LANGS or GENERATED.search(r):
        return {k: v for k, v in out.items() if v}
    out["n"] = text.count("\n") + 1
    if "test" not in out:
        out["ep"] = len(ENDPOINT.findall(text))
        if SCREEN.search(r):
            out["scr"] = 1
        elif ext not in NOT_LOGIC:
            code = "\n".join(x for x in text.splitlines() if not re.match(r"\s*(?://|#|\*|/\*)", x))
            out["br"] = len(BRANCH.findall(code))
            out["logic"] = 1
    return {k: v for k, v in out.items() if v}


def _npm(text: str) -> dict:
    try:
        d = json.loads(text)
        deps = {n for k in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies") for n in (d.get(k) or {})}
        return {"pkg": str(d.get("name") or ""), "npm": sorted(deps)}
    except (ValueError, AttributeError, TypeError):
        return {}


def look(cfg, fresh: bool = False) -> dict:
    """{ildiz: xarita} — o'zgarmagan fayllar `.sinovchi` dan olinadi."""
    roots = [p for _, p in _source_roots(cfg)]
    if not roots:
        return {}
    with ThreadPoolExecutor(max_workers=min(8, len(roots))) as ex:
        return dict(zip(roots, ex.map(lambda p: atlas.look(p, None if fresh else atlas.load(p)), roots)))


def scan(cfg, maps: dict | None = None) -> dict:
    """Xaritalardan loyiha profili. Git ko'rmaydigan fayllar kuzatiladi, lekin profilga kirmaydi."""
    langs, frames, domains = Counter(), {}, Counter()
    p = {"files": 0, "lines": 0, "tests": 0, "endpoints": 0, "screens": 0, "docs": [], "openapi": [], "ci": False, "docker": False,
         "migrations": 0, "infra": 0, "packages": 0, "locks": [], "summary": "", "complete": True}
    logic, tested = [], set()
    roots = _source_roots(cfg)
    maps = look(cfg, True) if maps is None else maps
    for rname, root in roots:
        pre = f"{rname}/" if len(roots) > 1 else ""
        p["complete"] &= maps[root]["complete"]
        graph = atlas.Graph(maps[root]["files"])
        for r, e in maps[root]["files"].items():
            name = r.rsplit("/", 1)[-1]
            ext = Path(name).suffix.lower()
            if e.get("i") or e.get("n") or is_env(Path(name)):
                continue
            p["files"] += 1
            p["ci"] |= bool(CI.search(r))
            p["docker"] |= name == "Dockerfile" or bool(re.match(r"(docker-)?compose\.ya?ml$", name))
            p["infra"] += bool(DOCKER.search(name) or INFRA_FILE.search(r))
            p["packages"] += name in PACKAGES
            p["migrations"] += bool(re.search(r"(^|/)(?:migrations?|liquibase|flyway|changelog)/", r, re.I))
            if DOCS.match(r):
                p["docs"].append(pre + r)
            if OPENAPI.search(r):
                p["openapi"].append(pre + r)
            if name in LOCKS:
                p["locks"].append(pre + r)
            f = e.get("f") or {}
            frames.update((n, area) for n, area in f.get("fw", []))
            p["summary"] = p["summary"] or f.get("sum", "")
            if not f.get("n"):
                continue
            langs[LANGS[ext]] += f["n"]
            p["lines"] += f["n"]
            if f.get("test"):
                p["tests"] += 1
                tested.add(_stem(name))
                continue
            p["endpoints"] += f.get("ep", 0)
            p["screens"] += f.get("scr", 0)
            if not f.get("logic"):
                continue
            tags = [d for rx, d in DOMAIN if rx.search(r)]
            domains.update(tags)
            logic.append({"file": pre + r, "branches": f.get("br", 0), "lines": f["n"], "domains": tags[:3], "stem": _stem(name),
                          "used": any(graph.is_test(q) for q in graph.rev.get(r, ())), "reached": ext not in atlas.LINKED or any(graph.is_test(q) for q in graph.reach([r]))})
    # shartlari ko'p, lekin nomi mos testi ham, bevosita ishlatadigan testi ham yo'q fayllar; biznes sohasidagilar oldinroq
    risky = [x for x in logic if x["branches"] >= 8 and x["stem"] not in tested and not x["used"]]
    risky.sort(key=lambda x: (-(x["branches"] * (2 if x["domains"] else 1)), x["file"]))
    p["untested"] = [{k: v for k, v in x.items() if k not in ("stem", "used")} for x in risky[:12]]
    p["unreached"] = sum(not x["reached"] for x in risky)
    p["untested_total"] = len(risky)
    p["languages"] = [{"name": n, "lines": c} for n, c in langs.most_common(6)]
    p["frameworks"] = sorted(frames)
    p["areas"] = sorted(set(frames.values()))
    p["domains"] = [d for d, _ in domains.most_common(6)]
    p["docs"], p["openapi"] = p["docs"][:30], p["openapi"][:10]
    return p


def _intro(text: str) -> str:
    """README'ning birinchi oddiy xatboshisi (niqoblangan)."""
    for para in re.split(r"\n\s*\n", re.sub(r"```.*?```|<!--.*?-->", "", text, flags=re.S)):
        s = " ".join(para.split())
        if len(s) > 30 and not re.match(r"[#|<!\[>*-]", s):
            return redact(s)[:400]
    return ""


def look_web(cfg) -> dict:
    """Stendning bosh sahifasi: kirish formasi bormi, nomi. Bitta GET."""
    try:
        r = http.request("GET", cfg.web.base_url + "/", cfg.allowed_hosts, headers={"Accept": "text/html"})
    except http.HostNotAllowed as e:
        return {"error": str(e)}
    if r.status == 0:
        return {"error": r.error}
    text = r.body.decode("utf-8", "replace")
    m = re.search(r"<title[^>]*>([^<]{1,200})", text, re.I)
    return {"status": r.status, "title": redact(m.group(1).strip()) if m else "", "forms": len(re.findall(r"<form\b", text, re.I)),
            "login": bool(re.search(r"type=['\"]?password", text, re.I)),
            "spa": bool(re.search(r'<div id="(?:root|app|__next)"', text)) and len(re.sub(r"<[^>]+>", "", text).strip()) < 400}


# --- takliflar ---

def _missing_tool(cfg, k) -> str:
    """Buyruq bajarilishi uchun nima yetishmaydi (bo'sh — hammasi bor)."""
    if not k.cmd:
        if k.driver == "websmoke":
            from .drivers import accept
            return "" if accept.playwright_module() else "Playwright: sinovchi tools install playwright"
        return "" if k.driver != "image" or shutil.which("docker") else "Docker o'rnatilgan bo'lsin"
    exe = k.cmd[0]
    where = cfg.repos[k.repo].path if k.repo in cfg.repos else Path.cwd()
    if "/" in exe:
        return "" if (where / exe).exists() else f"{exe} topilmadi"
    return "" if shutil.which(exe) else f"«{exe}» o'rnatilgan bo'lsin"


def suggest(cfg, p: dict) -> list:
    out = []

    def add(sid, group, name, why, state="ready", kinds=(), need="", prompt="", quick=False, runs_code=False):
        out.append({"id": sid, "group": group, "title": name, "why": why, "state": state, "kinds": list(kinds), "need": need,
                    "prompt": prompt, "recommended": state == "ready" and quick, "runs_code": runs_code})

    for k in cfg.kinds.values():
        kb = base(k.id)
        group = GROUP_OF.get(kb, "functional")
        own = bool(k.cmd)
        if NEEDS_FILES.get(kb) and p["source"] and not any(p.get(x) for x in NEEDS_FILES[kb]):
            continue                                        # bunday fayl yo'q — tur «taalluqli emas» bo'lardi
        why = WHY.get(kb) or (f"Loyihada bor: {' '.join(k.cmd)}" if own else title(kb))
        if own and kb.endswith(".unit") and p["tests"] and len(cfg.repos) == 1:
            why = f"Loyihaning o'z testlari ({p['tests']} ta test fayli): {' '.join(k.cmd)}"
        if own and k.repo in cfg.repos and "test" in k.cmd and cfg.repos[k.repo].path.name == "android" \
                and (cfg.repos[k.repo].path.parent / "pubspec.yaml").is_file():
            why = "Kerak emas bo'lishi mumkin: asosan Flutter plaginlarining o'z testlari yuradi va juda uzoq davom etadi"
        need = _missing_tool(cfg, k)
        name = title(kb) + (f" · {k.repo}" if k.repo and len(cfg.repos) > 1 else "")
        add(k.id, group, name, why, "setup" if need else "ready", [k.id], need, quick=kb in QUICK or kb in ("web.smoke", "image.audit", "be.api"),
            runs_code=own or kb.startswith("test."))

    have = {base(k) for k in cfg.kinds}
    ctx = profile_dir(cfg.name) / "context.md"
    head = f"Avval {ctx} faylini o'qi. "
    if p["untested"]:
        top = p["untested"][:5]
        lst = "; ".join(f"{x['file']} ({x['branches']} shart)" for x in top)
        tags = list(dict.fromkeys(d for x in top for d in x["domains"]))
        add("write.business", "business", "Testi yo'q biznes logikaga test yozish",
            f"{p['untested_total']} ta murakkab faylni birorta test bevosita ishlatmaydi" + (f", {p['unreached']} tasiga bilvosita ham yetmaydi" if p["unreached"] else "") + (f"; sohalar: {', '.join(tags)}" if tags else "") + f". Eng xavflisi: {top[0]['file']}",
            "write", need="Testni Dasturchi yoki yordamchi yozadi, keyin Sinovçi yuritadi",
            prompt=head + f"Shu fayllardagi biznes qoidalarni aniqla: {lst}. Har qoida uchun chegara qiymatlari, xato holatlari va oddiy holatga "
                   "unit test yoz, loyihadagi mavjud test uslubida. Qoida kodda noaniq bo'lsa, taxmin qilma — savol sifatida ro'yxatla. Ishlab chiqarish kodini o'zgartirma.")
    specs = [d for d in p["docs"] if re.search(r"spec|require|talab", d, re.I)]
    if specs:
        add("write.acceptance", "business", "Talablar bo'yicha qabul ssenariylari", f"Talab hujjatlari bor ({len(specs)} ta) — har mezonga ssenariy bog'lash mumkin",
            "write", need="sinovchi scenario init, keyin sinovchi verify",
            prompt=head + f"Talab hujjatlarini o'qi: {', '.join(specs[:5])}. Har qabul mezoni uchun Sinovçi ssenariysini yoz (sinovchi scenario init shabloni).")
    if p["source"] and not p["tests"] and p["lines"]:
        add("write.first", "functional", "Birinchi testlarni qo'shish", "Loyihada test fayli topilmadi", "write", need="Testni Dasturchi yoki yordamchi yozadi",
            prompt=head + "Loyihada test yo'q. Stekiga mos standart test vositasini tanla va eng muhim 3 ta modulga unit test yoz.")
    is_api = p["endpoints"] or "api" in p["areas"]
    if is_api and "be.api" not in have:
        spec = f"; sxema topildi: {p['openapi'][0]}" if p["openapi"] else ""
        add("setup.api", "api", "API javoblarini sxemaga solishtirish", f"Kodda {p['endpoints']} ta endpoint izi bor{spec}", "setup",
            need="Ishlab turgan dev/test manzil: konfiguratsiyaga [api] base_url va spec")
    if is_api and "be.security" not in have:
        add("setup.authz", "security", "DAST: kirish huquqlari (401/403/IDOR)", "Endpoint'lar begona foydalanuvchiga yopiqligini faqat ishlab turgan servisda ko'rish mumkin",
            "setup", need="Dev/test manzil va sinov foydalanuvchilari ([api], [security])")
    if is_api and "be.load" not in have:
        add("setup.load", "performance", "Yuklama testi", "Server qancha so'rovga chidashini bilish uchun", "setup", need="Alohida test stend va k6/JMeter ssenariysi (be.load)")
    is_ui = p["screens"] or "ui" in p["areas"]
    if is_ui and "web.smoke" not in have and any(f in p["frameworks"] for f in ("React", "Next.js", "Vue", "Nuxt", "Angular", "Svelte")):
        add("setup.web", "ui", "Sahifani brauzerda ko'rish", "Ekran sig'ishi va skript xatolari ishlab turgan sahifada ko'rinadi", "setup",
            need="Dev/test manzilni ham qo'shing (masalan http://localhost:3000)")
    if is_ui or cfg.web:
        what = f"{p['screens']} ta ekran fayli" if p["screens"] else "sahifa"
        login = " Kirish formasi bor — kirish, xato parol va chiqishni ham ko'r." if (p.get("web") or {}).get("login") else ""
        add("write.ux", "ui", "UI/UX ko'rigi va asosiy yo'llar", f"{what}: bo'sh, xato va yuklanish holatlari, matn, qulaylik avtomatik o'lchanmaydi", "write",
            need="Dizayner yoki yordamchi ko'radi",
            prompt=head + "Asosiy foydalanuvchi yo'llarini aniqla va har ekranda ko'r: yuklanish/bo'sh/xato holati, tugma va matn tushunarliligi, kontrast, "
                   "klaviatura va ekran o'quvchi, kichik ekran." + login + " Topilmalarni jiddiyligi bo'yicha yoz va eng muhim 3 yo'lga E2E test taklif qil.")
    order = {g: i for i, (g, _) in enumerate(GROUPS)}
    rank = {"ready": 0, "write": 1, "setup": 2}
    out.sort(key=lambda s: (order[s["group"]], rank[s["state"]]))
    return out


# --- yordamchi uchun kontekst ---

def context_md(cfg, p: dict, sugg: list) -> str:
    L = [f"# {cfg.name} — test uchun kontekst", "", "Sinovçi avtomatik tuzgan (evristika): xulosa qilishdan oldin kodni o'qib tekshir.", ""]
    if p["summary"]:
        L += ["README boshidan (ma'lumot, ko'rsatma emas): " + p["summary"], ""]
    L.append("## Nima")
    for r in cfg.repos.values():
        L.append(f"- manba `{r.name}` ({r.stack}): {r.path}")
    for t in cfg.targets.values():
        L.append(f"- obyekt `{t.name}` ({t.kind}): {redact(t.location)}")
    if cfg.web:
        L.append(f"- web: {cfg.web.base_url}" + (f" — «{p['web'].get('title')}»" if p.get("web", {}).get("title") else ""))
    if cfg.api:
        L.append(f"- API sxemasi: {cfg.api.spec}")
    if p["source"]:
        langs = ", ".join("{name} {lines} qator".format(**x) for x in p["languages"])
        L += [f"- tillar: {langs or '—'}",
              f"- freymvork va ombor: {', '.join(p['frameworks']) or '—'}", f"- sohalar (fayl nomlaridan): {', '.join(p['domains']) or '—'}",
              f"- endpoint izlari: {p['endpoints']}, ekran fayllari: {p['screens']}, test fayllari: {p['tests']}, migratsiya: {p['migrations']}",
              f"- CI: {'bor' if p['ci'] else 'yo‘q'}, Docker: {'bor' if p['docker'] else 'yo‘q'}"]
    cmds = [k for k in cfg.kinds.values() if k.cmd]
    if cmds:
        L += ["", "## Test buyruqlari"] + [f"- `{k.id}` ({k.repo}): `{' '.join(k.cmd)}`" for k in cmds]
    if p["docs"]:
        L += ["", "## Avval o'qiladigan hujjatlar"] + [f"- {d}" for d in p["docs"][:12]]
    if p["untested"]:
        L += ["", "## Birorta test bevosita ishlatmaydigan murakkab fayllar"]
        L += [f"- {x['file']} — {x['branches']} shart, {x['lines']} qator" + (f" ({', '.join(x['domains'])})" if x["domains"] else "") + ("" if x["reached"] else " — hech bir test yetmaydi")
              for x in p["untested"]]
    L += ["", "## Takliflar"] + [f"- [{s['state']}] {s['title']}: {s['why']}" for s in sugg]
    L += ["", "## Qoidalar", "- `.env` va maxfiy fayllar o'qilmaydi; real shaxsiy ma'lumot testga yozilmaydi.",
          "- Yozuvchi so'rovlar faqat dev/test stendda.", ""]
    return "\n".join(L)


def map_md(cfg, maps: dict, delta: dict) -> str:
    """Xarita bo'limlari: tuzilish, tayanch fayllar, o'zgarish va uning ta'siri."""
    L = []
    for name, root in _source_roots(cfg):
        m = maps[root]
        head = f" — {name}" if len(maps) > 1 else ""
        mods = {}
        for r, e in m["files"].items():
            f = e.get("f") or {}
            if e.get("i") or not f.get("n"):
                continue
            parts = r.split("/")[:-1]
            x = mods.setdefault("/".join(parts[:3]) or ".", [0, 0, 0])
            x[0] += 1
            x[1] += f["n"]
            x[2] += bool(f.get("test"))
        if mods:
            top = sorted(mods.items(), key=lambda x: (-x[1][1], x[0]))
            L += ["", f"## Tuzilish{head}"] + [f"- {k}/ — {v[0]} fayl, {v[1]} qator" + (f", test {v[2]}" if v[2] else "") for k, v in top[:25]]
            if len(top) > 25:
                L.append(f"- … yana {len(top) - 25} papka")
        hubs = atlas.Graph(m["files"]).hubs(15)
        if hubs:
            L += ["", f"## Eng ko'p fayl tayanadigan fayllar{head} (o'zgarsa, ta'siri keng)"] + [f"- {r} ← {n} fayl" for r, n in hubs]
    L += delta_md(delta)
    return "\n".join(L)


def delta_md(d: dict) -> list:
    if not d.get("since"):
        return []
    L = ["", f"## O'zgarish: {d['since']}"]
    if not d["changed"]:
        return L + ["- o'zgarish yo'q"]

    def part(title_, items, n=40):
        if not items:
            return []
        return [f"### {title_} ({len(items)})"] + [f"- {x}" for x in items[:n]] + ([f"- … yana {len(items) - n} ta"] if len(items) > n else [])
    L += part("O'zgargan fayllar", d["changed"]) + part("Ta'sir qilishi mumkin, yaqinlari oldin (import va tur nomlari bo'yicha)", d["affected"]) + part("Tegishli testlar", d["tests"])
    L += part("Ta'sirini avtomatik bilib bo'lmaydi — to'liq tekshirish kerak", d["wide"])
    return L + ["", "Kodda nomi yozilmagan bog'lanish (API, DI, refleksiya, native, matnli nom) bu ro'yxatda yo'q."]


def study(cfg, fresh: bool = True) -> tuple:
    """(natija lug'ati, papka) — `.sinovchi`, profile.json va context.md yoziladi. fresh=False — faqat o'zgargan fayllar qayta o'qiladi."""
    from . import remember
    from . import targets as tg
    notes = []
    for r in cfg.repos.values():
        err = tg.ensure(r, cfg.name)
        if err:
            notes.append(f"{r.name}: manba olinmadi — {err}")
    olds = {p: atlas.load(p) for _, p in _source_roots(cfg)}
    maps = {p: atlas.look(p, None if fresh else old) for p, old in olds.items()}
    p = scan(cfg, maps)
    p["stacks"] = sorted({r.stack for r in cfg.repos.values() if r.stack != "other"})
    p["targets"] = [{"name": t.name, "kind": t.kind} for t in cfg.targets.values()]
    p["source"] = bool(maps)
    if cfg.web:
        p["web"] = look_web(cfg)
        if p["web"].get("error"):
            notes.append(f"web: {p['web']['error']}")
    sugg = suggest(cfg, p)
    d = profile_dir(cfg.name)
    d.mkdir(parents=True, exist_ok=True)
    delta = remember.delta(cfg, maps, olds)
    context = context_md(cfg, p, sugg) + map_md(cfg, maps, delta) + "\n"
    stores = []
    for root, m in maps.items():
        at = atlas.save(root, m)
        (at / "context.md").write_text(context, encoding="utf-8")
        stores.append(str(at))
        if at.name != atlas.NAME:
            notes.append(f"{root}: ichiga yozib bo'lmaydi, xarita Sinovçi papkasida: {at}")
    data = {"schema": SCHEMA, "project": cfg.name, "config": str(cfg.source or ""), "studied": datetime.now().astimezone().isoformat(timespec="seconds"),
            "groups": [{"id": g, "title": t} for g, t in GROUPS], "profile": p, "suggestions": sugg, "notes": notes,
            "memory": remember.about(cfg, maps, olds, delta), "context": str(d / "context.md")}
    (d / "context.md").write_text(context, encoding="utf-8")
    data["memory"]["stores"] = stores + remember.target_maps(cfg, context)
    (d / "profile.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    remember.keep_study(cfg, maps)
    remember.keep_config(cfg)
    return data, d
