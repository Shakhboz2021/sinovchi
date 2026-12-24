"""0017: litsenziyalar, SBOM, sahifa tezligi va turlarni ro'yxatga olish."""
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from helpers import TmpHome, git_repo

from sinovchi import cli, config, lang, standards, study
from sinovchi.drivers import license as lic
from sinovchi.drivers import webperf
from sinovchi.kinds import all_kinds

MIT = "MIT License\n\nPermission is hereby granted, free of charge, to any person\nobtaining a copy of this software"
NEW = ("sec.infra", "src.license", "web.perf", "db.migration", "test.mutation", "test.coverage", "test.flaky")


class NameTest(unittest.TestCase):
    def test_names(self):
        for raw, want in {"mit": "MIT", "Apache License, Version 2.0": "Apache-2.0", "(MIT OR GPL-3.0-only)": "(MIT OR GPL-3.0-only)", "MIT/Apache-2.0": "MIT OR Apache-2.0",
                          "GNU Lesser General Public License": "LGPL-2.1-or-later", "SEE LICENSE IN x": "", "UNLICENSED": "", "": "", "The Unlicense (Unlicense)": "Unlicense",
                          "GNU General Public License v3": "GPL-3.0-only", "Mening litsenziyam": ""}.items():
            self.assertEqual(lic.normal(raw), want, raw)
        self.assertEqual(lic.normal({"type": "MIT"}), "MIT")
        self.assertEqual(lic.from_text(MIT), "MIT")
        self.assertEqual(lic.from_text("x"), "")

    def test_level(self):
        for e, want in {"MIT": "free", "GPL-3.0-only": "strong", "AGPL-3.0-only": "strong", "LGPL-2.1-only": "weak", "MIT OR GPL-3.0-only": "free", "(MIT AND GPL-2.0-only)": "strong",
                        "GPL-2.0-only WITH Classpath-exception-2.0": "weak", "": "unknown"}.items():
            self.assertEqual(lic.level(e), want, e)
        self.assertTrue(lic.fits("MIT OR GPL-3.0-only", ["MIT"]))
        self.assertFalse(lic.fits("MIT AND GPL-3.0-only", ["MIT"]))


class CheckTest(TmpHome):
    def go(self, **options):
        r = self.tmp / "r"
        if not r.exists():
            git_repo(r)
            pk = {"": {"name": "shop"}}
            for n, x in {"left": {"license": "MIT"}, "copyleft": {"license": "GPL-3.0-only"}, "asbob": {"license": "AGPL-3.0-only", "dev": True}, "@a/ikki": {"license": "MIT OR GPL-3.0-only"},
                         "nomalum": {}, "papkada": {}}.items():
                pk[f"node_modules/{n}"] = {"version": "1.0.0", "resolved": f"https://registry.npmjs.org/{n}/-/x.tgz", **x}
            pk["node_modules/ichki"] = {"version": "2.0.0", "resolved": "https://nexus.example.invalid/ichki.tgz"}
            (r / "package-lock.json").write_text(json.dumps({"lockfileVersion": 3, "packages": pk}))
            d = r / "node_modules" / "papkada"
            d.mkdir(parents=True)
            (d / "package.json").write_text('{"version": "1.0.0"}')
            (d / "LICENSE").write_text(MIT)
        self.run_dir = self.tmp / "run"
        ctx = SimpleNamespace(repo="", repos={"shop": r}, targets={}, fail_on="error", covers=[], options=options, run_dir=self.run_dir, project="shop")
        cases, msg = lic.check(ctx)
        return {c.name.replace("package-lock.json · ", ""): c.status for c in cases if c.classname != "info"}, cases[-1].message, msg

    def test_copyleft_only_when_shipped(self):
        got, info, msg = self.go()
        self.assertEqual(got, {"litsenziya-copyleft @ copyleft 1.0.0": "skipped"})
        self.assertIn("nomalum", info)
        self.assertIn("MIT 2", msg)

    def test_rules_from_config(self):
        self.assertEqual(self.go(deny=["AGPL-*"])[0]["litsenziya-taqiqlangan @ asbob 1.0.0"], "failed")
        self.assertNotIn("litsenziya-taqiqlangan @ @a/ikki 1.0.0", self.go(deny=["GPL-*"])[0])       # MIT varianti tanlanadi
        got = self.go(allow=["MIT"])[0]
        self.assertEqual(got, {"litsenziya-ruxsatsiz @ copyleft 1.0.0": "failed", "litsenziya-noma'lum @ nomalum 1.0.0": "skipped"})

    def test_sbom(self):
        self.go()
        d = json.loads((self.run_dir / "sbom.cdx.json").read_text())
        self.assertEqual((d["bomFormat"], d["specVersion"]), ("CycloneDX", "1.6"))
        by = {c["name"]: c for c in d["components"]}
        self.assertEqual(by["@a/ikki"]["purl"], "pkg:npm/%40a/ikki@1.0.0")
        self.assertEqual(by["@a/ikki"]["licenses"], [{"expression": "MIT OR GPL-3.0-only"}])
        self.assertEqual(by["left"]["licenses"], [{"license": {"id": "MIT"}}])
        self.assertEqual(by["asbob"]["scope"], "excluded")
        self.assertNotIn("purl", by["ichki"])                    # ichki paket ochiq reyestrniki deb yozilmaydi
        self.assertEqual(len({c["bom-ref"] for c in d["components"]}), 7)

    def test_nothing(self):
        r = git_repo(self.tmp / "bosh")
        ctx = SimpleNamespace(repo="", repos={"b": r}, targets={}, fail_on="error", covers=[], options={}, run_dir=self.tmp / "run2", project="b")
        self.assertEqual(lic.check(ctx)["status"], "not_applicable")
        self.assertFalse((self.tmp / "run2").exists())


