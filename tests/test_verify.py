import io
import json
import os
import shutil
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from helpers import FIXTURES, TmpHome

import fake_api  # noqa: E402

from sinovchi import cli, config, results
from sinovchi import scenario as scen
from sinovchi import verify

# sintetik tokenlar (fake_api.TOKENS)
TOKENS = {"QA_TOKEN_ALICE": "tok-alice", "QA_TOKEN_BOB": "tok-bob"}

SPEC = """# 0042 — Arizalar

## Qabul mezonlari
- [ ] **AC1** — Foydalanuvchi o'z profilini ko'radi
- [x] **AC2** — Noto'g'ri limit 400 qaytaradi
- **AC3** Eslatma qo'shiladi
- **AC4** Hali ssenariysi yo'q
"""


class ScenarioUnitTest(unittest.TestCase):
    def test_spec_acs_both_formats(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "0042-x.md"
            f.write_text(SPEC, encoding="utf-8")
            self.assertEqual([a for a, _ in scen.spec_acs(f)], ["AC1", "AC2", "AC3", "AC4"])
            self.assertEqual(scen.spec_acs(f)[0][1], "Foydalanuvchi o'z profilini ko'radi")

    def test_render_and_json_path(self):
        self.assertEqual(scen.render({"a": "{{n}}", "b": "x-{{n}}"}, {"n": 5}), {"a": 5, "b": "x-5"})
        with self.assertRaises(scen.ScenarioError):
            scen.render("{{yoq}}", {})
        doc = {"a": {"b": [{"c d": 1}]}}
        self.assertEqual(scen.json_path(doc, '$.a.b[0]["c d"]'), 1)
        with self.assertRaises(KeyError):
            scen.json_path(doc, "$.a.x")

    def test_validation(self):
        ok = {"ac": "AC1", "steps": [{"request": {"method": "GET", "path": "/x"}}]}
        scen.parse(ok)
        bad = [
            {**ok, "ac": "1"},
            {**ok, "type": "mobile"},
            {**ok, "steps": []},
            {**ok, "steps": [{"request": {"method": "GET", "path": "x"}}]},
            {**ok, "steps": [{"request": {"method": "GET", "path": "/x"}, "expect": {"status": "200"}}]},
            {**ok, "steps": [{"request": {"method": "GET", "path": "/x"}, "save": {"id": "id"}}]},
            {**ok, "type": "web", "steps": [{"click": "a", "goto": "/"}]},
            {**ok, "type": "web", "steps": [{"goto": "http://evil"}]},
            {**ok, "type": "web", "steps": [{"fill": {"selector": "#a"}}]},
            {**ok, "extra": 1},
        ]
        for b in bad:
            with self.assertRaises(scen.ScenarioError, msg=str(b)):
                scen.parse(b)
        scen.parse(scen.__dict__["tomllib"].loads(scen.skeleton("AC1", 'matn "qo\'shtirnoq"')))
        scen.parse(scen.__dict__["tomllib"].loads(scen.skeleton("AC2", "x", "web")))


class VerifyTest(TmpHome):
    def setUp(self):
        super().setUp()
        self.srv, self.base = fake_api.start()
        self._env = {k: os.environ.get(k) for k in list(TOKENS) + ["SINOVCHI_PLAYWRIGHT"]}
        os.environ.update(TOKENS)
        self.spec = self.tmp / "0042-arizalar.md"
        self.spec.write_text(SPEC, encoding="utf-8")
        self.sdir = self.tmp / "scen"
        self.sdir.mkdir()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def cfg(self, allow_writes=False, web=False):
        data = {"project": {"name": "demo"}, "repos": {}, "kinds": {},
                "api": {"base_url": self.base, "user": "alice", "allow_writes": allow_writes},
                "security": {"users": {"alice": {"role": "user", "token_env": "QA_TOKEN_ALICE"}}}}
        if web:
            data["web"] = {"base_url": "http://localhost:5173", "timeout": 5}
        return config.parse(data)

    def write(self, name, text):
        (self.sdir / name).write_text(text, encoding="utf-8")

    def http_scenarios(self):
        self.write("AC1.toml", '''ac = "AC1"
title = "Profil"
[[steps]]
name = "Profilni olish"
request = { method = "GET", path = "/api/me" }
expect = { status = 200, json = { "$.name" = "alice" } }
save = { me = "$.name" }
[[steps]]
name = "Arizani ochish"
request = { method = "GET", path = "/api/secure-applications/a-1" }
expect = { status = 200, json = { "$.owner" = "{{me}}" }, absent = ["bob"] }
''')
        self.write("AC2.toml", '''ac = "AC2"
[[steps]]
name = "Noto'g'ri limit"
request = { method = "GET", path = "/api/items", query = { limit = "abc" } }
expect = { status = 400 }
''')
        self.write("AC3.toml", '''ac = "AC3"
[[steps]]
request = { method = "POST", path = "/api/notes", json = { text = "salom" } }
expect = { status = 201 }
''')

    def acc(self, data):
        return next(s for s in data["suites"] if s["kind"] == "acceptance")

    def test_http_verdicts_replay_and_schema(self):
        self.http_scenarios()
        _, run_dir, data = verify.verify(self.cfg(), self.spec, self.sdir, regression=False)
        self.assertEqual(results.check(data), [])
        acc = self.acc(data)
        st = {c["name"].split(" — ")[0]: c for c in acc["cases"]}
        self.assertEqual({k: c["status"] for k, c in st.items()},
                         {"AC1": "passed", "AC2": "failed", "AC3": "error", "AC4": "error"})
        self.assertIn("kutilgan status 400, bo'ldi 500", st["AC2"]["message"])
        self.assertIn("allow_writes", st["AC3"]["message"])
        self.assertIn("ssenariy yo'q", st["AC4"]["message"])
        page = (run_dir / st["AC2"]["media"][0]).read_text(encoding="utf-8")
        self.assertIn("/api/items?limit=abc", page)
        self.assertIn("← 500", page)
        self.assertNotIn("tok-alice", page)  # token replay'ga tushmaydi
        self.assertEqual(acc["message"], "AC: 1/4 o'tdi")
        self.assertEqual(data["gaps"], [])
        html = (run_dir / "report.html").read_text(encoding="utf-8")
        self.assertIn("AC2.html", html)

    def test_writes_allowed_on_dev_stand(self):
        self.http_scenarios()
        _, _, data = verify.verify(self.cfg(allow_writes=True), self.spec, self.sdir, regression=False)
        st = {c["name"][:3]: c["status"] for c in self.acc(data)["cases"]}
        self.assertEqual(st["AC3"], "passed")

    def test_bad_scenario_file_is_error(self):
        self.write("AC1.toml", 'ac = "AC1"\n[[steps]]\nrequest = { method = "GET" }\n')
        _, _, data = verify.verify(self.cfg(), self.spec, self.sdir, regression=False)
        self.assertEqual(self.acc(data)["status"], "error")
        self.assertIn("AC1.toml", self.acc(data)["message"])

    def test_host_not_allowed(self):
        self.write("AC1.toml", 'ac = "AC1"\n[[steps]]\nrequest = { method = "GET", path = "/x" }\n')
        cfg = self.cfg()
        cfg.api.base_url = "http://example.invalid"
        _, _, data = verify.verify(cfg, self.spec, self.sdir, regression=False)
        c = self.acc(data)["cases"][0]
        self.assertEqual(c["status"], "error")
        self.assertIn("ruxsat", c["message"])

    @unittest.skipUnless(shutil.which("node"), "node yo'q")
    def test_web_with_fake_playwright(self):
        os.environ["SINOVCHI_PLAYWRIGHT"] = str(FIXTURES / "fake_playwright")
        self.write("AC1.toml", '''ac = "AC1"
type = "web"
[vars]
# sintetik telefon (redact tekshiruvi uchun)
phone = "+998 00 000 00 00"
[[steps]]
goto = "/login"
[[steps]]
fill = { selector = "#phone", value = "{{phone}}" }
[[steps]]
click = "text=Kirish"
[[steps]]
expect_url = "/login"
''')
        self.write("AC2.toml", '''ac = "AC2"
type = "web"
[[steps]]
goto = "/"
[[steps]]
name = "Xato"
click = "#yoq"
[[steps]]
expect_text = "hech qachon"
''')
        _, run_dir, data = verify.verify(self.cfg(web=True), self.spec, self.sdir, regression=False)
        st = {c["name"][:3]: c for c in self.acc(data)["cases"]}
        self.assertEqual(st["AC1"]["status"], "passed", st["AC1"]["message"])
        media = st["AC1"]["media"]
        self.assertTrue(media[0].endswith("AC1.html"))
        self.assertTrue(any(m.endswith("AC1.webm") for m in media))
        self.assertEqual(sum(m.endswith(".png") for m in media), 4)
        for m in media:
            self.assertTrue((run_dir / m).is_file(), m)
        self.assertEqual(st["AC2"]["status"], "failed")
        self.assertIn("qadam 2 «Xato»: click", st["AC2"]["message"])
        self.assertFalse(list((run_dir / "media" / "acceptance").glob("*.tmp")))
        page = (run_dir / media[0]).read_text(encoding="utf-8")
        self.assertIn("<video", page)
        self.assertNotIn("000 00 00", page)  # sintetik telefon ham redact'dan o'tadi

    def test_web_without_playwright_is_blocked(self):
        os.environ["SINOVCHI_PLAYWRIGHT"] = str(self.tmp / "yoq")
        self.write("AC1.toml", 'ac = "AC1"\ntype = "web"\n[[steps]]\ngoto = "/"\n')
        _, _, data = verify.verify(self.cfg(web=True), self.spec, self.sdir, regression=False)
        c = self.acc(data)["cases"][0]
        self.assertEqual(c["status"], "error")
        self.assertIn("Playwright", c["message"])

    def test_cli_scenario_init_check_and_verify(self):
        p = self.tmp / "config" / "projects"
        p.mkdir(parents=True)
        (p / "demo.toml").write_text(config.dumps({
            "project": {"name": "demo"}, "repos": {}, "kinds": {},
            "api": {"base_url": self.base, "user": "alice"},
            "security": {"users": {"alice": {"role": "user", "token_env": "QA_TOKEN_ALICE"}}}}), encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(["scenario", "init", "-p", "demo", "--spec-file", str(self.spec)]), 0)
            self.assertEqual(cli.main(["scenario", "check", "-p", "demo", "--spec-file", str(self.spec)]), 0)
        d = verify.scenarios_dir("demo", "0042")
        self.assertEqual(sorted(f.name for f in d.iterdir()), ["AC1.toml", "AC2.toml", "AC3.toml", "AC4.toml"])
        with redirect_stdout(out):
            code = cli.main(["verify", "-p", "demo", "--spec-file", str(self.spec), "--no-regression", "-q"])
        self.assertEqual(code, 1)  # qoralamalar /TODO ga boradi → 404
        self.assertIn("Chiqarish mumkinmi: Yo'q", out.getvalue())
