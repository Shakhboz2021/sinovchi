import base64
import json
import os
import shutil
import ssl
import subprocess
import tempfile
import threading
import unittest
import warnings
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401
from sinovchi import config, http, standards
from sinovchi.drivers import anyinput, apictx, rfc, sectest


def b64(d) -> str:
    return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()


def jwt(head, claims, sig="aW16bw"):
    return f"{b64(head)}.{b64(claims)}.{sig}"


def resp(status=200, body=b"", cookies=(), **h):
    return http.Response(status, {k.replace("_", "-"): v for k, v in h.items()}, body, cookies=list(cookies))


def st(cases):
    return {c.name: c.status for c in cases}


class RulesTest(unittest.TestCase):
    def test_ac7_sast(self):
        bad = [(".py", 'jwt.decode(t, options={"verify_signature": ' + "False})", "jwt-tekshiruvsiz"), (".js", "jwt.verify(t, k, { algorithms: ['none'] })", "jwt-tekshiruvsiz"),
               (".java", "Algorithm.none()", "jwt-tekshiruvsiz"), (".go", "p.ParseUnverified(t, c)", "jwt-tekshiruvsiz"), (".cs", "ValidateIssuerSigningKey = false,", "jwt-tekshiruvsiz"),
               (".py", "ssl.SSLContext(ssl.PROTOCOL_TLSv1)", "eski-tls"), (".js", "minVersion: 'TLSv1.1'", "eski-tls"), (".go", "MinVersion: tls.VersionTLS10", "eski-tls"),
               (".java", 'SSLContext.getInstance("TLSv1.1")', "eski-tls"), (".cs", "SecurityProtocolType.Tls11", "eski-tls"),
               (".dart", "'grant_type': 'password',", "oauth-eski-oqim"), (".js", "`${u}?response_type=token&x`", "oauth-eski-oqim")]
        for ext, line, rule in bad:
            with self.subTest(line):
                self.assertIn(rule, [f[1] for f in sectest.scan_code(line, "src/a" + ext, ext)])
        good = [(".py", 'jwt.decode(t, k, algorithms=["RS256"])'), (".py", "ssl.PROTOCOL_TLS_CLIENT"), (".py", "TLSVersion.TLSv1_2"), (".js", "minVersion: 'TLSv1.2'"),
                (".go", "tls.VersionTLS12"), (".java", 'SSLContext.getInstance("TLS")'), (".java", 'SSLContext.getInstance("TLSv1.2")'), (".cs", "SecurityProtocolType.Tls12"),
                (".dart", "'grant_type': 'authorization_code'"), (".js", "response_type=code"), (".js", "response_type: 'token_info'"), (".cs", "ValidateLifetime = true")]
        for ext, line in good:
            with self.subTest(line):
                self.assertEqual(sectest.scan_code(line, "src/a" + ext, ext), [])
        self.assertEqual(standards.expand(standards.case_refs("sec.sast", "jwt-tekshiruvsiz @ a.py:1")), ["CWE-347", "A04:2025", "RFC 8725"])

    def test_ac6_json(self):
        with tempfile.TemporaryDirectory() as t:
            r = Path(t)
            (r / "nan.json").write_text('{"a": NaN}')
            (r / "ikki.json").write_text('{"x": {"a": 1, "a": 2}, "b": {"a": 1}}')
            (r / "ok.json").write_text('{"a": {"a": 1}}')
            seen = set()
            found = {f[2]: (f[0], f[1]) for f in anyinput.formats(r, seen)[0]}
        self.assertEqual(found, {"nan.json": ("error", "format-xato"), "ikki.json": ("warning", "json-takror-kalit")})
        self.assertEqual(seen, {"RFC 8259"})

    def test_ac5_formats(self):
        for v, ok in (("2026-01-02T03:04:05Z", 1), ("2026-01-02T03:04:05.123+05:00", 1), ("2026-06-30T23:59:60Z", 1), ("2026-01-02T03:04:05", 0),
                      ("2026-13-02T03:04:05Z", 0), ("2026-01-02 030405Z", 0), ("2026-01-02T03:04Z", 0)):
            self.assertEqual(rfc.rfc3339(v) is not None, bool(ok), v)
        schema = {"type": "array", "items": {"$ref": "#/X"}}
        root = {"X": {"properties": {"at": {"type": "string", "format": "date-time"}, "id": {"type": "string", "format": "uuid"}, "u": {"type": "string", "format": "uri"}}}}
        seen = rfc.Seen()
        rfc.formats([{"at": "2026-01-02T03:04:05", "id": "maxfiy-qiymat", "u": "https://x.invalid/a?b=1"}], schema, root, seen, "GET /a")
        got = {c.name: (c.status, c.message) for c in seen.cases()}
        self.assertEqual([got[f"RFC {n}"][0] for n in ("3339 · sana va vaqt", "9562 · UUID", "3986 · havola")], ["skipped", "skipped", "passed"])
        self.assertIn("GET /a $[].at", got["RFC 3339 · sana va vaqt"][1])
        self.assertNotIn("maxfiy", str(got))

    def test_responses(self):
        s = rfc.Seen()
        s.response("GET /a", resp(401))
        s.response("GET /b", resp(200, b'{"x": NaN}', content_type="application/json"))
        s.response("GET /c", resp(400, b'{"status": 500}', content_type="application/problem+json"))
        s.response("GET /d", resp(405, allow="GET"))
        self.assertEqual(st(s.cases()), {"RFC 9110 · 401 da WWW-Authenticate": "skipped", "RFC 9110 · 405 da Allow": "passed",
                                         "RFC 8259 · javob JSON'i": "skipped", "RFC 9457 · xato javobi": "skipped"})
        self.assertTrue(standards.is_warning("be.security", {"status": "skipped", "message": "m", "name": "RFC 9110 · x"}))
        self.assertFalse(standards.is_warning("be.security", {"status": "skipped", "message": "m", "name": "401 · x"}))


