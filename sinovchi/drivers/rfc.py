"""Internet standartlari (IETF RFC): TLS, HTTP, cookie, token va ma'lumot formatlari.

Faqat o'quvchi so'rovlar (GET, HEAD) va TLS qo'l berishuvi. MUST NOT buzilib, xavf tug'dirsa — yiqildi, qolgani ogohlantirish.
Token, cookie va javobdagi qiymat xabarga yozilmaydi: faqat joyi va nima kamligi.
"""
import base64
import http.client
import ipaddress
import json
import re
import ssl
import urllib.parse
import urllib.request
import warnings
from datetime import datetime, timezone

from .. import http as web
from ..redact import redact
from ..results import MSG_LIMIT, Case

LOCAL = ("localhost", "127.0.0.1", "::1")
EXPIRED, MISMATCH = 10, (62, 64)       # X509_V_ERR_CERT_HAS_EXPIRED; …_HOSTNAME_MISMATCH, …_IP_ADDRESS_MISMATCH


def case(rfc: int, title: str, bad: str = "", fail: bool = False, also=()) -> Case:
    return Case(name=f"RFC {rfc} · {title}", status="passed" if not bad else "failed" if fail else "skipped",
                message=redact(bad)[:MSG_LIMIT], refs=[f"RFC {rfc}", *also])


def is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


# --- TLS ---

def _shake(host: str, port: int, ctx) -> tuple:
    """Vaqt tugasa yoki aloqa uzilsa, yana bir marta sinaydi."""
    try:
        return _connect(host, port, ctx)
    except ssl.SSLError:
        raise
    except OSError:
        return _connect(host, port, ctx)


def _connect(host: str, port: int, ctx, timeout=10) -> tuple:
    """(TLS versiyasi, sertifikat). Muhitdagi proxy orqali ham (CONNECT)."""
    proxy = None if host in LOCAL or urllib.request.proxy_bypass_environment(host) else urllib.request.getproxies_environment().get("https")
    if proxy:
        p = urllib.parse.urlsplit(proxy if "://" in proxy else "http://" + proxy)
        conn = http.client.HTTPSConnection(p.hostname, p.port or 80, context=ctx, timeout=timeout)
        head = {}
        if p.username:
            cred = f"{urllib.parse.unquote(p.username)}:{urllib.parse.unquote(p.password or '')}"
            head["Proxy-Authorization"] = "Basic " + base64.b64encode(cred.encode()).decode()
        conn.set_tunnel(host, port, headers=head)
    else:
        conn = http.client.HTTPSConnection(host, port, context=ctx, timeout=timeout)
    try:
        conn.connect()
        return conn.sock.version(), conn.sock.getpeercert() or {}
    finally:
        conn.close()


def _old_ctx():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ctx.minimum_version, ctx.maximum_version = ssl.TLSVersion.TLSv1, ssl.TLSVersion.TLSv1_1
    ctx.set_ciphers("ALL:@SECLEVEL=0")
    return ctx


