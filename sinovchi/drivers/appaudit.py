"""Ilova auditi (`app.audit`): apk, aab, ipa, simulator .app — ishga tushirmasdan, faylning o'zini o'qib.

Faqat stdlib: zipfile, plistlib, Android binary XML (AXML) va aab'dagi protobuf manifest uchun o'z parserlari.
Topilma: (og'irlik, kod, sarlavha, tafsilot, joy). Og'irlik: yuqori | o'rta | past | info.
"""
import plistlib
import re
import struct
import zipfile
from pathlib import Path

from ..redact import findings as pii_findings
from ..redact import redact
from ..results import MSG_LIMIT, Case

SEV_ORDER = {"yuqori": 3, "o'rta": 2, "past": 1, "info": 0}

# --- Android binary XML (AXML) ---

ANDROID_NS = "http://schemas.android.com/apk/res/android"
ATTR_IDS = {  # android:* atribut resurs ID'lari — nomi obfuskatsiya qilingan bo'lsa ham shu bo'yicha taniladi
    0x01010003: "name", 0x01010006: "permission", 0x0101000F: "debuggable", 0x01010010: "exported",
    0x0101020C: "minSdkVersion", 0x01010270: "targetSdkVersion", 0x01010280: "allowBackup",
    0x010104EC: "usesCleartextTraffic", 0x01010527: "networkSecurityConfig", 0x0101021B: "versionCode",
    0x0101021C: "versionName", 0x0101001B: "protectionLevel",
}


class AuditError(Exception):
    pass


class Node:
    def __init__(self, tag, attrs, parent=None):
        self.tag, self.attrs, self.children, self.parent = tag, attrs, [], parent

    def iter(self, tag=None):
        if tag is None or self.tag == tag:
            yield self
        for c in self.children:
            yield from c.iter(tag)

    def get(self, name, default=None):
        return self.attrs.get(name, default)


def _strings(buf: bytes, off: int) -> list:
    _, hsize, size = struct.unpack_from("<HHI", buf, off)
    count, _styles, flags, start, _ = struct.unpack_from("<IIIII", buf, off + 8)
    utf8 = bool(flags & 0x100)
    offs = struct.unpack_from(f"<{count}I", buf, off + hsize)
    base = off + start
    out = []
    for o in offs:
        p = base + o
        if utf8:
            n = buf[p]
            p += 2 if n & 0x80 else 1
            blen = buf[p]
            if blen & 0x80:
                blen = ((blen & 0x7F) << 8) | buf[p + 1]
                p += 2
            else:
                p += 1
            out.append(buf[p:p + blen].decode("utf-8", "replace"))
        else:
            n = struct.unpack_from("<H", buf, p)[0]
            p += 2
            if n & 0x8000:
                n = ((n & 0x7FFF) << 16) | struct.unpack_from("<H", buf, p)[0]
                p += 2
            out.append(buf[p:p + n * 2].decode("utf-16-le", "replace"))
    return out


def parse_axml(buf: bytes) -> Node:
    if len(buf) < 8 or struct.unpack_from("<H", buf, 0)[0] != 0x0003:
        raise AuditError("AndroidManifest.xml binary XML emas")
    strings, resmap = [], []
    root = cur = None
    off = struct.unpack_from("<H", buf, 2)[0]
    while off + 8 <= len(buf):
        ctype, hsize, csize = struct.unpack_from("<HHI", buf, off)
        if csize < 8:
            raise AuditError("buzuq chunk")
        if ctype == 0x0001:
            strings = _strings(buf, off)
        elif ctype == 0x0180:
            resmap = list(struct.unpack_from(f"<{(csize - hsize) // 4}I", buf, off + hsize))
        elif ctype == 0x0102:
            _ns, name, astart, asize, acount = struct.unpack_from("<IIHHH", buf, off + 16)
            attrs = {}
            a0 = off + 16 + astart
            for i in range(acount):
                ans, aname, raw, _sz, _r, dtype, data = struct.unpack_from("<IIIHBBI", buf, a0 + i * asize)
                key = ATTR_IDS.get(resmap[aname]) if aname < len(resmap) else None
                key = key or (strings[aname] if aname < len(strings) else f"#{aname}")
                if raw != 0xFFFFFFFF and raw < len(strings):
                    val = strings[raw]
                elif dtype == 0x12:
                    val = data != 0
                elif dtype in (0x10, 0x11):
                    val = data
                elif dtype == 0x03 and data < len(strings):
                    val = strings[data]
                elif dtype == 0x01:
                    val = f"@0x{data:08x}"
                else:
                    val = data
                attrs[key] = val
            node = Node(strings[name] if name < len(strings) else "?", attrs, cur)
            if cur is None:
                root = node
            else:
                cur.children.append(node)
            cur = node
        elif ctype == 0x0103:
            cur = cur.parent if cur is not None else None
        off += csize
    if root is None:
        raise AuditError("manifest bo'sh")
    return root


