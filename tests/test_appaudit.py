"""Ilova auditi: apk (binary XML), aab (protobuf), ipa/.app (plist). Barcha fixture'lar shu yerda yasaladi — sintetik."""
import io
import plistlib
import struct
import sys
import tempfile
import tomllib
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sinovchi import cli, config, targets  # noqa: E402
from sinovchi import run as runner  # noqa: E402
from sinovchi.drivers import appaudit  # noqa: E402

RID = {v: k for k, v in appaudit.ATTR_IDS.items()}
FAKE_AWS = "AKIA" + "Q" * 16          # sintetik — haqiqiy kalit emas
INTERNAL = "http://" + "192.168.1.20:8080/api"   # sintetik ichki manzil


# --- AXML yozuvchi (faqat test uchun) ---

def _pool(strings):
    offs, data = [], b""
    for s in strings:
        offs.append(len(data))
        data += struct.pack("<H", len(s)) + s.encode("utf-16-le") + b"\0\0"
    while len(data) % 4:
        data += b"\0"
    hsize = 28
    start = hsize + 4 * len(strings)
    body = struct.pack(f"<{len(strings)}I", *offs) + data
    return struct.pack("<HHIIIIII", 0x0001, hsize, hsize + len(body), len(strings), 0, 0, start, 0) + body


def axml(tree):
    """tree: (tag, {attr: qiymat}, [bolalar]). Atribut qiymati: bool, int yoki str."""
    strings, attrs_used = [], []

    def idx(s):
        if s not in strings:
            strings.append(s)
        return strings.index(s)

    def walk(n):
        for a in n[1]:
            if a not in attrs_used:
                attrs_used.append(a)
        for c in n[2]:
            walk(c)
    walk(tree)
    for a in attrs_used:          # resurs xaritasi bilan mos bo'lishi uchun atribut nomlari pool boshida
        idx(a)
    resmap = [RID.get(a, 0) for a in attrs_used]
    chunks = []

    def elem(n):
        tag, attrs, kids = n
        ab = b""
        for a, v in attrs.items():
            if isinstance(v, bool):
                raw, dtype, data = 0xFFFFFFFF, 0x12, 0xFFFFFFFF if v else 0
            elif isinstance(v, int):
                raw, dtype, data = 0xFFFFFFFF, 0x10, v
            else:
                raw, dtype, data = idx(v), 0x03, idx(v)
            ab += struct.pack("<IIIHBBI", 0xFFFFFFFF, idx(a), raw, 8, 0, dtype, data)
        head = struct.pack("<II", 0, 0xFFFFFFFF) + struct.pack("<IIHHHHHH", 0xFFFFFFFF, idx(tag), 20, 20, len(attrs), 0, 0, 0)
        chunks.append(struct.pack("<HHI", 0x0102, 16, 8 + len(head) + len(ab)) + head + ab)
        for c in kids:
            elem(c)
        tail = struct.pack("<II", 0, 0xFFFFFFFF) + struct.pack("<II", 0xFFFFFFFF, idx(tag))
        chunks.append(struct.pack("<HHI", 0x0103, 16, 8 + len(tail)) + tail)
    elem(tree)
    rm = struct.pack("<HHI", 0x0180, 8, 8 + 4 * len(resmap)) + struct.pack(f"<{len(resmap)}I", *resmap)
    body = _pool(strings) + rm + b"".join(chunks)
    return struct.pack("<HHI", 0x0003, 8, 8 + len(body)) + body


# --- protobuf yozuvchi (aab) ---

def _vi(n):
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out += bytes([b | 0x80])
        else:
            return out + bytes([b])


def _ld(num, data):
    return _vi(num << 3 | 2) + _vi(len(data)) + data


def proto(tree):
    tag, attrs, kids = tree
    el = _ld(3, tag.encode())
    for a, v in attrs.items():
        at = _ld(1, appaudit.ANDROID_NS.encode()) + _ld(2, a.encode())
        if isinstance(v, bool):
            at += _ld(3, (b"true" if v else b"false"))
        else:
            at += _ld(3, str(v).encode())
        if a in RID:
            at += _vi(5 << 3) + _vi(RID[a])
        el += _ld(4, at)
    for c in kids:
        el += _ld(5, proto(c))
    return _ld(1, el)


def manifest(debuggable=True, backup=None, cleartext=True, target=30):
    app_attrs = {"debuggable": debuggable, "usesCleartextTraffic": cleartext}
    if backup is not None:
        app_attrs["allowBackup"] = backup
    main = ("activity", {"name": "com.example.sinov.Main", "exported": True}, [
        ("intent-filter", {}, [("action", {"name": "android.intent.action.MAIN"}, []),
                               ("category", {"name": "android.intent.category.LAUNCHER"}, [])])])
    prov = ("provider", {"name": "com.example.sinov.Data", "exported": True}, [])
    safe = ("service", {"name": "com.example.sinov.Sync", "exported": True, "permission": "com.example.P"}, [])
    return ("manifest", {"package": "com.example.sinov", "versionName": "1.0", "versionCode": 3}, [
        ("uses-sdk", {"minSdkVersion": 21, "targetSdkVersion": target}, []),
        ("uses-permission", {"name": "android.permission.READ_SMS"}, []),
        ("uses-permission", {"name": "android.permission.INTERNET"}, []),
        ("application", app_attrs, [main, prov, safe]),
    ])


