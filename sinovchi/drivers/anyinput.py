"""Har qanday kirish uchun bazaviy tekshiruvlar: tarkib (inventory), sirlar (secrets), formatlar (formats).

Faqat o'qiydi: tekshirilayotgan kod ishga tushirilmaydi. Topilgan sir yoki shaxsiy ma'lumotning qiymati hech qayerga
yozilmaydi — faqat turi va joyi (fayl:qator). `.env` fayllarining ichi umuman o'qilmaydi.
Topilma: (daraja: error|warning|info, qoida, joy, xabar).
"""
import ast
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tomllib
import warnings
import xml.parsers.expat
import zipfile
from collections import Counter
from datetime import date
from functools import lru_cache
from pathlib import Path

from ..redact import luhn_ok, redact
from ..results import MSG_LIMIT, Case

MAX_FILES = 50_000
TEXT_LIMIT = 2 * 1024 ** 2           # bundan katta matn fayli sirlar uchun o'qilmaydi (natijada aytiladi)
ZIP_LIMIT = 300 * 1024 ** 2
BIG = 50 * 1024 ** 2
MAX_CASES = 200
SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", "build", "target", "dist", ".dart_tool", ".gradle", ".idea", "Pods",
             "__pycache__", ".sinovchi", ".venv", "venv", ".build", "DerivedData", ".next", ".tox", ".mypy_cache", ".ruff_cache"}
SAMPLE_DIR = re.compile(r"(^|/)[^/]*\b_*(tests?|specs?|fixtures?|mocks?|examples?|samples?|demos?|testdata|docs?)_*\b[^/]*/|^t/", re.I)      # t/ — Perl testlari
SAMPLE_FILE = re.compile(r"(^|[/_.-])(tests?|spec|fixtures?|mocks?|example|sample)[_.-][^/]*$|[_.-](tests?|spec|example|sample)\.[^/]*$", re.I)
ZIP_EXT = {".zip", ".jar", ".war", ".ear", ".aar", ".apk", ".aab", ".ipa", ".whl", ".docx", ".xlsx", ".pptx", ".epub"}


# --- fayllar ro'yxati ---

def _git_files(root: Path):
    """Git repo ildizi bo'lsa: kuzatiladigan + e'tiborsiz qoldirilmagan fayllar. Aks holda None."""
    if not (root / ".git").exists():
        return None
    p = subprocess.run(["git", "-C", str(root), "ls-files", "-co", "--exclude-standard", "-z"], capture_output=True)
    if p.returncode != 0:
        return None
    return sorted({root / os.fsdecode(f) for f in p.stdout.split(b"\0") if f})


def list_files(root: Path) -> tuple:
    """(fayllar, to'liqmi). Bitta fayl ham bo'lishi mumkin."""
    if not root.is_dir():
        return ([root] if root.exists() else []), True
    files = _git_files(root)
    if files is None:
        files = []
        for d, dirs, names in os.walk(root):
            dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
            files += [Path(d) / n for n in sorted(names)]
            if len(files) > MAX_FILES:
                break
    return files[:MAX_FILES], len(files) <= MAX_FILES


def is_env(p: Path) -> bool:
    n = p.name.lower()
    return n == ".env" or (n.startswith(".env.") and not re.search(r"[.-](?:example|sample|template|dist|demo)(?:[.-]|$)", n))


def is_sample(where: str) -> bool:
    """Test, namuna yoki hujjat fayli — topilma darajasi bir pog'ona past."""
    where = where.replace("!", "/")
    return bool(SAMPLE_DIR.search(where) or SAMPLE_FILE.search(where))


def rel(p: Path, root: Path) -> str:
    try:
        return p.relative_to(root).as_posix() if root.is_dir() else p.name
    except ValueError:
        return p.name


def roots(ctx) -> list:
    """[(nom, yo'l)] — tekshiriladigan papka va fayllar. Boshqa repo ichidagi repo (monorepo) ikki marta olinmaydi."""
    if ctx.repo:
        names = {ctx.repo}
    else:
        names = set(ctx.repos) | set(ctx.targets)
    out = [(n, Path(p)) for n, p in ctx.repos.items() if n in names]
    paths = [p for _, p in out]
    out = [(n, p) for n, p in out if not any(p != q and p.is_relative_to(q) for q in paths)]
    out += [(n, Path(t["location"]).expanduser()) for n, t in ctx.targets.items() if n in names and t["kind"] != "image"]
    return out