class SpeedTest(unittest.TestCase):
    def run_(self, **kw):
        return {"status": 200, "LCP": 2000, "CLS": 0.05, "FCP": 1000, "TTFB": 300, "TBT": 100, "what": "img", "moved": "div#a", "count": 3, "bytes": 2048, **kw}

    def state(self, runs, busy=False):
        return {c.name.split(":")[0]: c.status for c in webperf.analyse(runs, busy)[0]}

    def test_limits(self):
        self.assertEqual(set(self.state([self.run_()]).values()), {"passed"})
        self.assertEqual(self.state([self.run_(LCP=2500, CLS=0.1, TBT=200)])["LCP"], "passed")
        got = self.state([self.run_(LCP=2501, CLS=0.26, FCP=3001, TTFB=1800, TBT=601)])
        self.assertEqual(got, {"LCP": "skipped", "CLS": "failed", "FCP": "failed", "TTFB": "skipped", "TBT": "failed"})

    def test_median_and_busy_machine(self):
        self.assertEqual(self.state([self.run_(LCP=9000), self.run_(), self.run_()])["LCP"], "passed")
        got = self.state([self.run_(LCP=9000, CLS=0.5)], busy=True)
        self.assertEqual((got["LCP"], got["CLS"]), ("skipped", "failed"))

    def test_missing_and_down(self):
        self.assertEqual(self.state([self.run_(LCP=None)])["LCP"], "not_applicable")
        self.assertEqual([c.status for c in webperf.analyse([{"fatal": "net::ERR"}])[0]], ["error"])


PAGE = b"""<!doctype html><html lang=en><meta name=viewport content="width=device-width"><title>t</title><body><div id=a style="height:400px;background:#ccc">bir</div>
<script>setTimeout(() => { const d = document.createElement('div'); d.style.height = '500px'; document.body.prepend(d); }, 900)</script></body></html>"""


class BrowserTest(TmpHome):
    def test_jumping_page(self):
        import http.server
        import os
        import shutil
        import threading
        module = os.environ.get("SINOVCHI_TEST_PLAYWRIGHT")
        if not module or not shutil.which("node"):
            self.skipTest("SINOVCHI_TEST_PLAYWRIGHT berilmagan")

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("content-type", "text/html")
                self.end_headers()
                self.wfile.write(PAGE)

            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        cfg = SimpleNamespace(web=SimpleNamespace(base_url=f"http://127.0.0.1:{srv.server_port}/"), allowed_hosts=["127.0.0.1"])
        with mock.patch("sinovchi.drivers.accept.playwright_module", return_value=module):
            r = webperf.check(SimpleNamespace(config=cfg))
        cls = next(c for c in r["cases"] if c.name.startswith("CLS"))
        self.assertEqual(cls.status, "failed", r)
        self.assertIn("div#a", cls.message)
        self.assertEqual(len(r["cases"]), 5)


class RegisterTest(TmpHome):
    def test_everywhere(self):
        for k in NEW:
            self.assertIn(k, all_kinds())
            self.assertIn(k, lang.KINDS)
            self.assertIn(k, study.WHY)
            self.assertIn(k, study.GROUP_OF)
            self.assertIn(k, lang.KIND_TOPIC)
        self.assertIn("sec.infra", standards._known()["CIS 5.5"])

    def test_slow_ones_are_off_and_only_with_tests(self):
        got = {k: on for k, _, on in cli._extra(True, True, ["be.unit:api"])}
        self.assertEqual({k for k, on in got.items() if not on}, {"test.mutation", "test.coverage", "test.flaky"})
        self.assertNotIn("test.flaky", {k for k, *_ in cli._extra(True, False, ["src.secrets"])})
        self.assertEqual([k for k, *_ in cli._extra(False, True, [])], ["web.perf"])


if __name__ == "__main__":
    unittest.main()