def codes(found):
    return {f[1] for f in found}


class AxmlTest(unittest.TestCase):
    def test_parse_roundtrip(self):
        m = appaudit.parse_axml(axml(manifest()))
        self.assertEqual(m.tag, "manifest")
        self.assertEqual(m.get("package"), "com.example.sinov")
        app = next(m.iter("application"))
        self.assertIs(app.get("debuggable"), True)
        self.assertEqual(next(m.iter("uses-sdk")).get("targetSdkVersion"), 30)

    def test_not_axml(self):
        with self.assertRaises(appaudit.AuditError):
            appaudit.parse_axml(b"<manifest/>")

    def test_proto_roundtrip(self):
        m = appaudit.parse_proto_manifest(proto(manifest()))
        self.assertIs(next(m.iter("application")).get("debuggable"), True)
        self.assertEqual(next(m.iter("uses-sdk")).get("targetSdkVersion"), 30)


class AndroidChecksTest(unittest.TestCase):
    def test_risky_manifest(self):
        found, info = appaudit.android_checks(appaudit.parse_axml(axml(manifest())))
        c = codes(found)
        for want in ("android.debuggable", "android.allowBackup", "android.cleartext", "android.exported.provider",
                     "android.permissions", "android.targetSdk"):
            self.assertIn(want, c)
        self.assertNotIn("android.exported.activity", c)   # LAUNCHER — normal
        self.assertNotIn("android.exported.service", c)    # permission bor
        self.assertEqual(info["paket"], "com.example.sinov")

    def test_clean_manifest(self):
        m = manifest(debuggable=False, backup=False, cleartext=False, target=35)
        m[2][3] = ("application", m[2][3][1], m[2][3][2][:1])
        found, _ = appaudit.android_checks(appaudit.parse_axml(axml(m)))
        self.assertEqual(codes(found), {"android.permissions"})


def _apk(d: Path, extra=None) -> Path:
    p = d / "sinov.apk"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("AndroidManifest.xml", axml(manifest()))
        z.writestr("classes.dex", b"dex\n035\0" + f"key={FAKE_AWS};url={INTERNAL}".encode())
        z.writestr("META-INF/CERT.RSA", b"x")
        for k, v in (extra or {}).items():
            z.writestr(k, v)
    return p


def _ipa(d: Path, plist: dict, prov: dict | None = None, payload=True) -> Path:
    p = d / ("sinov.ipa" if payload else "sinov.zip")
    pre = "Payload/" if payload else ""
    with zipfile.ZipFile(p, "w") as z:
        z.writestr(f"{pre}Sinov.app/Info.plist", plistlib.dumps(plist))
        z.writestr(f"{pre}Sinov.app/Sinov", b"\xcf\xfa\xed\xfe" + INTERNAL.encode())
        if prov is not None:
            z.writestr(f"{pre}Sinov.app/embedded.mobileprovision", b"\x30\x80" + plistlib.dumps(prov) + b"\0sig")
    return p


IOS_PLIST = {"CFBundleIdentifier": "com.example.sinov", "CFBundleShortVersionString": "1.0", "CFBundleVersion": "7",
             "MinimumOSVersion": "13.0", "NSAppTransportSecurity": {"NSAllowsArbitraryLoads": True},
             "NSCameraUsageDescription": "", "NSLocationWhenInUseUsageDescription": "Yaqin filialni ko'rsatish uchun",
             "CFBundleURLTypes": [{"CFBundleURLSchemes": ["sinov"]}]}


class AuditFilesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_apk(self):
        found, info = appaudit.audit(_apk(self.d), "apk")
        c = codes(found)
        self.assertIn("android.debuggable", c)
        self.assertIn("secret.aws", c)
        self.assertIn("url.internal", c)
        self.assertEqual(info["imzo"], "v1 (JAR)")
        self.assertIn("hajm", info)

    def test_aab(self):
        p = self.d / "sinov.aab"
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("base/manifest/AndroidManifest.xml", proto(manifest()))
            z.writestr("base/dex/classes.dex", b"dex")
        self.assertEqual(targets.classify(str(p)).kind, "aab")
        found, _ = appaudit.audit(p, "aab")
        self.assertIn("android.cleartext", codes(found))

    def test_ipa(self):
        prov = {"Entitlements": {"get-task-allow": True}, "ProvisionedDevices": ["sintetik-1"],
                "ExpirationDate": "2027-01-01"}
        found, info = appaudit.audit(_ipa(self.d, IOS_PLIST, prov), "ipa")
        c = codes(found)
        for want in ("ios.ats.arbitrary", "ios.usage.empty", "ios.get-task-allow", "url.internal", "ios.usage"):
            self.assertIn(want, c)
        empty = [f for f in found if f[1] == "ios.usage.empty"]
        self.assertEqual(len(empty), 1)               # faqat kamera — joylashuv sababi to'liq
        self.assertEqual(info["URL sxemalari"], "sinov")
        self.assertIn("1 qurilma", info["profil"])

    def test_ios_app_dir(self):
        app = self.d / "Sinov.app"
        app.mkdir()
        (app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.example.sinov"}))
        (app / "config.json").write_text('{"api": "https://api.example.com"}')
        self.assertEqual(targets.classify(str(app)).kind, "ios-app")
        found, info = appaudit.audit(app, "ios-app")
        self.assertEqual([f for f in found if f[0] != "info"], [])
        self.assertEqual(info["bundle"], "com.example.sinov")

    def test_bad_zip(self):
        p = self.d / "x.apk"
        p.write_bytes(b"not zip")
        with self.assertRaises(appaudit.AuditError):
            appaudit.audit(p, "apk")

    def test_to_cases_levels(self):
        found = [("yuqori", "a", "A", "", "f"), ("o'rta", "b", "B", "tafsilot", "f"), ("info", "c", "C", "", "f")]
        cases, msg = appaudit.to_cases(found, {"paket": "x"}, "error")
        st = {c.classname: c.status for c in cases}
        self.assertEqual(st, {"a": "failed", "b": "skipped", "info": "passed"})
        self.assertIn("C", cases[-1].message)
        cases, _ = appaudit.to_cases(found, {}, "warning")
        self.assertEqual({c.classname: c.status for c in cases}["b"], "failed")
        self.assertIn("yuqori 1, o'rta 1", msg)

    def test_text_pii(self):
        found = appaudit.scan_blob("assets/test.json", b'{"card": "8600 1234 5678 9012"}', set())  # sintetik
        self.assertIn("pii.text", codes(found))


class AuditWiringTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _cfg(self, kinds):
        apk = _apk(self.d)
        data = {"project": {"name": "ilova"}, "targets": {"sinov": {"kind": "apk", "location": str(apk)}},
                "kinds": kinds}
        return config.parse(tomllib.loads(config.dumps(data)))

    def test_config_repo_rules(self):
        cfg = self._cfg({"app.audit": {"repo": "", "driver": "audit"}})
        self.assertEqual(cfg.kinds["app.audit"].repo, "")
        self._cfg({"app.audit": {"repo": "sinov", "driver": "audit"}})
        with self.assertRaises(config.ConfigError):
            self._cfg({"app.audit": {"repo": "yoq", "driver": "audit"}})

    def test_run_suite(self):
        cfg = self._cfg({"app.audit": {"repo": "", "driver": "audit", "fail_on": "warning"}})
        suite = runner.run_builtin(cfg, cfg.kinds["app.audit"], {})
        self.assertEqual(suite.status, "failed")
        self.assertEqual(suite.repo, "_all")
        self.assertTrue(any("debug" in c.name for c in suite.cases if c.status == "failed"))
        self.assertIn("yuqori", suite.message)
        self.assertNotIn(FAKE_AWS, " ".join(c.message for c in suite.cases))

    def test_missing_file_is_error(self):
        cfg = self._cfg({"app.audit": {"repo": "", "driver": "audit"}})
        cfg.targets["sinov"].location = str(self.d / "yoq.apk")
        suite = runner.run_builtin(cfg, cfg.kinds["app.audit"], {})
        self.assertEqual(suite.status, "error")

    def test_cli_init_adds_audit(self):
        apk = _apk(self.d)
        out = self.d / "c.toml"
        with redirect_stdout(io.StringIO()):
            rc = cli.main(["init", str(apk), "--output", str(out)])
        self.assertEqual(rc, 0)
        cfg = config.parse(tomllib.loads(out.read_text()))
        self.assertEqual(cfg.kinds["app.audit"].driver, "audit")
        self.assertEqual(cfg.targets["sinov"].kind, "apk")


class AdapterAuditTest(unittest.TestCase):
    def test_rows_and_backlog(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapters" / "loyihachi"))
        import adapter
        data = {"suites": [{"kind": "app.audit", "repo": "_all", "status": "failed", "message": "", "cases": [
            {"name": "[yuqori] Debug", "status": "failed"}, {"name": "[o'rta] Backup", "status": "failed"},
            {"name": "[past] http", "status": "skipped"}, {"name": "ilova ma'lumoti", "status": "passed"}]}]}
        rows = adapter.rows_for(data, False, None)
        self.assertEqual(rows[0][:3], ("_all", "Ilova auditi", "fail"))
        items = adapter.backlog_items(data)
        self.assertEqual([i[0] for i in items], ["yuqori", "o'rta"])
        self.assertEqual(items[0][2], "")


if __name__ == "__main__":
    unittest.main()