# --- natija ---

def human(n: float) -> str:
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


def to_cases(found: list, info: str, fail_on: str = "error") -> tuple:
    """error → yiqildi, warning → «o'tkazildi» (fail_on = warning bo'lsa yiqiladi), info → faqat matnda."""
    bad = {"error"} if fail_on == "error" else {"error", "warning"}
    order = {"error": 0, "warning": 1, "info": 2}
    found = sorted(found, key=lambda f: order[f[0]])
    n = Counter(f[0] for f in found)
    cases, notes = [], []
    for sev, rule, where, msg in found:
        if sev == "info":
            notes.append(f"{rule} @ {where}: {msg}")
            continue
        if len(cases) < MAX_CASES:
            cases.append(Case(name=redact(f"{rule} @ {where}")[:300], message=redact(msg)[:MSG_LIMIT],
                              status="failed" if sev in bad else "skipped"))
    if n["error"] + n["warning"] > MAX_CASES:
        notes.insert(0, f"faqat birinchi {MAX_CASES} ta topilma ko'rsatildi")
    cases.append(Case(name="ma'lumot", classname="info", status="passed",
                      message=redact("\n".join([info] + notes))[:MSG_LIMIT]))
    return cases, f"xato {n['error']}, ogohlantirish {n['warning']}, ma'lumot {n['info']}"


def _each(ctx, fn) -> tuple:
    found, infos, count = [], [], 0
    items = roots(ctx)
    for name, root in items:
        prefix = f"{name}/" if len(items) > 1 else ""
        if not root.exists():
            found.append(("error", "topilmadi", name, f"yo'l mavjud emas: {root}"))
            continue
        got, info, n = fn(root)
        count += n
        if root.is_file():                               # aniq shu fayl so'ralgan — nomi «test» bo'lsa ham jiddiy
            got = [("error" if s == "warning" and r in STRICT else s, r, w, m) for s, r, w, m in got]
        found += [(s, r, prefix + w, m) for s, r, w, m in got]
        infos.append(prefix + info if prefix else info)
    if not items:
        return [], "tekshiriladigan papka yoki fayl yo'q"
    if not count and not found:                          # hech narsa tekshirilmagan — «o'tdi» deyilmaydi
        return {"status": "not_applicable", "message": "bu turdagi tekshiriladigan fayl yo'q"}
    return to_cases(found, "\n".join(infos), ctx.fail_on)


# --- inventory ---

def inventory(root: Path) -> tuple:
    files, full = list_files(root)
    found, sizes, exts = [], [], Counter()
    for f in files:
        r = rel(f, root)
        if f.is_symlink() and not f.exists():
            found.append(("warning", "uzilgan-symlink", r, "symlink mavjud bo'lmagan joyga ko'rsatadi"))
            continue
        try:
            size = f.stat().st_size if f.is_file() else 0
        except OSError:
            continue
        sizes.append((size, r))
        exts[f.suffix.lower() or "(kengaytmasiz)"] += 1
        if size > BIG and root.is_dir():
            found.append(("warning", "katta-fayl", r, f"{human(size)} — manba ichida 50 MB dan katta fayl"))
        if f.name in (".DS_Store", "Thumbs.db"):
            found.append(("info", "keraksiz-fayl", r, "OS yaratgan fayl"))
    if root.is_dir() and not sizes:
        found.append(("warning", "bo'sh", root.name, "papkada tekshiriladigan fayl yo'q"))
    total = sum(s for s, _ in sizes)
    info = [f"fayllar: {len(sizes)}{'' if full else '+ (chegaraga yetdi)'}, hajm: {human(total)}",
            "turlari: " + ", ".join(f"{e} {n}" for e, n in exts.most_common(8))]
    if root.is_file():
        if total == 0:
            found.append(("warning", "bo'sh", root.name, "fayl bo'sh"))
        with root.open("rb") as fh:
            info.append("sha256: " + hashlib.file_digest(fh, "sha256").hexdigest())
    elif sizes:
        info.append("eng kattalari: " + ", ".join(f"{r} ({human(s)})" for s, r in sorted(sizes, reverse=True)[:3]))
    return found, "\n".join(info), 1


# --- secrets ---

