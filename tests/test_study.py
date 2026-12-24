"""0005: o'rganish, takliflar, SAST va DAST."""
import io
import json
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from helpers import TmpHome, git_repo

from sinovchi import cli, config, http, paths, study, targets
from sinovchi import run as runner
from sinovchi.drivers import sectest

GH = "gh" + "p_" + "a1B2" * 9          # sintetik


def sh(*args):
    out = io.StringIO()
    with redirect_stdout(out), redirect_stderr(out):
        code = cli.main(list(args))
    return code, out.getvalue()


class StudyTest(TmpHome):
    def study(self, thing, name="p"):
        code, out = sh("study", str(thing), "--name", name)
        self.assertEqual(code, 0, out)
        d = study.profile_dir(name)
        return json.loads((d / "profile.json").read_text()), (d / "context.md").read_text()

    def project(self):
        r = git_repo(self.tmp / "shop")
        (r / "tests").mkdir(exist_ok=True)
        marker = self.tmp / "ishladi"
        rules = "\n".join(f"    if x == {i}:\n        return {i}" for i in range(10))
        (r / "pyproject.toml").write_text('[project]\nname = "shop"\ndependencies = ["fastapi", "psycopg"]\n')
        (r / "payment_rules.py").write_text(f"open({str(marker)!r}, 'w')\ndef fee(x):\n{rules}\n")
        (r / "discount.py").write_text(f"def d(x):\n{rules}\n")
        (r / "api.py").write_text("@" + "app.get('/a')\ndef a(): ...\n@" + "router.post('/b')\ndef b(): ...\n")
        (r / "tests" / "test_discount.py").write_text("import unittest\n")
        (r / "README.md").write_text(f"# Shop\n\nDo'kon uchun to'lov xizmati, aloqa: +998 90 {'123 45 67'} raqami.\n")
        (r / ".env").write_text(f"T={GH}\n")
        return r, marker

    def test_ac1_ac2_profile_without_running(self):
        r, marker = self.project()
        data, ctx = self.study(r)
        p = data["profile"]
        self.assertEqual(p["languages"][0]["name"], "Python")
        self.assertEqual(p["frameworks"], ["FastAPI", "PostgreSQL"])
        self.assertEqual((p["endpoints"], p["tests"]), (2, 1))
        self.assertEqual([x["file"] for x in p["untested"]], ["payment_rules.py"])     # discount'ning testi bor
        self.assertEqual((p["unreached"], p["untested"][0]["reached"]), (1, False))
        self.assertIn("payment_rules.py", ctx)
        self.assertFalse(marker.exists())
        self.assertEqual(runner.list_runs("p"), [])

    def test_untested_follows_imports(self):
        """0014: nomi mos bo'lmasa ham test bevosita ishlatadigan fayl «testsiz» emas; bilvosita yetgani alohida belgilanadi."""
        r, _ = self.project()
        rules = "\n".join(f"    if x == {i}:\n        return {i}" for i in range(10))
        (r / "direct.py").write_text(f"import deep\ndef a(x):\n{rules}\n")
        (r / "deep.py").write_text(f"def b(x):\n{rules}\n")
        (r / "tests" / "test_flow.py").write_text("import direct\n")
        data, ctx = self.study(r)
        self.assertEqual({x["file"]: x["reached"] for x in data["profile"]["untested"]}, {"deep.py": True, "payment_rules.py": False})
        self.assertEqual(data["profile"]["unreached"], 1)
        self.assertRegex(ctx, r"payment_rules\.py .*hech bir test yetmaydi")

    def test_ac3_ac5_suggestions(self):
        r, _ = self.project()
        by = {s["id"]: s for s in self.study(r)[0]["suggestions"]}
        self.assertEqual(by["sec.sast"]["group"], "security")
        self.assertTrue(by["sec.sast"]["recommended"])
        self.assertEqual((by["be.unit"]["state"], by["be.unit"]["recommended"], by["be.unit"]["runs_code"]), ("ready", False, True))
        self.assertEqual(by["write.business"]["state"], "write")
        self.assertIn("payment_rules.py", by["write.business"]["prompt"])
        self.assertEqual({by[i]["state"] for i in ("setup.api", "setup.authz", "setup.load")}, {"setup"})
        self.assertTrue(all(s["why"] and s["title"] for s in by.values()))
        self.assertTrue(all(s["need"] for s in by.values() if s["state"] == "setup"))

    def test_ac4_missing_tool_is_setup(self):
        r, _ = self.project()
        with mock.patch("sinovchi.study.shutil.which", return_value=None):
            by = {s["id"]: s for s in self.study(r)[0]["suggestions"]}
        self.assertEqual(by["be.unit"]["state"], "setup")
        self.assertIn("o'rnatilgan", by["be.unit"]["need"])

    def test_ac6_no_secret_values(self):
        r, _ = self.project()
        (r / "conf.py").write_text(f"token = '{GH}'\n")
        real = Path.read_bytes

        def guard(p):
            self.assertNotEqual(p.name, ".env")
            return real(p)
        with mock.patch.object(Path, "read_bytes", guard):
            self.study(r)
        for f in study.profile_dir("p").iterdir():
            self.assertNotIn(GH, f.read_text())
            self.assertNotIn("123 45 67", f.read_text())

    def test_other_inputs(self):
        f = self.tmp / "x.json"
        f.write_text("{}")
        data, _ = self.study(f, "fayl")
        self.assertEqual({s["state"] for s in data["suggestions"]}, {"ready"})
        self.assertIn("src.formats", [s["id"] for s in data["suggestions"]])
        self.assertEqual(targets.classify("docker://reg.invalid:5000/acme/app:1.2").name, "app")
        self.assertEqual(targets.classify("docker://alpine:3").name, "alpine")

    def test_old_config_gets_new_checks_once(self):
        r, _ = self.project()
        cfg = paths.project_config("eski")
        cfg.parent.mkdir(parents=True)
        cfg.write_text(f'# izohim\n[project]\nname = "eski"\n[repos.r]\npath = "{r}"\nstack = "python"\n[kinds."src.formats"]\nrepo = ""\ndriver = "formats"\n')
        for _ in range(2):
            self.assertEqual(sh("study", "-p", "eski")[0], 0)
        self.assertIn("# izohim", cfg.read_text())
        self.assertEqual(cfg.read_text().count("sec.sast"), 1)

    def test_flutter_android_shell_is_not_a_project(self):
        from sinovchi import detect
        r = self.tmp / "app"
        (r / "android/app/src/test").mkdir(parents=True)
        (r / "pubspec.yaml").write_text("name: app\ndependencies:\n  flutter:\n    sdk: flutter\n")
        (r / "android/build.gradle").write_text("")
        self.assertEqual([rel for rel, _ in detect.projects(r)], [""])
        (r / "android/app/src/test/FeeTest.kt").write_text("")
        d = dict(detect.projects(r))["android"]
        self.assertIn(":app:test", d["kinds"]["be.unit"]["cmd"])

    def test_run_only_chosen_exact(self):
        r, _ = self.project()
        self.study(r)
        cfg = config.load(paths.project_config("p"))
        cfg.kinds["be.unit:b"] = config.KindConf("be.unit:b", "shop", ["true"])
        self.assertEqual([k.id for k in runner.select(cfg, ["=be.unit"])], ["be.unit"])
        self.assertEqual([k.id for k in runner.select(cfg, ["be.unit"])], ["be.unit", "be.unit:b"])
        self.assertEqual(sh("run", "-p", "p", "-k", "=sec.sast", "-q")[0], 0)
        data = json.loads((runner.find_run("p", "latest") / "results.json").read_text())
        self.assertEqual([s["kind"] for s in data["suites"]], ["sec.sast", "regression"])


