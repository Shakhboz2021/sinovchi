"""O'rganish: loyihani o'qib profil, yordamchi uchun qisqa kontekst va «nimani test qilish» takliflarini tuzadi.

Faqat o'qiydi: kod, build va testlar ishga tushirilmaydi, hech narsa tashqariga yuborilmaydi (web manzil bo'lsa —
o'sha stendning bosh sahifasiga bitta GET). `.env` o'qilmaydi. Natija:
`<data_dir>/profiles/<loyiha>/profile.json` (ilova va skriptlar uchun) va `context.md` (yordamchi uchun).
"""
import json
import re
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path

from . import http, paths
from .drivers.anyinput import TEXT_LIMIT, _decode, is_env, list_files, rel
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
    "be.api": "Javoblar OpenAPI sxemasiga mosligi",
}
GROUP_OF = {"be.api": "api", "mob.contract": "api", "be.load": "performance", "be.security": "security", "app.audit": "security",
            "bin.audit": "security", "image.audit": "security", "src.secrets": "security", "sec.sast": "security", "sec.deps": "security", "sec.dast": "security",
            "web.smoke": "ui", "web.e2e": "ui", "mob.widget": "ui", "mob.golden": "ui", "mob.e2e": "ui", "mob.i18n": "ui",
            "src.inventory": "quality", "src.formats": "quality", "be.static": "quality", "mob.static": "quality", "web.static": "quality"}
QUICK = {"src.inventory", "src.formats", "src.secrets", "sec.sast", "sec.deps", "app.audit", "bin.audit"}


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