TOKENS = [
    ("maxfiy-kalit", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED |PGP )?PRIVATE KEY")),
    ("aws-kalit", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})")),
    ("gitlab-token", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}")),
    ("slack-token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{20,}")),
    ("google-kalit", re.compile(r"\bAIza[A-Za-z0-9_-]{35}\b")),
    ("stripe-kalit", re.compile(r"\b[sr]k_live_[A-Za-z0-9]{20,}")),
    ("telegram-bot", re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{33}\b")),
    ("npm-token", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{16,}")),
]
URL_CRED = re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s:@'\"<>{}$]+:([^/\s:@'\"<>{}$]{4,})@")
RESERVED = re.compile(r"(?i)(?:[\w-]+\.)*(?:example(?:\.(?:com|net|org))?|test|invalid|localhost)(?=[:/?#'\"\s]|$)|127\.0\.0\.1\b")      # RFC 2606, 6761: haqiqiy server emas
ASSIGN = re.compile(r"""(?i)["']?\b[\w.-]*(password|passwd|secret|api[_-]?key|access[_-]?key|private[_-]?key|token)["']?"""
                    r"""\s*(?::|=|=>|:=)\s*["']([^"'\s]{8,})["']""")
PLACEHOLDER = re.compile(r"(?i)example|changeme|change_me|placeholder|dummy|sample|your|xxx|\*\*\*|\.\.\.|<|\$\{|\{\{|%\(|"
                         r"^test|^fake|redacted|yashirildi|password|secret|^null$|^none$|^true$|^false$|^env[.:]|process\.env")
PASSPORT = re.compile(r"\b[A-Z]{2}\d{7}\b")
PHONE = re.compile(r"(?<![\d+])\+998[\s-]?\(?\d{2}\)?[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}(?!\d)")
PINFL = re.compile(r"(?<![\w.])[1-6]\d{13}(?![\w.])")
CARD = re.compile(r"(?<![\w.])(?:8600|9860|4\d{3}|5[1-5]\d{2})(?:[ -]?\d{4}){3}(?![\w.])")
KEY_FILES = re.compile(r"(?i)(^id_(rsa|dsa|ecdsa|ed25519)$|\.(p12|pfx|jks|keystore|mobileprovision|kdbx)$)")
STRICT = {n for n, _ in TOKENS} | {"url-parol", "format-xato", "merge-konflikt"}
ADVICE = "Sirni bekor qiling (rotate), koddan olib tashlang va muhit o'zgaruvchisi yoki sir omboriga ko'chiring."


def entropy(s: str) -> float:
    return -sum(c / len(s) * math.log2(c / len(s)) for c in Counter(s).values()) if s else 0.0


def _pinfl(d: str) -> bool:
    """1-raqam — asr va jins, 2–7 — tug'ilgan sana (kkoyyy). Sana noto'g'ri bo'lsa — oddiy son."""
    try:
        date({1: 1800, 2: 1800, 3: 1900, 4: 1900, 5: 2000, 6: 2000}[int(d[0])] + int(d[5:7]), int(d[3:5]), int(d[1:3]))
    except ValueError:
        return False
    return len(set(d)) > 4


def scan_line(line: str, generic: bool = True) -> list:
    """[(daraja, qoida)] — bitta qator. generic=False: faqat aniq token naqshlari (binary ichidagi matn uchun)."""
    out = [("error", n) for n, rx in TOKENS if rx.search(line)]
    if not generic:
        return out
    m = URL_CRED.search(line)
    if m and not PLACEHOLDER.search(m.group(1)) and not RESERVED.match(line[m.end():]):
        out.append(("error", "url-parol"))
    if not out:
        for m in ASSIGN.finditer(line):
            v = m.group(2)
            if not PLACEHOLDER.search(v) and entropy(v) >= 3.0 and re.search(r"\d", v) and re.search(r"[A-Za-z]", v):
                out.append(("warning", "qattiq-yozilgan-sir"))
                break
    if PASSPORT.search(line):
        out.append(("warning", "pasport"))
    if PHONE.search(line):
        out.append(("warning", "telefon"))
    if any(_pinfl(m.group(0)) for m in PINFL.finditer(line)):
        out.append(("warning", "pinfl"))
    if any(luhn_ok(re.sub(r"\D", "", m.group(0))) for m in CARD.finditer(line)):
        out.append(("warning", "karta"))
    return out