class SiteTest(unittest.TestCase):
    def go(self, base, r, **pages):
        seen = []

        def request(method, url, allowed, headers=None, body=None, timeout=10):
            seen.append(method)
            key = "head" if method == "HEAD" else "sec" if url.endswith("security.txt") else "plain"
            return pages.get(key, resp(200 if key == "head" else 404))
        with mock.patch.object(http, "request", request):
            out = {c.name.split(" · ", 1)[1]: c for c in rfc.site(base, r, ["x.invalid"])}
        self.assertLessEqual(set(seen), {"GET", "HEAD"})
        return out

    def test_ac3_bad(self):
        out = self.go("https://x.invalid", resp(200, b"x", ["sid=maxfiy; Secure"], cache_control="public, max-age=60"), head=resp(405), plain=resp(200, b"x"),
                      sec=resp(200, b"Contact: mailto:a\nExpires: 2020-01-01T00:00:00Z\n", content_type="text/plain"))
        self.assertEqual({k: c.status for k, c in out.items()}, {"Content-Type": "skipped", "HEAD so'rovi": "skipped", "HSTS": "skipped", "HTTP'dan HTTPS'ga o'tkazish": "skipped",
                                                                "cookie nomi": "passed", "cookie'li javob keshi": "skipped", "security.txt": "skipped"})
        self.assertIn("muddati o'tgan", out["security.txt"].message)
        self.assertNotIn("maxfiy", str(out))

    def test_ac3_good(self):
        out = self.go("https://x.invalid", resp(200, b"x", content_type="text/html", strict_transport_security="max-age=31536000; includeSubDomains"),
                      plain=resp(301, location="https://x.invalid/"))
        self.assertEqual({c.status for k, c in out.items() if k != "security.txt"}, {"passed"})
        self.assertEqual(out["security.txt"].status, "not_applicable")
        for v, ok in (("max-age=0", 0), ("includeSubDomains", 0), ('includeSubDomains; max-age="5"', 1), ("", 0)):
            self.assertEqual(rfc.hsts(v) == "", bool(ok), v)

    def test_localhost_has_no_transport_checks(self):
        self.assertNotIn("HSTS", self.go("http://127.0.0.1:1", resp(200, b"x")))
        self.assertIn("MUST NOT", self.go("http://x.invalid", resp(200, b"x", strict_transport_security="max-age=1"))["HSTS"].message)

    def test_security_txt(self):
        ok = resp(200, b"Contact: https://x.invalid\nExpires: 2027-01-01T00:00:00z\n", content_type="text/plain; charset=utf-8")
        self.assertEqual(rfc.security_txt(ok, datetime(2026, 1, 1, tzinfo=timezone.utc)).status, "passed")
        self.assertEqual(rfc.security_txt(resp(200, b"<html>SPA</html>")).status, "not_applicable")