def scan(cfg) -> dict:
    langs, frames, domains = Counter(), {}, Counter()
    p = {"files": 0, "lines": 0, "tests": 0, "endpoints": 0, "screens": 0, "docs": [], "openapi": [], "ci": False, "docker": False,
         "migrations": 0, "locks": [], "summary": "", "complete": True}
    logic, tested = [], set()
    roots = _source_roots(cfg)
    for rname, root in roots:
        pre = f"{rname}/" if len(roots) > 1 else ""
        files, full = list_files(root)
        p["complete"] &= full
        for f in files:
            r, ext = rel(f, root), f.suffix.lower()
            if is_env(f) or not f.is_file():
                continue
            p["files"] += 1
            p["ci"] |= bool(CI.search(r))
            p["docker"] |= f.name == "Dockerfile" or bool(re.match(r"(docker-)?compose\.ya?ml$", f.name))
            p["migrations"] += bool(re.search(r"(^|/)(?:migrations?|liquibase|flyway|changelog)/", r, re.I))
            if DOCS.match(r):
                p["docs"].append(pre + r)
            if OPENAPI.search(r):
                p["openapi"].append(pre + r)
            if f.name in ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "Cargo.lock", "go.sum", "pubspec.lock",
                          "Gemfile.lock", "composer.lock", "gradle.lockfile", "Podfile.lock"):
                p["locks"].append(pre + r)
            manifest = f.name in MANIFESTS
            if not manifest and ext not in LANGS and r not in ("README.md", "readme.md"):
                continue
            try:
                text = _decode(f.read_bytes()) if f.stat().st_size <= TEXT_LIMIT else None
            except OSError:
                continue
            if text is None:
                continue
            if manifest:
                for rx, n, area in FRAMEWORKS:
                    if rx.search(text):
                        frames[n] = area
            if r.lower() == "readme.md" and not p["summary"]:
                p["summary"] = _intro(text)
            if ext not in LANGS or GENERATED.search(r):
                continue
            n = text.count("\n") + 1
            langs[LANGS[ext]] += n
            p["lines"] += n
            if TEST.search(r):
                p["tests"] += 1
                tested.add(_stem(f.name))
                continue
            p["endpoints"] += len(ENDPOINT.findall(text))
            screen = bool(SCREEN.search(r))
            p["screens"] += screen
            if ext in NOT_LOGIC or screen:
                continue
            tags = [d for rx, d in DOMAIN if rx.search(r)]
            domains.update(tags)
            code = "\n".join(x for x in text.splitlines() if not re.match(r"\s*(?://|#|\*|/\*)", x))
            logic.append({"file": pre + r, "branches": len(BRANCH.findall(code)), "lines": n, "domains": tags[:3], "stem": _stem(f.name)})
    # testi yo'q (nomi bo'yicha) va shartlari ko'p fayllar; biznes sohasidagilar oldinroq
    risky = [x for x in logic if x["branches"] >= 8 and x["stem"] not in tested]
    risky.sort(key=lambda x: (-(x["branches"] * (2 if x["domains"] else 1)), x["file"]))
    p["untested"] = [{k: v for k, v in x.items() if k != "stem"} for x in risky[:12]]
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
        why = WHY.get(kb) or (f"Loyihada bor: {' '.join(k.cmd)}" if own else title(kb))
        if own and kb.endswith(".unit") and p["tests"] and len(cfg.repos) == 1:
            why = f"Loyihaning o'z testlari ({p['tests']} ta test fayli): {' '.join(k.cmd)}"
        if own and k.repo in cfg.repos and "test" in k.cmd and cfg.repos[k.repo].path.name == "android" \
                and (cfg.repos[k.repo].path.parent / "pubspec.yaml").is_file():
            why = "Kerak emas bo'lishi mumkin: asosan Flutter plaginlarining o'z testlari yuradi va juda uzoq davom etadi"
        need = _missing_tool(cfg, k)
        name = title(kb) + (f" · {k.repo}" if k.repo and len(cfg.repos) > 1 else "")
        add(k.id, group, name, why, "setup" if need else "ready", [k.id], need, quick=kb in QUICK or kb in ("web.smoke", "image.audit", "be.api"),
            runs_code=own)

    have = {base(k) for k in cfg.kinds}
    ctx = profile_dir(cfg.name) / "context.md"
    head = f"Avval {ctx} faylini o'qi. "
    if p["untested"]:
        top = p["untested"][:5]
        lst = "; ".join(f"{x['file']} ({x['branches']} shart)" for x in top)
        tags = list(dict.fromkeys(d for x in top for d in x["domains"]))
        add("write.business", "business", "Testi yo'q biznes logikaga test yozish",
            f"{p['untested_total']} ta murakkab faylga nomi mos test topilmadi" + (f"; sohalar: {', '.join(tags)}" if tags else "") + f". Eng xavflisi: {top[0]['file']}",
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
        L += ["", "## Testi topilmagan murakkab fayllar (nomi bo'yicha)"]
        L += [f"- {x['file']} — {x['branches']} shart, {x['lines']} qator" + (f" ({', '.join(x['domains'])})" if x["domains"] else "") for x in p["untested"]]
    L += ["", "## Takliflar"] + [f"- [{s['state']}] {s['title']}: {s['why']}" for s in sugg]
    L += ["", "## Qoidalar", "- `.env` va maxfiy fayllar o'qilmaydi; real shaxsiy ma'lumot testga yozilmaydi.",
          "- Yozuvchi so'rovlar faqat dev/test stendda.", ""]
    return "\n".join(L)


def study(cfg, fresh: bool = True) -> tuple:
    """(natija lug'ati, papka) — profile.json va context.md yoziladi. fresh=False — git o'zgarmagan bo'lsa, eslab qolingani olinadi."""
    from . import remember
    from . import targets as tg
    notes = []
    for r in cfg.repos.values():
        err = tg.ensure(r, cfg.name)
        if err:
            notes.append(f"{r.name}: manba olinmadi — {err}")
    now, before = remember.states(cfg), (remember.read(cfg.name).get("study") or {}).get("state")
    p = None if fresh else remember.cached_scan(cfg, now)
    cached = p is not None
    if not cached:
        p = scan(cfg)
        remember.keep_scan(cfg, now, p)
    p["stacks"] = sorted({r.stack for r in cfg.repos.values() if r.stack != "other"})
    p["targets"] = [{"name": t.name, "kind": t.kind} for t in cfg.targets.values()]
    remember.keep_config(cfg)
    p["source"] = bool(_source_roots(cfg))
    if cfg.web:
        p["web"] = look_web(cfg)
        if p["web"].get("error"):
            notes.append(f"web: {p['web']['error']}")
    sugg = suggest(cfg, p)
    d = profile_dir(cfg.name)
    d.mkdir(parents=True, exist_ok=True)
    data = {"schema": SCHEMA, "project": cfg.name, "config": str(cfg.source or ""), "studied": datetime.now().astimezone().isoformat(timespec="seconds"),
            "groups": [{"id": g, "title": t} for g, t in GROUPS], "profile": p, "suggestions": sugg, "notes": notes, "memory": remember.about(cfg, now, cached, before), "context": str(d / "context.md")}
    (d / "context.md").write_text(context_md(cfg, p, sugg), encoding="utf-8")
    (d / "profile.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return data, d