class SastTest(unittest.TestCase):
    def rules(self, line, ext):
        return [(s, r) for s, r, _, _ in sectest.scan_code(line, "src/a" + ext, ext)]

    def test_ac7_bad(self):
        for ext, line, want in (
            (".py", "requests.get(u, verify=False)", ("error", "tls-tekshiruvsiz")),
            (".go", "TLSClientConfig: &tls.Config{InsecureSkipVerify: true}", ("error", "tls-tekshiruvsiz")),
            (".dart", "c.badCertificateCallback = (a, b, d) => true;", ("error", "tls-tekshiruvsiz")),
            (".py", "subprocess.run(cmd, shell=True)", ("warning", "buyruq-inyeksiya")),
            (".js", "exec(`rm ${x}`)", ("warning", "buyruq-inyeksiya")),
            (".py", 'cur.execute(f"SELECT * FROM t WHERE id = {x}")', ("warning", "sql-birlashtirish")),
            (".java", 'q = "select a from t where id = " + id;', ("warning", "sql-birlashtirish")),
            (".js", "el.innerHTML = data.name", ("warning", "xss")),
            (".java", 'MessageDigest.getInstance("MD5")', ("warning", "zaif-kripto")),
            (".js", "const otp = Math.random() * 9999", ("warning", "zaif-tasodif")),
            (".py", "x = yaml.load(f)", ("warning", "xavfli-deserializatsiya")),
            (".kt", 'val u = "http://' + 'api.dokon.uz/v1"', ("warning", "ochiq-http")),
        ):
            self.assertIn(want, self.rules(line, ext), line)

    def test_ac7_good(self):
        for ext, line in ((".py", "requests.get(u, verify=True)"), (".py", "# verify=False"), (".py", "yaml.load(f, Loader=yaml.SafeLoader)"),
                          (".py", "subprocess.run(['ls', x])"), (".py", 'cur.execute("SELECT * FROM t WHERE id = %s", (x,))'),
                          (".js", "el.innerHTML = '';"), (".js", "re.exec(text)"), (".py", "model.eval()"),
                          (".kt", 'val u = "http://' + 'localhost:8080"'), (".java", 'log.info("update done " + id);')):
            self.assertEqual(self.rules(line, ext), [], line)

    def test_sample_lower_and_limit(self):
        self.assertEqual(sectest.scan_code("get(u, verify=False)", "tests/a.py", ".py")[0][0], "warning")
        many = [("warning", "xss", f"a.js:{i}", "m") for i in range(30)] + [("error", "tls", f"b:{i}", "m") for i in range(12)]
        out = sectest._limit(many)
        self.assertEqual((len([f for f in out if f[0] == "error"]), len([f for f in out if f[1] == "xss"])), (12, 11))
        self.assertEqual(out[-1][2], "yana 20 ta")