# Firebase mijoz sozlamasi: undagi kalit ilova bilan tarqaladi, sir emas (himoyasi — konsoldagi cheklov va qoidalar)
FIREBASE = re.compile(r"(^|[/!])(?:google-services[^/]*\.json|GoogleService-Info[^/]*\.plist|firebase_options[^/]*\.dart)$")


def scan_text(text: str, where: str) -> list:
    """Bitta fayl: har qoida uchun bitta topilma (birinchi joyi va qolgan qatorlari). Namuna fayllarda — ogohlantirish."""
    hits = {}
    for n, line in enumerate(text.splitlines(), 1):
        if len(line) > 20_000:
            line = line[:20_000]
        for sev, rule in scan_line(line):
            hits.setdefault((sev, rule), []).append(n)
    sample = is_sample(where)
    out = []
    for (sev, rule), ns in hits.items():
        pii = rule in ("pasport", "telefon", "pinfl", "karta")
        if sample:
            sev = "info" if sev == "warning" else "warning"
        msg = ("Shaxsiy ma'lumotga o'xshash qiymat. Haqiqiy bo'lsa — sintetik qiymatga almashtiring." if pii else ADVICE)
        if rule == "google-kalit" and FIREBASE.search(where):
            sev, msg = "info", "Firebase mijoz kaliti — sir emas; Google Cloud konsolida ilova va API bo'yicha cheklangan bo'lsin."
        more = f" Qatorlar: {', '.join(map(str, ns[:10]))}{' …' if len(ns) > 10 else ''}." if len(ns) > 1 else ""
        out.append((sev, rule, f"{where}:{ns[0]}", msg + more + (" (test/namuna fayli)" if sample else "")))
    return out


def _tracked(root: Path, p: Path) -> bool:
    return subprocess.run(["git", "-C", str(root), "ls-files", "--error-unmatch", "--", str(p)],
                          capture_output=True).returncode == 0


def _zip_texts(p: Path):
    """Arxiv ichidagi kichik matn fayllari: (ichki yo'l, matn)."""
    with zipfile.ZipFile(p) as z:
        budget = 100 * 1024 ** 2
        for i in z.infolist()[:MAX_FILES]:
            if i.is_dir() or i.file_size > TEXT_LIMIT or i.flag_bits & 1 or is_env(Path(i.filename)):
                continue
            budget -= i.file_size
            if budget < 0:
                return
            t = _decode(z.read(i))
            if t is not None:
                yield i.filename, t


def _decode(b: bytes):
    if b"\0" in b[:8192]:
        return None
    try:
        return b.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def secrets(root: Path) -> tuple:
    files, full = list_files(root)
    is_git = root.is_dir() and (root / ".git").exists()
    found, scanned, large, envs = [], 0, 0, 0
    symfony = (root / "symfony.lock").is_file()
    for f in files:
        r = rel(f, root)
        if is_env(f):
            envs += 1
            if is_git and _tracked(root, f):
                usual = symfony and not f.name.endswith(".local")      # Symfony sirsiz standart qiymatlarni shu fayllarda saqlaydi, sirlar .env.local da
                found.append(("warning" if usual or is_sample(r) else "error", "env-git'da", r,
                              ".env git'da kuzatilyapti (ichi o'qilmadi). " + ("Symfony'da bu odatiy, lekin ichida haqiqiy sir bo'lmasin." if usual else
                              "`git rm --cached`, .gitignore va ichidagi sirlarni almashtirish kerak.")))
            continue
        if KEY_FILES.search(f.name):
            found.append(("info" if is_sample(r) else "warning", "kalit-fayli", r,
                          "kalit yoki sertifikat ombori manba ichida turibdi"))
            continue
        try:
            if not f.is_file():
                continue
            size = f.stat().st_size
            if f.suffix.lower() in ZIP_EXT and size <= ZIP_LIMIT and zipfile.is_zipfile(f):
                for inner, text in _zip_texts(f):
                    found += scan_text(text, f"{r}!{inner}")
                scanned += 1
                continue
            if size > TEXT_LIMIT:
                large += 1
                continue
            text = _decode(f.read_bytes())
        except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError):
            continue
        if text is not None:
            scanned += 1
            found += scan_text(text, r)
    info = f"tekshirildi: {scanned} fayl"
    if large:
        info += f"; o'tkazildi: {large} ta katta yoki binary fayl"
    if envs:
        info += f"; .env: {envs} ta (ichi o'qilmadi)"
    if not full:
        info += f"; faqat birinchi {MAX_FILES} fayl"
    return found, info, scanned