# --- aab: protobuf (aapt2 Resources.proto XmlNode) ---

def _varint(b: bytes, p: int) -> tuple:
    v = s = 0
    while True:
        x = b[p]
        p += 1
        v |= (x & 0x7F) << s
        if not x & 0x80:
            return v, p
        s += 7


def _fields(b: bytes):
    p = 0
    while p < len(b):
        key, p = _varint(b, p)
        num, wt = key >> 3, key & 7
        if wt == 0:
            v, p = _varint(b, p)
        elif wt == 2:
            n, p = _varint(b, p)
            v, p = b[p:p + n], p + n
        elif wt == 5:
            v, p = b[p:p + 4], p + 4
        elif wt == 1:
            v, p = b[p:p + 8], p + 8
        else:
            raise AuditError("protobuf: noma'lum tur")
        yield num, wt, v


def _proto_item(b: bytes):
    """Item → qiymat (faqat prim: boolean/int)."""
    for num, _, v in _fields(b):
        if num == 7:  # Primitive
            for pn, _, pv in _fields(v):
                if pn == 8:
                    return bool(pv)
                if pn in (6, 7):
                    return pv
    return None


def _proto_node(b: bytes, parent=None) -> Node | None:
    for num, _, v in _fields(b):
        if num == 1:  # XmlElement
            name, attrs, kids = "", {}, []
            for en, _, ev in _fields(v):
                if en == 3:
                    name = ev.decode("utf-8", "replace")
                elif en == 4:
                    an, aval, rid, item = "", None, 0, None
                    for fn, _, fv in _fields(ev):
                        if fn == 2:
                            an = fv.decode("utf-8", "replace")
                        elif fn == 3:
                            aval = fv.decode("utf-8", "replace")
                        elif fn == 5:
                            rid = fv
                        elif fn == 6:
                            item = _proto_item(fv)
                    key = ATTR_IDS.get(rid) or an
                    val = aval if aval not in (None, "") else item
                    if isinstance(val, str) and val in ("true", "false"):
                        val = val == "true"
                    elif isinstance(val, str) and val.isdigit() and key in ("minSdkVersion", "targetSdkVersion", "versionCode"):
                        val = int(val)
                    attrs[key] = val
                elif en == 5:
                    kids.append(ev)
            node = Node(name, attrs, parent)
            for k in kids:
                c = _proto_node(k, node)
                if c is not None:
                    node.children.append(c)
            return node
    return None


def parse_proto_manifest(b: bytes) -> Node:
    try:
        n = _proto_node(b)
    except (IndexError, AuditError) as e:
        raise AuditError(f"aab manifest o'qilmadi: {e}") from None
    if n is None or n.tag != "manifest":
        raise AuditError("aab manifest o'qilmadi")
    return n


# --- tekshiruvlar ---

DANGEROUS = {"READ_SMS", "RECEIVE_SMS", "SEND_SMS", "READ_CALL_LOG", "WRITE_CALL_LOG", "PROCESS_OUTGOING_CALLS",
             "READ_CONTACTS", "WRITE_CONTACTS", "ACCESS_FINE_LOCATION", "ACCESS_BACKGROUND_LOCATION", "RECORD_AUDIO",
             "CAMERA", "READ_PHONE_STATE", "READ_PHONE_NUMBERS", "CALL_PHONE", "BODY_SENSORS", "READ_EXTERNAL_STORAGE",
             "WRITE_EXTERNAL_STORAGE", "MANAGE_EXTERNAL_STORAGE", "SYSTEM_ALERT_WINDOW", "REQUEST_INSTALL_PACKAGES",
             "QUERY_ALL_PACKAGES", "READ_MEDIA_IMAGES", "READ_MEDIA_VIDEO", "BIND_ACCESSIBILITY_SERVICE"}