def tls(host: str, port: int, ctx=None) -> list:
    """Sertifikat, TLS 1.3 va eski versiyalar. O'lchab bo'lmagani «not_applicable» bo'lib ko'rinadi, qamralgan hisoblanmaydi."""
    def unknown(title, e):
        return Case(name=title, status="not_applicable", message=f"o'lchab bo'lmadi: {type(e).__name__}")
    out, modern = [], None
    try:
        ver, cert = _shake(host, port, ctx or ssl.create_default_context())
        bad = ""
        if cert.get("notAfter"):
            days = int((ssl.cert_time_to_seconds(cert["notAfter"]) - datetime.now(timezone.utc).timestamp()) // 86400)
            bad = f"sertifikat {days} kundan keyin tugaydi" if days < 14 else ""
        out.append(case(5280, "sertifikat", bad, also=["RFC 9525", "CWE-295"]))
        out.append(case(9325, "TLS 1.3", "" if ver == "TLSv1.3" else f"server {ver} ni tanladi, TLS 1.3 ni ham yoqish tavsiya etiladi", also=["RFC 9846"]))
    except ssl.SSLCertVerificationError as e:
        name = e.verify_code in MISMATCH
        hard = name or e.verify_code == EXPIRED
        why = ("sertifikat boshqa nomga berilgan" if name else "sertifikat muddati tugagan" if hard else
               f"sertifikatga ishonch yo'q: {e.verify_message} (ichki markaz bo'lsa, shu kompyuterga qo'shing)")
        out.append(case(9525 if name else 5280, "sertifikat", why, fail=hard, also=["CWE-295"]))
    except ssl.SSLError as e:                        # umumiy versiya topilmadi — server faqat eskisini bilishi mumkin
        modern = e
    except (OSError, http.client.HTTPException) as e:
        return [unknown("TLS", e)]
    try:
        ver, _ = _shake(host, port, _old_ctx())
        out.append(case(8996, "eski TLS o'chirilgan", f"server {ver} ni qabul qiladi, u taqiqlangan (MUST NOT)", fail=True, also=["CWE-327"]))
        if modern:
            out.append(case(9325, "TLS 1.2", "server TLS 1.2 va 1.3 ni qabul qilmadi, 1.2 bo'lishi shart (MUST)", fail=True, also=["CWE-327"]))
            modern = None
    except ssl.SSLError as e:
        if e.reason in ("NO_PROTOCOLS_AVAILABLE", "NO_CIPHERS_AVAILABLE"):           # shu kompyuter eskisini sinab ko'ra olmaydi
            out.append(unknown("eski TLS", e))
        elif not modern:
            out.append(case(8996, "eski TLS o'chirilgan"))                          # server rad etdi
    except ConnectionResetError:
        out.append(case(8996, "eski TLS o'chirilgan"))
    except (OSError, http.client.HTTPException, ValueError) as e:
        out.append(unknown("eski TLS", e))
    return out + ([unknown("TLS", modern)] if modern else [])


# --- web sahifa ---

def hsts(value: str) -> str:
    m = re.search(r'(?:^|;)\s*max-age\s*=\s*"?(\d+)"?\s*(?:;|$)', value, re.I)
    if not value:
        return "Strict-Transport-Security yo'q"
    if not m:
        return "Strict-Transport-Security da majburiy max-age yo'q yoki noto'g'ri"
    return "max-age=0: HSTS o'chirilgan" if int(m[1]) == 0 else ""


def security_txt(r, now=None) -> Case:
    title, text = "security.txt", r.body[:50_000].decode("utf-8", "replace")
    fields = re.findall(r"^([A-Za-z-]+):[ \t]*(\S.*?)\s*$", text, re.M)
    names = [k.lower() for k, _ in fields]
    if r.status != 200 or not {"contact", "expires"} & set(names):
        return Case(name=f"RFC 9116 · {title}", status="not_applicable", message="/.well-known/security.txt yo'q (ixtiyoriy)")
    bad = [f"majburiy {k} yo'q" for k in ("Contact", "Expires") if k.lower() not in names]
    if names.count("expires") > 1:
        bad.append("Expires bittadan ko'p")
    for k, v in fields:
        if k.lower() == "expires":
            t = rfc3339(v)
            if not t:
                bad.append("Expires sanasi noto'g'ri")
            elif t < (now or datetime.now(timezone.utc)):
                bad.append("Expires muddati o'tgan")
    if not r.headers.get("content-type", "").lower().startswith("text/plain"):
        bad.append("Content-Type text/plain emas")
    return case(9116, title, "; ".join(bad))


def site(base: str, r, allowed) -> list:
    """Bosh sahifa javobi (`r`) va yana bir nechta o'quvchi so'rov."""
    u = urllib.parse.urlsplit(base)
    host, secure = u.hostname or "", u.scheme == "https"
    local = host in LOCAL
    out = []
    if r.status == 200 and r.body:
        out.append(case(9110, "Content-Type", "" if r.headers.get("content-type") else "javobda Content-Type yo'q, brauzer turini taxmin qiladi"))
    h = web.request("HEAD", base + "/", allowed, headers={"Accept": "*/*"})
    if h.status and r.status < 400:
        bad = f"HEAD so'roviga {h.status}: server GET va HEAD ni qo'llashi shart" if h.status in (405, 501) else ""
        if h.status == 405 and "allow" not in h.headers:
            bad += "; 405 javobida Allow ham yo'q"
        out.append(case(9110, "HEAD so'rovi", bad))
    if r.status == 401:
        out.append(case(9110, "401 da WWW-Authenticate", "" if r.headers.get("www-authenticate") else "401 javobida WWW-Authenticate bo'lishi shart"))
    if r.headers.get("www-authenticate", "").lower().startswith("basic") and not local:
        out.append(case(7617, "Basic faqat TLS bilan", "" if secure else "parol shifrlanmagan HTTP orqali yuboriladi", also=["CWE-319"]))
    sts = r.headers.get("strict-transport-security", "")
    if secure and not local and not is_ip(host):
        out.append(case(6797, "HSTS", hsts(sts)))
        if (u.port or 443) == 443:
            p = web.request("GET", f"http://{u.netloc.rsplit('@')[-1].split(':')[0]}/", allowed, headers={"Accept": "*/*"})
            to = p.headers.get("location", "").lower().startswith("https://")
            if 200 <= p.status < 400:
                out.append(case(6797, "HTTP'dan HTTPS'ga o'tkazish", "" if to and p.status in (301, 308) else
                                f"o'tkazish vaqtinchalik ({p.status}), doimiy (301 yoki 308) bo'lsin" if to else f"http:// manzil HTTPS'ga o'tkazmaydi ({p.status})"))
    elif not secure and sts:
        out.append(case(6797, "HSTS", "Strict-Transport-Security shifrlanmagan HTTP javobida yuborilgan (MUST NOT)"))
    if r.cookies:
        bad = [c.split("=", 1)[0].strip()[:60] for c in r.cookies if not re.match(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+=", c.strip())]
        out.append(case(6265, "cookie nomi", f"nomi noto'g'ri: {len(bad)} ta" if bad else ""))
        public = re.search(r"(^|[,\s])public\b", r.headers.get("cache-control", ""), re.I)
        out.append(case(9111, "cookie'li javob keshi", "cookie beradigan javob Cache-Control: public, umumiy kesh uni boshqalarga berishi mumkin" if public else ""))
    out.append(security_txt(web.request("GET", f"{u.scheme}://{u.netloc}/.well-known/security.txt", allowed, headers={"Accept": "*/*"})))
    return out


# --- API javoblari ---

def _strict(body: bytes):
    def no(x):
        raise ValueError(x)
    return json.loads(body.decode("utf-8"), parse_constant=no)


def problem(r) -> str:
    try:
        d = _strict(r.body)
    except ValueError:
        return "JSON emas"
    if not isinstance(d, dict):
        return "obyekt emas"
    bad = [f"{k} matn emas" for k in ("type", "title", "detail", "instance") if k in d and not isinstance(d[k], str)]
    if "status" in d and (isinstance(d["status"], bool) or d["status"] != r.status):
        bad.append("status HTTP kodiga mos emas")
    return ", ".join(bad)


class Seen:
    """Yuborilgan so'rovlar javobini kuzatadi va oxirida har RFC uchun bitta case beradi."""
    TITLES = {"auth": (9110, "401 da WWW-Authenticate", ["RFC 6750"]), "allow": (9110, "405 da Allow", []), "json": (8259, "javob JSON'i", []),
              "problem": (9457, "xato javobi", []), "date": (3339, "sana va vaqt", []), "uuid": (9562, "UUID", []), "uri": (3986, "havola", [])}

    def __init__(self):
        self.good, self.bad = set(), {}

    def note(self, key: str, where: str, why: str) -> None:
        if why:
            rows = self.bad.setdefault(key, [])
            line = f"{where}: {why}"
            if line not in rows:
                rows.append(line)
        else:
            self.good.add(key)

    def response(self, where: str, r) -> None:
        if r.status == 401:
            self.note("auth", where, "" if r.headers.get("www-authenticate") else "WWW-Authenticate yo'q (MUST)")
        if r.status == 405:
            self.note("allow", where, "" if "allow" in r.headers else "Allow yo'q (MUST)")
        if r.is_json and r.body and len(r.body) < web.BODY_LIMIT:
            try:
                _strict(r.body)
                self.note("json", where, "")
            except ValueError as e:
                self.note("json", where, "NaN yoki Infinity bor" if str(e) in ("NaN", "Infinity", "-Infinity") else "JSON o'qilmadi")
        if r.headers.get("content-type", "").lower().startswith("application/problem+json"):
            self.note("problem", where, problem(r))

    def cases(self) -> list:
        out = []
        for key, (n, title, also) in self.TITLES.items():
            rows = self.bad.get(key, [])
            if rows or key in self.good:
                out.append(case(n, title, "\n".join(rows[:10] + ([f"yana {len(rows) - 10} ta"] if len(rows) > 10 else [])), also=also))
        return out


# --- formatlar ---

def rfc3339(v: str):
    """date-time → datetime yoki None (mintaqa majburiy)."""
    m = re.fullmatch(r"(\d{4}-\d\d-\d\d)[Tt ](\d\d:\d\d):(\d\d)(?:\.\d+)?([Zz]|[+-]\d\d:\d\d)", v)
    if not m:
        return None
    try:
        return datetime.fromisoformat(f"{m[1]}T{m[2]}:{'59' if m[3] == '60' else m[3]}{'+00:00' if m[4] in 'Zz' else m[4]}")
    except ValueError:
        return None


def _date(v: str) -> bool:
    try:
        return bool(re.fullmatch(r"\d{4}-\d\d-\d\d", v)) and bool(datetime.fromisoformat(v))
    except ValueError:
        return False


UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
FORMATS = {"date-time": ("date", lambda v: rfc3339(v) is not None, "vaqt RFC 3339 ko'rinishida emas (mintaqa ham kerak: Z yoki +05:00)"),
           "date": ("date", _date, "sana YYYY-MM-DD emas"), "uuid": ("uuid", lambda v: bool(UUID.fullmatch(v)), "UUID emas"),
           "uri": ("uri", lambda v: bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*:(?:[\w.~:/?#\[\]@!$&'()*+,;=-]|%[0-9A-Fa-f]{2})+", v, re.A)), "to'liq havola emas")}


def formats(value, schema, root, seen: Seen, where: str, path="$", depth=0) -> None:
    """Sxemadagi `format` bo'yicha qiymatlar. Xabarda faqat joyi."""
    if depth > 30 or not isinstance(schema, dict):
        return
    if "$ref" in schema:
        node = root
        for part in str(schema["$ref"]).removeprefix("#/").split("/"):
            node = node.get(part.replace("~1", "/").replace("~0", "~")) if isinstance(node, dict) else None
        return formats(value, node, root, seen, where, path, depth + 1)
    for sub in schema.get("allOf", []):
        formats(value, sub, root, seen, where, path, depth + 1)
    f = FORMATS.get(schema.get("format"))
    if f and isinstance(value, str):
        seen.note(f[0], f"{where} {path}", "" if f[1](value) else f[2])
    if isinstance(value, dict):
        for k, v in value.items():
            formats(v, (schema.get("properties") or {}).get(k), root, seen, where, f"{path}.{k}", depth + 1)
    if isinstance(value, list):
        for v in value[:50]:
            formats(v, schema.get("items"), root, seen, where, f"{path}[]", depth + 1)


# --- tokenlar ---

def _part(s: str) -> dict:
    try:
        d = json.loads(base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)))
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def token(value: str) -> tuple | None:
    """(sarlavha, da'volar) yoki None — JWT emas. Imzo tekshirilmaydi."""
    parts = (value or "").split(".")
    head = _part(parts[0]) if len(parts) == 3 else {}
    return (head, _part(parts[1])) if "alg" in head else None


def unsigned(value: str) -> str:
    """Xuddi shu da'volar, lekin alg=none va imzosiz."""
    head = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=").decode()
    return f"{head}.{value.split('.')[1]}."


def tokens(ctx) -> list:
    """[security.users] tokenlari va imzosiz nusxasi (faqat bitta GET operatsiyada)."""
    jwts = {}
    for name in ctx.sec.users:
        val = ctx.token(name)[0]
        if val and token(val):
            jwts[name] = val
    if not jwts:
        return []
    none = [n for n, v in jwts.items() if str(token(v)[0]["alg"]).lower() == "none"]
    noexp = [n for n, v in jwts.items() if not isinstance(token(v)[1].get("exp"), (int, float))]
    out = [case(8725, "token imzolangan", f"alg=none: {', '.join(none)}" if none else "", fail=True, also=["CWE-347"]),
           case(7519, "token muddati (exp)", f"exp yo'q, token hech qachon eskirmaydi: {', '.join(noexp)}" if noexp else "")]
    for op in ctx.ops:
        if op.is_write or not ctx.requires_auth(op) or ctx.path_values(op)[1]:
            continue
        for name, val in jwts.items():
            args = {"path_values": ctx.path_values(op)[0], "query": ctx.query_values(op)}
            if not 200 <= ctx.send(op, token=val, **args).status < 300 or 200 <= ctx.send(op, **args).status < 300:
                continue                                  # token ishlamadi yoki operatsiya tokensiz ham ochiq
            r = ctx.send(op, token=unsigned(val), **args)
            if r.status:
                ok = 200 <= r.status < 300
                out.append(case(8725, "imzosiz token rad etiladi", f"{op.key}: imzosi olib tashlangan (alg=none) token qabul qilindi — istalgan odam nomidan kirish mumkin"
                                if ok else "", fail=True, also=["CWE-347"]))
                return out
    return out
