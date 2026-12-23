"""SAST: manba kodidagi xavfli naqshlar (faqat o'qiydi). DAST: web stendga faqat GET, faqat [safety] allowed_hosts.

SAST oqim tahlili qilmaydi: naqsh topiladi, haqiqiy zaifmi — odam ko'radi. Shuning uchun aniq xavfli sozlamalargina
xato, qolgani ogohlantirish. DAST hujum qilmaydi: yozuvchi so'rov, brute force va inyeksiya yo'q.
"""
import re
from urllib.parse import urlsplit

from .. import http
from . import rfc
from ..results import Case
from ..standards import RFC_OF, SAST
from .anyinput import TEXT_LIMIT, _decode, _each, is_env, is_sample, list_files, rel

PY, JVM, DART, GO, CS, PHP, SWIFT = (".py",), (".java", ".kt", ".kts"), (".dart",), (".go",), (".cs",), (".php",), (".swift",)
JS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte")
CODE = PY + JVM + DART + GO + CS + PHP + SWIFT + JS + (".rb", ".rs", ".scala")
GENERATED = re.compile(r"\.(g|freezed|gr|config|min|pb|generated)\.[a-z]+$|(^|/)(generated|gen|vendor|third_party)/", re.I)
SQL = r"\b(?:select\s.+?\sfrom|insert\s+into|update\s+\S+\s+set|delete\s+from)\b"