MIN_TARGET_SDK = 34   # Google Play talabi (2024–2025); konfiguratsiyada o'zgartiriladi


def android_checks(m: Node, min_target=MIN_TARGET_SDK) -> tuple:
    """(topilmalar, ma'lumot)."""
    out, info = [], {}
    info["paket"] = m.get("package", "")
    info["versiya"] = f"{m.get('versionName', '')} ({m.get('versionCode', '')})"
    sdk = next(m.iter("uses-sdk"), None)
    mn = sdk.get("minSdkVersion") if sdk else None
    tgt = sdk.get("targetSdkVersion") if sdk else None
    tgt = mn if tgt is None else tgt          # ko'rsatilmasa Android minSdk'ni oladi
    info["minSdk/targetSdk"] = f"{mn}/{tgt}"
    app = next(m.iter("application"), None)
    if app is not None:
        if app.get("debuggable") is True:
            out.append(("yuqori", "android.debuggable", "Ilova debug rejimida (android:debuggable=true)",
                        "Release build'da debuggable bo'lmasligi kerak: jarayonga ulanib, ma'lumotni o'qish mumkin.", "AndroidManifest.xml"))
        if app.get("allowBackup") is not False:
            out.append(("o'rta", "android.allowBackup", "allowBackup yoqilgan (yoki ko'rsatilmagan — sukut true)",
                        "adb backup / bulut zaxirasi orqali ilova ma'lumoti chiqib ketishi mumkin.", "AndroidManifest.xml"))
        if app.get("usesCleartextTraffic") is True:
            out.append(("yuqori", "android.cleartext", "Shifrlanmagan HTTP'ga ruxsat (usesCleartextTraffic=true)",
                        "Barcha domenlarga http:// ruxsat etilgan.", "AndroidManifest.xml"))
        if app.get("networkSecurityConfig"):
            info["networkSecurityConfig"] = "bor"
    for tag in ("activity", "activity-alias", "service", "receiver", "provider"):
        for c in m.iter(tag):
            has_filter = any(True for _ in c.iter("intent-filter"))
            exported = c.get("exported")
            if (exported is True or (exported is None and has_filter)) and not c.get("permission"):
                launcher = any(cat.get("name") == "android.intent.category.LAUNCHER"
                               for f in c.iter("intent-filter") for cat in f.iter("category"))
                if launcher:
                    continue
                sev = "o'rta" if tag in ("provider", "service", "receiver") else "past"
                out.append((sev, f"android.exported.{tag}", f"Ochiq {tag}: {c.get('name', '?')}",
                            "Boshqa ilovalar ruxsatsiz chaqira oladi (exported, permission yo'q).", "AndroidManifest.xml"))
    perms = sorted({str(p.get("name", "")).rsplit(".", 1)[-1] for p in m.iter("uses-permission")})
    info["ruxsatlar"] = len(perms)
    risky = [p for p in perms if p in DANGEROUS]
    if risky:
        out.append(("info", "android.permissions", f"Xavfli ruxsatlar: {', '.join(risky)}",
                    "Har biri ilova vazifasi uchun zarurmi — tekshiring (Google Play deklaratsiyasi).", "AndroidManifest.xml"))
    if isinstance(tgt, int) and tgt < min_target:
        out.append(("o'rta", "android.targetSdk", f"targetSdkVersion {tgt} < {min_target}",
                    "Google Play yangi yangilanishlar uchun yangiroq targetSdk talab qiladi.", "AndroidManifest.xml"))
    return out, info


USAGE_KEYS = re.compile(r"^NS\w+UsageDescription$")
PLACEHOLDER = re.compile(r"(?i)^\s*(|todo|tbd|test|lorem.*|description|\$\(.*\)|xxx+)\s*$")