# --- formats ---

IMAGES = {".png": (b"\x89PNG",), ".jpg": (b"\xff\xd8",), ".jpeg": (b"\xff\xd8",), ".gif": (b"GIF8",), ".webp": (b"RIFF",)}
XML_EXT = {".xml", ".svg", ".plist", ".xsd", ".xsl", ".storyboard", ".xib"}
JSONC = re.compile(r"(^|/)(tsconfig|jsconfig)[^/]*\.json$|(^|/)\.(?:vscode|fleet)/|\.eslintrc|devcontainer\.json$")
CONFLICT = re.compile(r"^<<<<<<< .*?^=======$.*?^>>>>>>> ", re.S | re.M)
NEW_BASH = re.compile(r"\[\[ -v |declare -[gAn]|\b(?:mapfile|readarray)\b|\$\{\w+(?:\^\^?|,,?|@[QEPAa])\}|\|&|;;&|\bcoproc\b")      # bash 4+, macOS'dagi 3.2 tanimaydi
SHELL_BANG = re.compile(r"^#!.*\b(zsh|fish|csh|tcsh|ksh)\b")


def _tool(cmd: list) -> str:
    """Sintaksis tekshiruvchi (kodni bajarmaydi). Xato matni yoki ""."""
    env = {k: v for k, v in os.environ.items() if k not in ("BASH_ENV", "ENV", "NODE_OPTIONS")}
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL, env=env, errors="replace")
    except subprocess.TimeoutExpired:
        return ""
    if p.returncode == 0:
        return ""
    lines = [x for x in p.stderr.splitlines() if x.strip()]
    return next((x for x in lines if "Error" in x or "syntax" in x), lines[0] if lines else f"kod {p.returncode}").replace(cmd[-1], Path(cmd[-1]).name)[:400]


@lru_cache(maxsize=4)
def _old_bash(bash: str) -> bool:
    try:
        v = subprocess.run([bash, "-c", "echo ${BASH_VERSINFO[0]}"], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.TimeoutExpired):
        return True
    return not v.strip().isdigit() or int(v) < 4


def _xml(b: bytes):
    p = xml.parsers.expat.ParserCreate()

    def entity(_name, _param, value, _base, system, *_a):
        if value is None or system or "&" in value or len(value) > 1000:      # tashqi yoki ichma-ich: XXE va «billion laughs»
            raise ValueError("XML tashqi yoki ichma-ich ENTITY e'lon qilgan — xavfsizlik uchun o'qilmadi (CWE-611, CWE-776)")
    p.EntityDeclHandler = entity
    p.Parse(b, True)


def _no_constant(x):
    raise ValueError(f"{x} JSON'da yo'q (RFC 8259)")


def json_twice(raw: bytes) -> list:
    """Bitta obyektda takrorlangan kalitlar: o'quvchi dasturlar turlicha qiymat oladi."""
    twice = []

    def pairs(items):
        twice.extend(k for k, n in Counter(k for k, _ in items).items() if n > 1)
        return None
    json.loads(raw.decode("utf-8-sig"), object_pairs_hook=pairs)
    return list(dict.fromkeys(twice))