# (qoida, kengaytmalar, naqsh, daraja, tushuntirish)
RULES = [(r, e, re.compile(p, re.I if r == "sql-birlashtirish" else 0), s, m) for r, e, p, s, m in (
    ("tls-tekshiruvsiz", PY, r"\bverify\s*=\s*False\b|_create_unverified_context\(", "error", "TLS sertifikati tekshirilmayapti"),
    ("tls-tekshiruvsiz", JS, r"rejectUnauthorized\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED", "error", "TLS sertifikati tekshirilmayapti"),
    ("tls-tekshiruvsiz", GO, r"InsecureSkipVerify\s*:\s*true", "error", "TLS sertifikati tekshirilmayapti"),
    ("tls-tekshiruvsiz", DART, r"badCertificateCallback\s*=.*(?:=>\s*true|return\s+true)", "error", "Har qanday sertifikat qabul qilinadi"),
    ("tls-tekshiruvsiz", JVM, r"ALLOW_ALL_HOSTNAME_VERIFIER|NoopHostnameVerifier|TrustAllCerts", "error", "Sertifikat yoki host nomi tekshirilmayapti"),
    ("tls-tekshiruvsiz", CS, r"ServerCertificate\w*Callback\s*[+=]+.*(?:=>\s*true|return\s+true)", "error", "Har qanday sertifikat qabul qilinadi"),
    ("kod-bajarish", PY, r"(?<![\w.])(?:eval|exec)\(\s*(?!['\"])[^)\s]", "warning", "eval/exec ga o'zgaruvchi beriladi — kirish ma'lumoti kod bo'lib bajarilishi mumkin"),
    ("kod-bajarish", JS, r"(?<![\w.])eval\(|\bnew Function\(", "warning", "eval/new Function — kirish ma'lumoti kod bo'lib bajarilishi mumkin"),
    ("buyruq-inyeksiya", PY, r"\bshell\s*=\s*True\b|\bos\.system\(\s*(?!['\"][^'\"]*['\"]\s*\))", "warning", "Buyruq shell orqali yuritiladi — argumentlar ro'yxatini ishlating"),
    ("buyruq-inyeksiya", JS, r"\bexec(?:Sync)?\(\s*(?:`[^`]*\$\{|['\"][^'\"]*['\"]\s*\+)", "warning", "Buyruq matni o'zgaruvchidan yig'ilgan — execFile/spawn ishlating"),
    ("buyruq-inyeksiya", JVM, r"getRuntime\(\)\.exec\([^)]*\+", "warning", "Buyruq matni o'zgaruvchidan yig'ilgan — ProcessBuilder ro'yxati bilan bering"),
    ("sql-birlashtirish", CODE, rf"f['\"]+[^'\"]*{SQL}[^'\"]*\{{|['\"`][^'\"`]*{SQL}[^'\"`]*(?:['\"]\s*(?:\+|%\s*[\w(])|\$\{{?\w)", "warning", "SQL matni o'zgaruvchidan yig'ilgan — parametrli so'rov ishlating"),
    ("xavfli-deserializatsiya", PY, r"\bpickle\.loads?\(|\byaml\.load\((?!.*(?:SafeLoader|safe))|\bmarshal\.loads?\(", "warning", "Ishonchsiz ma'lumotda kod bajarilishi mumkin"),
    ("xavfli-deserializatsiya", JVM, r"\bnew ObjectInputStream\(|enableDefaultTyping\(", "warning", "Ishonchsiz ma'lumotda kod bajarilishi mumkin"),
    ("xavfli-deserializatsiya", CS, r"\bnew BinaryFormatter\(", "warning", "BinaryFormatter xavfli, boshqa serializator ishlating"),
    ("xss", JS, r"\.(?:inner|outer)HTML\s*\+?=(?!=)(?!\s*(?:['\"`]{2}|['\"][^'\"$+]*['\"]\s*;?\s*$))|dangerouslySetInnerHTML|\bv-html\s*=|document\.write\(", "warning", "HTML xom holda qo'yiladi — tozalanmagan matn XSS beradi"),
    ("zaif-kripto", CODE, r"DES/|/ECB/|\bMODE_ECB\b|getInstance\(\s*['\"](?:MD5|SHA-?1|DES|RC4)\b|\bhashlib\.(?:md5|sha1)\(|createHash\(\s*['\"](?:md5|sha1)['\"]", "warning", "Zaif algoritm — parol, imzo yoki shifrlash uchun ishlatilmasin"),
    ("zaif-tasodif", CODE, r"(?:token|otp|password|secret|sms_?code|nonce)\w*\s*[:=].*(?:Math\.random\(|\brandom\.(?:random|randint|choice)\(|\bnew Random\(|(?<!\.)\bRandom\(\))", "warning", "Maxfiy qiymat oddiy tasodif generatoridan — kriptografik generator kerak"),
    ("cors-ochiq", CODE, r"allowed_?origins?\W{1,6}['\"]\*['\"]|CORS_ALLOW_ALL_ORIGINS\s*=\s*True|Access-Control-Allow-Origin['\"]?\s*[,:]\s*['\"]\*", "warning", "CORS hammaga ochiq"),
    ("csrf-o'chirilgan", JVM + PY, r"csrf\(\)\.disable\(|csrf\s*\{\s*(?:it\.)?disable\(|csrf\([^)]*disable|@csrf_exempt", "warning", "CSRF himoyasi o'chirilgan — cookie bilan kirish bo'lsa xavfli"),
    ("debug-rejim", PY, r"^\s*DEBUG\s*=\s*True\b|\.run\([^)]*debug\s*=\s*True", "warning", "Debug rejim prod'ga chiqmasin"),
    ("webview", JVM, r"setAllowUniversalAccessFromFileURLs\(\s*true|addJavascriptInterface\(|setWebContentsDebuggingEnabled\(\s*true", "warning", "WebView xavfli sozlamasi"),
    ("jwt-tekshiruvsiz", PY, r"verify_signature['\"]?\s*[:=]\s*False|algorithms\s*=\s*\[?\s*['\"]none['\"]", "error", "JWT imzosi tekshirilmayapti yoki alg=none ruxsat etilgan"),
    ("jwt-tekshiruvsiz", JS, r"algorithms?['\"]?\s*:\s*\[?\s*['\"]none['\"]|ignoreExpiration\s*:\s*true", "error", "JWT imzosi yoki muddati tekshirilmayapti"),
    ("jwt-tekshiruvsiz", JVM, r"\bAlgorithm\.none\(|\.parse(?:ClaimsJwt|UnsecuredClaims)\(|setSkipSignatureVerification\(|\.unsecured\(\)", "error", "Imzosiz JWT qabul qilinadi"),
    ("jwt-tekshiruvsiz", GO, r"UnsafeAllowNoneSignatureType|\.ParseUnverified\(", "error", "JWT imzosi tekshirilmayapti"),
    ("jwt-tekshiruvsiz", CS, r"(?:ValidateIssuerSigningKey|RequireSignedTokens|ValidateLifetime)\s*=\s*false", "error", "JWT imzosi yoki muddati tekshirilmayapti"),
    ("eski-tls", PY, r"PROTOCOL_(?:SSLv\d+|TLSv1(?:_1)?)\b|TLSVersion\.(?:SSLv3|TLSv1(?:_1)?)\b", "error", "TLS 1.0/1.1 taqiqlangan — kamida 1.2"),
    ("eski-tls", JS, r"(?:min|max)Version\s*:\s*['\"]TLSv1(?:\.1)?['\"]|['\"](?:SSLv3|TLSv1(?:_1)?)_method['\"]", "error", "TLS 1.0/1.1 taqiqlangan — kamida 1.2"),
    ("eski-tls", GO, r"\btls\.Version(?:SSL30|TLS1[01])\b", "error", "TLS 1.0/1.1 taqiqlangan — kamida 1.2"),
    ("eski-tls", JVM, r"SSLContext\.getInstance\(\s*\"(?:SSLv3|TLSv1(?:\.1)?)\"|TlsVersion\.(?:SSL_3_0|TLS_1_[01])\b", "error", "TLS 1.0/1.1 taqiqlangan — kamida 1.2"),
    ("eski-tls", CS, r"(?:SecurityProtocolType|SslProtocols)\.(?:Ssl3|Tls|Tls11)\b", "error", "TLS 1.0/1.1 taqiqlangan — kamida 1.2"),
    ("oauth-eski-oqim", CODE, r"grant_type['\"]?\s*[:=,]\s*['\"]?password\b|response_type['\"]?\s*[:=,]\s*['\"]?token\b", "warning",
     "OAuth: parol oqimi taqiqlangan, implicit tavsiya etilmaydi — Authorization Code + PKCE ga o'ting"),
    ("ochiq-http", CODE, r"['\"]http://(?!localhost|127\.|10\.|192\.168\.|0\.0\.0\.0|\[|www\.w3\.org|schemas?\.|[\w.-]*(?:example|invalid|xmlsoap|apache\.org))[\w-]+\.[\w.-]+", "warning", "Shifrlanmagan http:// manzil"),
)]
COMMENT = re.compile(r"^\s*(?://|#|\*|/\*|--|<!--)")
LOWER = {"error": "warning", "warning": "info"}