def ios_checks(plist: dict, provision: dict | None) -> tuple:
    out, info = [], {}
    info["bundle"] = plist.get("CFBundleIdentifier", "")
    info["versiya"] = f"{plist.get('CFBundleShortVersionString', '')} ({plist.get('CFBundleVersion', '')})"
    info["minimal iOS"] = plist.get("MinimumOSVersion", "")
    ats = plist.get("NSAppTransportSecurity") or {}
    if ats.get("NSAllowsArbitraryLoads") is True:
        out.append(("yuqori", "ios.ats.arbitrary", "ATS o'chirilgan (NSAllowsArbitraryLoads=true)",
                    "Ilova istalgan serverga shifrlanmagan HTTP bilan ulana oladi.", "Info.plist"))
    if ats.get("NSAllowsArbitraryLoadsInWebContent") is True:
        out.append(("o'rta", "ios.ats.webcontent", "WebView uchun ATS o'chirilgan", "", "Info.plist"))
    for dom, conf in (ats.get("NSExceptionDomains") or {}).items():
        if isinstance(conf, dict) and conf.get("NSExceptionAllowsInsecureHTTPLoads") is True:
            out.append(("o'rta", "ios.ats.exception", f"{dom} uchun shifrlanmagan HTTP ruxsat", "", "Info.plist"))
    for k, v in plist.items():
        if USAGE_KEYS.match(k) and (not isinstance(v, str) or PLACEHOLDER.match(v)):
            out.append(("o'rta", "ios.usage.empty", f"{k}: sabab matni bo'sh yoki namuna",
                        "App Review rad etadi; foydalanuvchi ruxsat sababini ko'rmaydi.", "Info.plist"))
    usages = sorted(k for k in plist if USAGE_KEYS.match(k))
    if usages:
        out.append(("info", "ios.usage", f"Ruxsat so'rovlari: {', '.join(usages)}", "", "Info.plist"))
    schemes = [s for t in plist.get("CFBundleURLTypes") or [] for s in (t.get("CFBundleURLSchemes") or [])]
    if schemes:
        info["URL sxemalari"] = ", ".join(schemes)
    if provision is not None:
        ent = provision.get("Entitlements") or {}
        if ent.get("get-task-allow") is True:
            out.append(("yuqori", "ios.get-task-allow", "Debug imzo (get-task-allow=true)",
                        "Development profil bilan imzolangan — App Store/TestFlight uchun emas.", "embedded.mobileprovision"))
        if provision.get("ProvisionedDevices"):
            info["profil"] = f"ad-hoc/development ({len(provision['ProvisionedDevices'])} qurilma)"
        exp = provision.get("ExpirationDate")
        if exp is not None:
            info["profil muddati"] = str(exp)[:10]
    return out, info


SECRET_RX = [
    ("yuqori", "secret.private-key", re.compile(rb"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----")),
    ("yuqori", "secret.aws", re.compile(rb"\bAKIA[0-9A-Z]{16}\b")),
    ("o'rta", "secret.google-api", re.compile(rb"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("yuqori", "secret.slack", re.compile(rb"\bxox[baprs]-[0-9A-Za-z-]{10,}")),
    ("yuqori", "secret.stripe", re.compile(rb"\bsk_live_[0-9A-Za-z]{16,}")),
]
INTERNAL_RX = re.compile(rb"\bhttps?://(?:localhost|127\.0\.0\.1|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|"
                         rb"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|[\w.-]*(?:staging|\.dev(?![a-z])|\.test(?![a-z])|\.local(?![a-z])|-dev\.|-test\.)"
                         rb"[\w.-]*)(?::\d+)?[!#-&(-;=?-~]*", re.I)
HTTP_RX = re.compile(rb"\bhttp://[A-Za-z0-9.-]+\.[A-Za-z]{2,}[!#-&(-;=?-~]{0,80}")
HTTP_OK = re.compile(rb"http://(?:schemas\.android\.com|www\.w3\.org|ns\.adobe\.com|www\.apple\.com/DTDs|xml\.org|"
                     rb"purl\.org|apache\.org|json-schema\.org|example\.(?:com|org)|schemas\.|(?:ocsp|crl)\d*\.|"
                     rb"www\.apple\.com/appleca|certs?\.)", re.I)
SCAN_LIMIT = 64 * 1024 * 1024     # bitta fayldan o'qiladigan eng ko'p bayt
TEXTY = re.compile(r"\.(json|xml|plist|properties|txt|html?|js|yaml|yml|cfg|conf|ini|env|strings)$", re.I)


def scan_blob(name: str, data: bytes, seen: set) -> list:
    out = []
    for sev, code, rx in SECRET_RX:
        if rx.search(data) and (code, name) not in seen:
            seen.add((code, name))
            out.append((sev, code, f"Ilova ichida maxfiy kalit ({code.split('.')[1]})",
                        "Kalitni ilovadan olib tashlang va almashtiring (rotate).", name))
    for m in INTERNAL_RX.finditer(data):
        url = m.group(0)[:120].decode("latin-1")
        if ("internal", url) not in seen:
            seen.add(("internal", url))
            out.append(("o'rta", "url.internal", f"Ichki/test server manzili: {url}",
                        "Release build'da dev/staging manzil qolgan bo'lishi mumkin.", name))
    for m in HTTP_RX.finditer(data):
        url = m.group(0).decode("latin-1")
        if HTTP_OK.match(m.group(0)) or ("http", url) in seen:
            continue
        seen.add(("http", url))
        out.append(("past", "url.http", f"Shifrlanmagan manzil: {url[:120]}", "", name))
    if TEXTY.search(name):
        kinds = pii_findings(data[:2_000_000].decode("utf-8", "replace"))
        kinds = [k for k in kinds if k not in ("pochta",)]
        if kinds and ("pii", name) not in seen:
            seen.add(("pii", name))
            out.append(("o'rta", "pii.text", f"Shaxsiy ma'lumot yoki sir naqshi: {', '.join(kinds)}",
                        "Fayl mazmunini tekshiring (test ma'lumoti ilovaga tushib qolgan bo'lishi mumkin).", name))
    return out


def _scan_zip(z: zipfile.ZipFile, skip=()) -> tuple:
    found, seen, sizes = [], set(), []
    for i in z.infolist():
        if i.is_dir():
            continue
        sizes.append((i.file_size, i.filename))
        if i.filename in skip or i.filename.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".ttf", ".otf", ".car")):
            continue
        with z.open(i) as fh:
            data = fh.read(SCAN_LIMIT)
        found += scan_blob(i.filename, data, seen)
    return found, sizes