def check_format(p: Path, r: str, node: str | None = None, bash: str | None = None):
    """None — tekshirilmaydigan tur; "" — to'g'ri; matn — xato."""
    ext = p.suffix.lower()
    if ext in ZIP_EXT:
        if p.stat().st_size > ZIP_LIMIT:
            return None
        try:
            with zipfile.ZipFile(p) as z:
                if any(i.flag_bits & 1 for i in z.infolist()):
                    return None
                bad = z.testzip()
        except (zipfile.BadZipFile, OSError, EOFError, NotImplementedError, RuntimeError) as e:
            return f"ZIP ochilmadi: {e}"
        return f"ZIP ichida buzuq fayl: {bad}" if bad else ""
    if ext == ".pdf":
        with p.open("rb") as fh:
            head = fh.read(1024)
            fh.seek(max(0, p.stat().st_size - 2048))
            tail = fh.read()
        if b"%PDF-" not in head:
            return "PDF sarlavhasi yo'q"
        return "" if b"%%EOF" in tail else "PDF oxiri (%%EOF) yo'q — fayl chala bo'lishi mumkin"
    if ext in IMAGES:
        with p.open("rb") as fh:
            head = fh.read(8)
        return "" if head.startswith(IMAGES[ext]) else f"mazmuni {ext} emas"
    if p.stat().st_size > 10 * 1024 ** 2:
        return None
    if ext == ".json" and not JSONC.search(r):
        kind = "JSON"
    elif ext in (".toml",) or ext in XML_EXT or ext == ".py":
        kind = ext
    elif ext in (".sh", ".bash") and bash:
        kind = "sh"
    elif ext in (".mjs", ".cjs") and node:
        kind = "js"
    else:
        return None
    raw = p.read_bytes()
    if b"{{" in raw and b"}}" in raw and kind != ".py" or b"{%" in raw or b"<%" in raw and ext not in XML_EXT or re.search(rb"\$(?:if|for|endif|endfor)[($]", raw):
        return None                                      # shablon (Jinja, Helm …)
    if ext in XML_EXT and (raw.startswith(b"bplist") or not re.search(rb"<[A-Za-z_]", re.sub(rb"<!--.*?-->", b"", raw, flags=re.S)) and b"$" in raw):
        return None                                      # binary plist yoki faqat izohdan iborat sarlavha shabloni
    if kind == ".py" and re.match(rb"#!(?!.*python)", raw):
        return None                                      # nomi .py, lekin boshqa tilda (masalan binstub)
    try:
        if kind == "JSON":
            json.loads(raw.decode("utf-8-sig"), parse_constant=_no_constant)
        elif kind == ".toml":
            tomllib.loads(raw.decode("utf-8"))
        elif kind == ".py":
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                ast.parse(raw)
        elif kind == "sh":
            text = raw.decode("utf-8", "replace")
            err = "" if SHELL_BANG.match(text[:200]) else _tool([bash, "-n", str(p)])
            return None if err and NEW_BASH.search(text) and _old_bash(bash) else err
        elif kind == "js":
            return _tool([node, "--check", str(p)])
        else:
            _xml(raw)
    except SyntaxError as e:
        return f"Python sintaksisi: {e.msg} (qator {e.lineno})"
    except (ValueError, xml.parsers.expat.ExpatError, RecursionError, MemoryError) as e:
        return f"{type(e).__name__}: {e}"
    return ""


def formats(root: Path, seen: set | None = None) -> tuple:
    files, _ = list_files(root)
    node, bash = shutil.which("node"), shutil.which("bash")
    found, ok = [], Counter()
    for f in files:
        r = rel(f, root)
        if is_env(f):
            continue
        try:
            if not f.is_file():
                continue
            err = check_format(f, r, node, bash)
            conflict = f.stat().st_size <= TEXT_LIMIT and CONFLICT.search(_decode(f.read_bytes()) or "")
        except OSError:
            continue
        sev = "warning" if is_sample(r) else "error"
        if conflict:
            found.append((sev, "merge-konflikt", r, "git konflikt belgilari (<<<<<<< … >>>>>>>) qolib ketgan"))
        if err:
            found.append((sev, "format-xato", r, err))
        elif err == "":
            ok[f.suffix.lower()] += 1
            if f.suffix.lower() == ".json":
                twice = json_twice(f.read_bytes())
                if twice:
                    found.append(("warning", "json-takror-kalit", r, f"bitta obyektda takrorlangan: {', '.join(twice[:5])} (RFC 8259)"))
                if seen is not None:
                    seen.add("RFC 8259")
    info = f"to'g'ri fayllar: {sum(ok.values())}" + (f" ({', '.join(f'{e} {n}' for e, n in ok.most_common(8))})" if ok else "")
    return found, info, sum(ok.values())


# --- check plaginlari (plugins/any.toml) ---

def check_inventory(ctx):
    return _each(ctx, inventory)


def check_secrets(ctx):
    out = _each(ctx, secrets)
    if not isinstance(out, dict) and out[0]:
        ctx.covers += ["CWE-798", "CWE-359", "CWE-540"]
    return out


def check_formats(ctx):
    seen = set()
    out = _each(ctx, lambda root: formats(root, seen))
    if seen:
        ctx.covers += sorted(seen)
    return out
