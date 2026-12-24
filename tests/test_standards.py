import json
import os
import re
import shutil
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from helpers import TmpHome, git_repo

from sinovchi import cli, config, exporters, handoff, results, standards
from sinovchi import run as runner
from sinovchi.drivers import accept, sectest, static, websmoke
from sinovchi.results import Case, Suite

TLS = "requests.get(u, verify=" + "False)\n"


def row(data, key, rid):
    return next(r for s in standards.coverage(data) if s["key"] == key for r in s["rows"] if r["id"] == rid)


def as_data(*suites):
    standards.annotate(list(suites))
    run = results.Run(project="p", run_id="20260101-000000", started="2026-01-01T00:00:00+00:00", suites=list(suites))
    data = run.to_dict()
    assert not results.check(data), results.check(data)
    return data


class MapTest(unittest.TestCase):
    def test_catalog(self):
        n = {s["key"]: len(s["items"]) for s in standards.catalog()["standards"]}
        self.assertEqual(n, {"owasp": 10, "api": 10, "masvs": 24, "cis": 44, "wcag": 55, "rfc": 22, "cwe25": 25, "iso": 9})
        for s in standards.catalog()["standards"]:
            for i in s["items"]:
                self.assertTrue(i["url"].startswith("https://") and all(i["title"]), i)

    def test_every_rule_has_a_number(self):
        self.assertEqual({r[0] for r in sectest.RULES}, set(standards.SAST))
        used = {*standards.SAST.values(), *standards.LEAK.values(), *standards.OTHER.values(), *standards.COOKIE.values(),
                *(r for v in standards.APP.values() for r in v), *(r for _, v in standards.API for r in v)}
        self.assertFalse(used & {"CWE-20", "CWE-285", "CWE-693", "CWE-755"})       # MITRE: moslash uchun emas
        known = {i["id"] for s in standards.catalog()["standards"] for i in s["items"]}
        self.assertEqual({r for r in used if not r.startswith("CWE-")} - known, set())
        self.assertEqual({f"WCAG {n}" for n in standards.WCAG_AUTO} - known, set())
        for r in used:
            self.assertTrue(standards.url(r), r)

    def test_ac1_owasp_comes_from_cwe(self):
        self.assertEqual(standards.expand(["CWE-295"]), ["CWE-295", "A07:2025"])
        self.assertEqual(standards.expand(["CWE-295"], mobile=True), ["CWE-295", "A07:2025", "MASVS-NETWORK-1"])
        self.assertEqual(standards.case_refs("app.audit", "x: [yuqori] a", "x.android.exported.activity"), ["CWE-926", "MASVS-PLATFORM-1"])
        self.assertEqual(standards.case_refs("be.security", "IDOR · GET /a/{id}"), ["CWE-639", "API1:2023"])
        self.assertEqual(standards.case_refs("sec.dast", "cookie bayroqlari: sid", "", "yo'q: samesite"), ["CWE-1275", "RFC 6265"])
        self.assertEqual(standards.case_refs("be.unit", "test_cwe"), [])

    def test_ac2_failed_check_covers_nothing(self):
        d = as_data(Suite("sec.sast", "_all", "", status="error", message="x"))
        self.assertEqual(row(d, "owasp", "A05:2025")["state"], "off")
        d = as_data(Suite("be.security", "_all", "", status="error", cases=[
            Case("401 · GET /a", "error"), Case("IDOR · GET /a", "skipped", message="yozuvchi operatsiya"), Case("rate limit · GET /a", "passed")]))
        self.assertEqual([row(d, "api", f"API{n}:2023")["state"] for n in (1, 2, 4)], ["off", "off", "clean"])

    def test_ac3_manual(self):
        d = as_data(Suite("sec.sast", "_all", "", status="passed", cases=[Case("ma'lumot", "passed")], covers=["CWE-89"]))
        self.assertEqual([row(d, "owasp", x)["state"] for x in ("A05:2025", "A03:2025", "A09:2025", "A04:2025")], ["clean", "off", "manual", "off"])
        self.assertEqual(row(d, "iso", "ISO safety")["state"], "manual")
        self.assertFalse(next(s for s in standards.coverage(d) if s["key"] == "masvs")["relevant"])

    def test_top25_parent(self):
        d = as_data(Suite("sec.sast", "_all", "", status="passed", cases=[Case("kod-bajarish @ a.py:1", "skipped", message="m")]))
        self.assertEqual((row(d, "cwe25", "CWE-94")["state"], row(d, "cwe25", "CWE-94")["warn"]), ("found", 1))

    def test_ac5_dismissed_is_not_a_problem(self):
        c = Case("xss @ a.js:1", "failed", message="m")
        s = Suite("sec.sast", "_all", "", status="failed", cases=[c])
        as_data(s)
        c.status, c.was, c.dismissed = "not_applicable", "failed", "namuna"
        self.assertEqual(row(as_data(s), "owasp", "A05:2025")["state"], "clean")

    def test_ac7_sarif(self):
        d = as_data(Suite("sec.sast", "_all", "", status="failed", cases=[Case("tls-tekshiruvsiz @ a.py:2", "failed", message="m")]))
        with TmpDir() as t:
            exporters.sarif(d, t)
            rule = json.loads((t / "findings.sarif").read_text())["runs"][0]["tool"]["driver"]["rules"][0]
            self.assertIn("external/cwe/cwe-295", rule["properties"]["tags"])
            self.assertEqual(rule["helpUri"], "https://cwe.mitre.org/data/definitions/295.html")
            (t / "x.sarif").write_text(json.dumps({"runs": [{"tool": {"driver": {"rules": [
                {"id": "py.sql", "properties": {"tags": ["CWE-089: SQL"]}}]}}, "results": [{"ruleId": "py.sql", "level": "error", "message": {"text": "sql"}}]}]}))
            got = static.sarif(t / "x.sarif", t)
        cases, _ = static.to_cases(got, "error")
        d = as_data(Suite("be.static", "r", "semgrep", status="failed", cases=cases))
        self.assertEqual(d["suites"][0]["cases"][0]["refs"], ["CWE-89", "A05:2025"])

    def test_ac8_pages(self):
        d = as_data(Suite("sec.sast", "_all", "", status="failed", cases=[Case("tls-tekshiruvsiz @ a.py:2", "failed", message="m")], covers=["CWE-89"]))
        for lang, word in (("uz", "sertifikati emas"), ("ru", "не сертификат"), ("en", "not a certificate")):
            page = handoff.standards_page(d, lang)
            self.assertIn(word, page)
            self.assertIn("a.py:2", page)
            self.assertIn("CWE-295", handoff.person(d, lang))
        self.assertTrue(handoff._title(standards.coverage(d)[2]["rows"][0], "uz").startswith("Talab: "))
        self.assertIn("Standard: CWE-295, A07:2025 (https://cwe.mitre.org/data/definitions/295.html)", handoff.fix_md(d))