class DastTest(unittest.TestCase):
    def serve(self, bad):
        seen = []

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.command)
                self.send_response(200)
                if bad:
                    self.send_header("Set-Cookie", "sid=" + "maxfiyqiymat")
                    self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin", ""))
                    self.send_header("Access-Control-Allow-Credentials", "true")
                self.end_headers()
                body = {"/.git/HEAD": b"ref: refs/heads/main\n", "/.env": b"DB_PASS=x\n"}.get(self.path) if bad else None
                self.wfile.write(body or b"<html>bosh sahifa</html>")

            def log_message(self, *a):
                pass
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return sectest.dast(f"http://127.0.0.1:{srv.server_port}", ["127.0.0.1"]), seen

    def test_ac8_bad(self):
        cases, seen = self.serve(True)
        st = {c.name: c.status for c in cases}
        self.assertEqual({n for n, s in st.items() if s == "failed"}, {"yopiq: /.git/HEAD", "yopiq: /.env", "CORS"})
        self.assertEqual(st["cookie bayroqlari: sid"], "skipped")
        self.assertNotIn("maxfiyqiymat", str(cases))
        self.assertLessEqual(set(seen), {"GET", "HEAD"})

    def test_ac8_spa_answers_200_everywhere(self):
        self.assertEqual([c for c in self.serve(False)[0] if c.status == "failed"], [])

    def test_ac8_host_limit(self):
        with self.assertRaises(http.HostNotAllowed):
            sectest.dast("http://begona.invalid", ["localhost"])


if __name__ == "__main__":
    unittest.main()