def _provision(data: bytes) -> dict | None:
    m = re.search(rb"<\?xml.*?</plist>", data, re.S)
    if not m:
        return None
    try:
        return plistlib.loads(m.group(0))
    except Exception:  # noqa: BLE001 — buzuq profil: ma'lumot sifatida o'tkazib yuboriladi
        return None


def audit(path: Path, kind: str, options: dict | None = None) -> tuple:
    """(topilmalar, ma'lumot). kind: apk | aab | ipa | ios-app."""
    options = options or {}
    path = Path(path).expanduser()
    min_target = int(options.get("min_target_sdk", MIN_TARGET_SDK))
    if kind == "ios-app" and path.is_dir():
        plist = plistlib.loads((path / "Info.plist").read_bytes())
        prov = path / "embedded.mobileprovision"
        out, info = ios_checks(plist, _provision(prov.read_bytes()) if prov.is_file() else None)
        seen, sizes = set(), []
        for f in path.rglob("*"):
            if f.is_file():
                sizes.append((f.stat().st_size, str(f.relative_to(path))))
                if f.suffix.lower() not in (".png", ".jpg", ".car", ".ttf"):
                    with f.open("rb") as fh:
                        out += scan_blob(str(f.relative_to(path)), fh.read(SCAN_LIMIT), seen)
        return out, _size_info(info, sizes)
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise AuditError(f"{path.name}: ZIP emas yoki o'qilmadi ({e})") from None
    with z:
        names = z.namelist()
        if kind == "apk":
            manifest = parse_axml(z.read("AndroidManifest.xml"))
            out, info = android_checks(manifest, min_target)
            signed = any(re.match(r"^META-INF/[^/]+\.(RSA|DSA|EC)$", n) for n in names)
            info["imzo"] = "v1 (JAR)" if signed else "v1 yo'q (v2/v3 bo'lishi mumkin — APK Signing Block)"
            more, sizes = _scan_zip(z, skip={"AndroidManifest.xml", "resources.arsc"})
        elif kind == "aab":
            mname = next((n for n in names if n == "base/manifest/AndroidManifest.xml"), None)
            if not mname:
                raise AuditError("aab ichida base/manifest/AndroidManifest.xml yo'q")
            out, info = android_checks(parse_proto_manifest(z.read(mname)), min_target)
            more, sizes = _scan_zip(z, skip={mname, "base/resources.pb"})
        elif kind in ("ipa", "ios-app"):
            pl = next((n for n in names if re.match(r"^(?:Payload/)?[^/]+\.app/Info\.plist$", n)), None)
            if not pl:
                raise AuditError("ichida *.app/Info.plist yo'q")
            app_dir = pl[: -len("Info.plist")]
            prov = app_dir + "embedded.mobileprovision"
            out, info = ios_checks(plistlib.loads(z.read(pl)), _provision(z.read(prov)) if prov in names else None)
            if kind == "ipa" and prov not in names:
                info["profil"] = "yo'q (embedded.mobileprovision)"
            more, sizes = _scan_zip(z)
        else:
            raise AuditError(f"audit bu tur uchun emas: {kind}")
    return out + more, _size_info(info, sizes, path.stat().st_size)