def scan_code(text: str, where: str, ext: str) -> list:
    out, sample = [], is_sample(where)
    rules = [r for r in RULES if ext in r[1]]
    for i, line in enumerate(text.splitlines(), 1):
        if len(line) > 1000 or COMMENT.match(line):
            continue
        for rule, _, rx, sev, msg in rules:
            if rx.search(line):
                out.append((LOWER[sev] if sample else sev, rule, f"{where}:{i}", msg))
    return out


def _limit(found: list, top: int = 10) -> list:
    """Bir qoidaning ogohlantirishlari ko'p bo'lsa — birinchi `top` tasi va qolganining soni (xatolar hammasi qoladi)."""
    out, seen = [], {}
    for f in found:
        if f[0] == "error":
            out.append(f)
            continue
        seen.setdefault((f[0], f[1]), []).append(f)
    for (sev, rule), items in seen.items():
        out += items[:top]
        if len(items) > top:
            files = len({i[2].rsplit(":", 1)[0] for i in items})
            out.append((sev, rule, f"yana {len(items) - top} ta", f"Jami {len(items)} ta, {files} ta faylda. {items[0][3]}"))
    return out


def sast(root, seen: set | None = None) -> tuple:
    files, full = list_files(root)
    found, n = [], 0
    for f in files:
        ext, r = f.suffix.lower(), rel(f, root)
        if ext not in CODE or is_env(f) or GENERATED.search(r):
            continue
        try:
            if not f.is_file() or f.stat().st_size > TEXT_LIMIT:
                continue
            text = _decode(f.read_bytes())
        except OSError:
            continue
        if text is None:
            continue
        n += 1
        if seen is not None:
            seen.add(ext)
        found += scan_code(text, r, ext)
    return _limit(found), f"kod fayllari: {n}{'' if full else '+ (chegaraga yetdi)'}, qoidalar: {len({r[0] for r in RULES})}", n