class TmpDir:
    def __enter__(self):
        import tempfile
        self.t = tempfile.TemporaryDirectory()
        return Path(self.t.name)

    def __exit__(self, *a):
        self.t.cleanup()


class RunTest(TmpHome):
    def go(self, name, text):
        repo = git_repo(self.tmp / "src")
        (repo / name).write_text(text)
        cfg = config.parse({"project": {"name": "p"}, "repos": {"r": {"path": str(repo)}},
                            "kinds": {"sec.sast": {"repo": "", "driver": "sast"}, "src.secrets": {"repo": "", "driver": "secrets"}}})
        return runner.run(cfg)[1:]

    def test_ac4_language(self):
        d, data = self.go("a.rs", "fn main() {}\n")
        self.assertEqual(row(data, "owasp", "A07:2025")["kinds"], ["src.secrets"])      # TLS qoidasi Rust'da yo'q
        self.assertNotIn("CWE-295", next(s for s in data["suites"] if s["kind"] == "sec.sast")["covers"])
        self.assertTrue((d / "standards.uz.html").is_file())

    def test_python(self):
        _, data = self.go("a.py", "import requests\n" + TLS)
        c = next(c for s in data["suites"] for c in s["cases"] if "tls" in c["name"])
        self.assertEqual(c["refs"], ["CWE-295", "A07:2025"])
        self.assertEqual(row(data, "owasp", "A07:2025")["bad"], 1)


class WcagTest(unittest.TestCase):
    def test_ac6_levels(self):
        r = lambda i, *c: {"id": i, "help": "h", "crit": list(c), "n": 1, "where": ["img"]}
        views = [{"name": "kompyuter", "axe": {"bad": [r("image-alt", "1.1.1"), r("color-contrast", "1.4.3")], "ok": [r("bypass", "2.4.1")], "ask": [r("x")]}},
                 {"name": "telefon", "axe": {"bad": [r("image-alt", "1.1.1")], "ok": [], "ask": []}}]
        cases, seen, ask = websmoke.wcag(views)
        self.assertEqual([(c.name, c.status) for c in cases], [("WCAG: color-contrast", "skipped"), ("WCAG: image-alt", "failed")])
        self.assertEqual((seen, ask), (["WCAG 1.1.1", "WCAG 1.4.3", "WCAG 2.4.1"], 1))
        self.assertEqual(websmoke.wcag([{"name": "kompyuter"}]), ([], [], 0))

    def page(self, module):
        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Security-Policy", "default-src 'self'")
                self.end_headers()
                self.wfile.write(b"<html lang=en><title>t</title><main><h1>salom</h1><img src=/a.png><p style='color:#bbb;background:#fff'>matn</p></main>")

            def log_message(self, *a):
                pass
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with TmpDir() as t, mock.patch.object(accept, "playwright_module", return_value=module):
            ctx = mock.Mock(run_dir=t, covers=[], config=mock.Mock(web=mock.Mock(base_url=f"http://127.0.0.1:{srv.server_port}/"), allowed_hosts=["127.0.0.1"]))
            return websmoke.check(ctx), ctx.covers

    def test_real_browser(self):
        module = os.environ.get("SINOVCHI_TEST_PLAYWRIGHT")
        if not module or not shutil.which("node") or not (Path(module).parent / "axe-core").is_dir():
            self.skipTest("SINOVCHI_TEST_PLAYWRIGHT=<…/node_modules/playwright> berilmagan")
        out, covers = self.page(module)
        st = {c.name: c.status for c in out["cases"]}
        self.assertEqual(st.get("WCAG: image-alt"), "failed", out)
        self.assertIn("WCAG 2.4.2", covers)
        self.assertNotIn("rasmlarda alt, maydonlarda nom", st)


if __name__ == "__main__":
    unittest.main()