def _size_info(info: dict, sizes: list, packed: int | None = None) -> dict:
    total = sum(s for s, _ in sizes)
    info["hajm"] = (f"{packed / 1e6:.1f} MB (ochilganda {total / 1e6:.1f} MB)" if packed else f"{total / 1e6:.1f} MB")
    top = sorted(sizes, reverse=True)[:3]
    info["eng kattalari"] = ", ".join(f"{n} {s / 1e6:.1f} MB" for s, n in top)
    return info


def to_cases(found: list, info: dict, fail_on: str = "error") -> tuple:
    """(cases, xabar). fail_on: error — yuqori yiqitadi; warning — o'rta ham. Qolganlari skipped (ogohlantirish)."""
    level = 3 if fail_on == "error" else 2
    counts = {k: 0 for k in SEV_ORDER}
    cases, notes = [], []
    for sev, code, title, detail, where in sorted(found, key=lambda f: -SEV_ORDER[f[0]]):
        counts[sev] += 1
        text = redact(f"{detail}\nJoy: {where}" if detail else f"Joy: {where}")[:MSG_LIMIT]
        if sev == "info":
            notes.append(redact(title))
            continue
        cases.append(Case(name=redact(f"[{sev}] {title}")[:300], classname=code,
                          status="failed" if SEV_ORDER[sev] >= level else "skipped", message=text))
    summary = "; ".join(f"{k}: {v}" for k, v in info.items() if v not in ("", None))
    cases.append(Case(name="ilova ma'lumoti", classname="info", status="passed",
                      message=redact("\n".join([summary] + notes))[:MSG_LIMIT]))
    o = counts["o'rta"]
    msg = f"topilmalar: yuqori {counts['yuqori']}, o'rta {o}, past {counts['past']}, info {counts['info']}"
    return cases, msg


def check(ctx) -> dict:
    """check plagini (plugins/app.toml): [targets] dagi ilovalar (yoki bittasi) auditi."""
    from ..config import APP_TARGETS
    from ..standards import APP
    names = [ctx.repo] if ctx.repo else [n for n, t in ctx.targets.items() if t["kind"] in APP_TARGETS]
    if not names:
        return {"repo": "_all", "status": "not_applicable", "message": "[targets] da ilova (apk/aab/ipa/ios-app) yo'q"}
    cases, msgs = [], []
    for n in names:
        t = ctx.targets[n]
        try:
            found, info = audit(Path(t["location"]), t["kind"], ctx.options)
        except (AuditError, OSError, KeyError, ValueError) as e:
            cases.append(Case(name=f"{n}: audit", classname=n, status="error", message=redact(str(e))[:MSG_LIMIT]))
            msgs.append(f"{n}: xato")
            continue
        got, msg = to_cases(found, info, ctx.fail_on)
        os_ = "android" if t["kind"] in ("apk", "aab") else "ios"
        ctx.covers += [r for k, v in APP.items() if k.startswith(os_) or not k.startswith(("android", "ios")) for r in v]
        for c in got:
            c.name = f"{n}: {c.name}" if len(names) > 1 else c.name
            c.classname = f"{n}.{c.classname}"
        cases += got
        msgs.append(f"{n}: {msg}" if len(names) > 1 else msg)
    from ..results import suite_status
    status = "error" if all(c.status == "error" for c in cases) else suite_status(cases)   # birorta ham o'qilmadi
    return {"repo": ctx.repo or "_all", "cases": cases, "status": status,
            "message": "; ".join(msgs + [c.message for c in cases if c.status == "error"])}