def check_sast(ctx):
    seen = set()
    out = _each(ctx, lambda root: sast(root, seen))
    # faqat shu tillar uchun qoidasi bor bandlar qamralgan hisoblanadi
    ctx.covers += sorted({x for r in RULES if seen & set(r[1]) for x in (SAST[r[0]], *RFC_OF.get(r[0], ()))})
    return out


# --- DAST ---

# (yo'l, javobda bo'lishi kerak naqsh, nima) — faqat mazmuni mos kelsa topilma (SPA har yo'lga 200 qaytaradi)
EXPOSED = [
    ("/.git/HEAD", re.compile(rb"^(ref: refs/|[0-9a-f]{40}\s*$)"), "git tarixi ochiq — manba kodini yuklab olish mumkin"),
    ("/.env", re.compile(rb"(?m)^[A-Z][A-Z0-9_]{2,}\s*="), ".env ochiq — sirlar hammaga ko'rinadi"),
    ("/actuator/env", re.compile(rb'"propertySources"'), "Spring Actuator muhit sozlamalari ochiq"),
    ("/actuator/heapdump/", re.compile(rb"^JAVA PROFILE"), "Xotira nusxasi ochiq"),
    ("/phpinfo.php", re.compile(rb"<title>[^<]*phpinfo\(\)"), "phpinfo ochiq"),
    ("/server-status", re.compile(rb"Apache Server Status"), "Apache server-status ochiq"),
]
PROBE_ORIGIN = "https://sinovchi.invalid"


def dast(base: str, allowed) -> list:
    base = base.rstrip("/")
    u = urlsplit(base)
    root = f"{u.scheme}://{u.netloc}"

    def get(url, **h):
        return http.request("GET", url, allowed, headers={"Accept": "*/*", **h})

    def case(name, bad, sev="failed"):
        return Case(name=name, status=sev if bad else "passed", message=bad or "")

    http.check_host(base, allowed)                  # TLS ulanishi ham faqat ruxsat etilgan manzilga
    tls = rfc.tls(u.hostname, u.port or 443) if u.scheme == "https" else []
    r = get(base + "/", Origin=PROBE_ORIGIN)
    if r.status == 0:
        return tls + [Case(name="stend javob berdi", status="error", message=r.error)]
    out = [case("stend javob berdi", f"server xatosi: {r.status}" if r.status >= 500 else "")]
    for path, rx, what in EXPOSED:
        x = get(root + path)
        out.append(case(f"yopiq: {path}", what if x.status == 200 and rx.search(x.body[:200_000]) else ""))
    acao = r.headers.get("access-control-allow-origin", "")
    creds = r.headers.get("access-control-allow-credentials", "").lower() == "true"
    out.append(case("CORS", "begona manzilga cookie bilan ruxsat beradi" if acao == PROBE_ORIGIN and creds else ""))
    for cookie in {c.split("=", 1)[0].strip()[:60]: c for c in r.cookies}.values():
        name, low = cookie.split("=", 1)[0].strip()[:60], cookie.partition(";")[2].lower()       # cookie qiymati yozilmaydi
        miss = [f for f in ("httponly", "samesite") + (("secure",) if u.scheme == "https" else ()) if f not in low]
        out.append(case(f"cookie bayroqlari: {name}", f"yo'q: {', '.join(miss)}" if miss else "", "skipped"))
    ver = [f"{h}: {r.headers[h]}" for h in ("server", "x-powered-by") if re.search(r"\d", r.headers.get(h, ""))]
    out.append(case("versiya oshkor emas", "; ".join(ver), "skipped"))
    local = u.hostname in ("localhost", "127.0.0.1", "::1")
    if not local:                                   # shu kompyuterdagi stendda shifrlash tekshirilmaydi
        out.append(case("HTTPS", "stend shifrlanmagan http:// da" if u.scheme == "http" else "", "skipped"))
    return out + tls + rfc.site(base, r, allowed)


def check_dast(ctx):
    cfg = ctx.config
    if not cfg or not cfg.web:
        return {"status": "not_applicable", "message": "[web] base_url yo'q"}
    try:
        return dast(cfg.web.base_url, cfg.allowed_hosts), "faqat o'quvchi so'rovlar (GET, HEAD)"
    except http.HostNotAllowed as e:
        return {"status": "error", "message": str(e)}