@unittest.skipUnless(shutil.which("openssl"), "openssl yo'q")
class TlsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = tempfile.TemporaryDirectory()
        cls.pem = str(Path(cls.t.name) / "c.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", cls.pem + ".key", "-out", cls.pem, "-days", "2",
                        "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls.t.cleanup()

    def serve(self, low, high):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(self.pem, self.pem + ".key")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ctx.minimum_version, ctx.maximum_version = low, high
        if low < ssl.TLSVersion.TLSv1_2:
            ctx.set_ciphers("ALL:@SECLEVEL=0")
        srv = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        srv.handle_error = lambda *a: None
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv.server_port

    def test_ac2_modern(self):
        port = self.serve(ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3)
        out = rfc.tls("localhost", port, ssl.create_default_context(cafile=self.pem))
        got = st(out)
        self.assertEqual((got["RFC 9325 · TLS 1.3"], got["RFC 8996 · eski TLS o'chirilgan"]), ("passed", "passed"))
        self.assertIn("kundan keyin tugaydi", next(c.message for c in out if c.name == "RFC 5280 · sertifikat"))

    def test_ac2_old(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            port = self.serve(ssl.TLSVersion.TLSv1, ssl.TLSVersion.TLSv1_2)
        got = st(rfc.tls("localhost", port, ssl.create_default_context(cafile=self.pem)))
        self.assertEqual((got["RFC 9325 · TLS 1.3"], got["RFC 8996 · eski TLS o'chirilgan"]), ("skipped", "failed"))

    def test_ac2_certificate(self):
        port = self.serve(ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3)
        self.assertEqual(st(rfc.tls("localhost", port))["RFC 5280 · sertifikat"], "skipped")                 # noma'lum beruvchi
        self.assertEqual(st(rfc.tls("127.0.0.1", port, ssl.create_default_context(cafile=self.pem)))["RFC 9525 · sertifikat"], "failed")

    def test_ac2_unreachable(self):
        self.assertEqual(st(rfc.tls("127.0.0.1", 1)), {"TLS": "not_applicable"})

    def test_ac2_only_old(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            port = self.serve(ssl.TLSVersion.TLSv1_1, ssl.TLSVersion.TLSv1_1)
        self.assertEqual(st(rfc.tls("localhost", port, ssl.create_default_context(cafile=self.pem))),
                         {"RFC 8996 · eski TLS o'chirilgan": "failed", "RFC 9325 · TLS 1.2": "failed"})


class TokenTest(unittest.TestCase):
    def run_tokens(self, trusting, claims, public=False):
        good, sent = jwt({"alg": "RS256"}, claims), []

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                tok = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
                sent.append(self.command)
                ok = public or tok == good or trusting and tok.endswith(".") and rfc.token(tok)[0]["alg"] == "none"
                self.send_response(200 if ok else 401)
                self.end_headers()

            def log_message(self, *a):
                pass
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with tempfile.TemporaryDirectory() as t, mock.patch.dict(os.environ, {"QA_T": good}):
            spec = Path(t) / "o.json"
            spec.write_text(json.dumps({"openapi": "3.0.0", "security": [{"b": []}], "paths": {"/me": {"get": {"responses": {"200": {}}}}}}))
            cfg = config.parse({"project": {"name": "p"}, "api": {"base_url": f"http://127.0.0.1:{srv.server_port}", "spec": str(spec)}, "safety": {"allowed_hosts": ["127.0.0.1"]},
                                "security": {"users": {"a": {"role": "r", "token_env": "QA_T"}}}})
            out = rfc.tokens(apictx.ApiContext(cfg))
        self.assertNotIn(good.split(".")[1], str(out))
        self.assertEqual(set(sent) - {"GET"}, set())
        return st(out)

    def test_ac4(self):
        name = "RFC 8725 · imzosiz token rad etiladi"
        got = self.run_tokens(True, {"sub": "a"})
        self.assertEqual((got[name], got["RFC 7519 · token muddati (exp)"], got["RFC 8725 · token imzolangan"]), ("failed", "skipped", "passed"))
        got = self.run_tokens(False, {"sub": "a", "exp": 9e9})
        self.assertEqual((got[name], got["RFC 7519 · token muddati (exp)"]), ("passed", "passed"))
        self.assertNotIn(name, self.run_tokens(False, {"sub": "a"}, public=True))

    def test_not_jwt(self):
        self.assertIsNone(rfc.token("tok-alice"))
        self.assertIsNone(rfc.token("a.b.c"))


class CookieTest(unittest.TestCase):
    def test_ac8_tls_only_to_allowed_host(self):
        with mock.patch.object(rfc, "tls") as tls, self.assertRaises(http.HostNotAllowed):
            sectest.dast("https://x.invalid", ["y.invalid"])
        tls.assert_not_called()

    def test_every_cookie_is_seen(self):
        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Set-Cookie", "sid=1")
                self.send_header("Set-Cookie", "til=secure-httponly; HttpOnly; SameSite=Lax")
                self.end_headers()

            def log_message(self, *a):
                pass
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        got = st(sectest.dast(f"http://127.0.0.1:{srv.server_port}", ["127.0.0.1"]))
        self.assertEqual((got["cookie bayroqlari: sid"], got["cookie bayroqlari: til"]), ("skipped", "passed"))


if __name__ == "__main__":
    unittest.main()
