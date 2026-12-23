import io
import json
import os
import stat
import sys
from contextlib import redirect_stderr
from pathlib import Path

from helpers import FAKE, FIXTURES, ROOT, TmpHome, git_repo

import unittest  # noqa: E402

ADAPTER = ROOT / "adapters" / "loyihachi"
if not ADAPTER.is_dir():  # yadro adaptersiz tarqatilgan nusxa — bu testlar taalluqli emas
    raise unittest.SkipTest("adapters/loyihachi yo'q")
sys.path.insert(0, str(ADAPTER))
import adapter  # noqa: E402

from sinovchi import config, paths  # noqa: E402

PY = sys.executable
ENV_KEYS = ("LOYIHACHI_PROJECT", "LOYIHACHI_WORKSPACE", "LOYIHACHI_SPEC", "LOYIHACHI_REPOS",
            "SINOVCHI_LOYIHACHI_BIN", "FAKE_LOYIHACHI_LOG", "FAKE_LOYIHACHI_FAIL")


class AdapterBase(TmpHome):
    def setUp(self):
        super().setUp()
        self._saved = {k: os.environ.get(k) for k in ENV_KEYS}
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.repo = git_repo(self.tmp / "be")
        self.log = self.tmp / "calls.jsonl"
        fake = self.tmp / "loyihachi"
        fake.write_text(f"#!/bin/sh\nexec {PY} {FIXTURES / 'fake_loyihachi.py'} \"$@\"\n", encoding="utf-8")
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        os.environ.update({
            "LOYIHACHI_PROJECT": "Demo Loyiha", "LOYIHACHI_WORKSPACE": str(self.ws), "LOYIHACHI_SPEC": "0042",
            "LOYIHACHI_REPOS": json.dumps({"backend": {"path": str(self.repo), "role": "backend", "stack": "gradle"}}),
            "SINOVCHI_LOYIHACHI_BIN": str(fake), "FAKE_LOYIHACHI_LOG": str(self.log),
        })
        os.environ.pop("FAKE_LOYIHACHI_FAIL", None)
        self.out = []

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def write_config(self, kinds, keep_reports=10):
        data = {"project": {"name": "demo-loyiha"}, "repos": {"backend": {"path": str(self.repo), "stack": "gradle"}},
                "kinds": kinds, "retention": {"keep_runs": 50, "keep_reports": keep_reports}}
        p = paths.project_config("demo-loyiha")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(config.dumps(data), encoding="utf-8")

    def unit(self, *args):
        return {"repo": "backend", "cmd": [PY, FAKE, "--report", "build/test-results/TEST-d.xml", *args],
                "reports": ["build/test-results/*.xml"]}

    def main(self, *argv):
        err = io.StringIO()
        with redirect_stderr(err):
            code = adapter.main(list(argv), out=self.out.append)
        self.err = err.getvalue()
        return code

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(x)["argv"] for x in self.log.read_text(encoding="utf-8").splitlines()]

    def plugin(self):
        return self.ws / ".workspace" / "plugins" / "qa"


class AdapterTest(AdapterBase):
    def test_run_publishes_spec_backlog_and_panel(self):
        self.write_config({
            "be.unit": self.unit("--passed", "3", "--failed", "1", "--log-pii"),
            "be.integration": {"repo": "backend", "cmd": ["sinovchi-yoq-buyruq-xyz"], "parser": "exit"},
        })
        code = self.main("run", "-q")
        self.assertEqual(code, 1, self.out)
        calls = self.calls()
        spec = [c for c in calls if c[:3] == ["spec", "results", "set"]]
        rows = {(c[c.index("--repo") + 1], c[c.index("--kind") + 1]): c for c in spec}
        self.assertEqual(set(rows), {("backend", "Unit"), ("backend", "Integratsion"), ("_all", "Regressiya"),
                                     ("_all", "Qo'lda QA (dev stend)")})
        u = rows[("backend", "Unit")]
        self.assertEqual(u[3], "0042")
        self.assertEqual(u[u.index("--result") + 1], "fail")
        self.assertIn("1/4", u[u.index("--note") + 1])
        self.assertIn("bad0", u[u.index("--note") + 1])
        self.assertEqual(u[u.index("--cmd") + 1], "loyihachi qa run -k be.unit")
        i = rows[("backend", "Integratsion")]
        self.assertTrue(i[i.index("--note") + 1].startswith("bajarilmadi"))
        r = rows[("_all", "Regressiya")]
        self.assertEqual(r[r.index("--result") + 1], "skip")
        m = rows[("_all", "Qo'lda QA (dev stend)")]
        self.assertEqual(m[m.index("--result") + 1], "pending")
        for c in spec:
            self.assertIn("--json", c)
            note = c[c.index("--note") + 1]
            self.assertLessEqual(len(note), adapter.NOTE_LIMIT)
            self.assertNotIn("|", note)
        backlog = [c for c in calls if c[:2] == ["backlog", "add"]]
        self.assertEqual(len(backlog), 1)  # bajarilmagan tur; oddiy yiqilgan unit test backlog'ga tushmaydi
        b = backlog[0]
        self.assertEqual(b[b.index("--severity") + 1], "o'rta")
        self.assertEqual(b[b.index("--source") + 1], "qa")
        self.assertEqual(b[b.index("--spec") + 1], "0042")

        st = json.loads((self.plugin() / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(st["schema"], 1)
        self.assertEqual(set(st["title"]), {"uz-Latn", "ru", "en"})
        self.assertEqual([c["tone"] for c in st["cards"]][:2], ["bad", "bad"])
        self.assertEqual(len(st["table"]["columns"]), 5)
        self.assertIsInstance(st["updated"], int)  # platforma shakli: unix soniya
        tones = {c["tone"] for c in st["cards"]} | {x["tone"] for r in st["table"]["rows"] for x in r if isinstance(x, dict)}
        self.assertLessEqual(tones, {"ok", "warn", "bad", "neutral"})
        href = st["links"][0]["href"]
        self.assertTrue(href.startswith("reports/") and href.endswith("/report.html"))
        rdir = self.plugin() / href.rsplit("/", 1)[0]
        self.assertTrue((rdir / "report.html").is_file())
        self.assertTrue((rdir / "results.json").is_file())
        files = [p for p in rdir.rglob("*") if p.is_file()]
        self.assertFalse([p for p in files if p.suffix == ".log"])
        self.assertTrue([p for p in files if p.name.endswith(".log.txt")])
        allowed = adapter.ALLOWED_SUFFIX
        self.assertFalse([p for p in files if p.suffix not in allowed], files)
        for p in files:  # sintetik shaxsiy ma'lumot panel nusxasiga ham o'tmaydi
            text = p.read_text(encoding="utf-8", errors="ignore")
            self.assertNotIn("4111 1111", text)
        self.assertIn(rdir.name, (self.plugin() / "reports" / rdir.name / "report.html").read_text())

    def test_dry_run_writes_nothing(self):
        self.write_config({"be.unit": self.unit("--passed", "2")})
        self.assertEqual(self.main("run", "-q", "--dry-run"), 0)
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.plugin().exists())
        self.assertTrue(any(x.startswith("[dry-run] spec results set 0042") for x in self.out), self.out)

    def test_single_kind_has_no_manual_row(self):
        self.write_config({"be.unit": self.unit("--passed", "2"), "be.static": self.unit("--passed", "1")})
        self.assertEqual(self.main("run", "-q", "-k", "be.unit"), 0)
        kinds = [c[c.index("--kind") + 1] for c in self.calls() if c[0] == "spec"]
        self.assertEqual(sorted(kinds), ["Regressiya", "Unit"])
        u = [c for c in self.calls() if "Unit" in c][0]
        self.assertEqual((u[u.index("--result") + 1], u[u.index("--note") + 1]), ("pass", "2/2"))

    def test_platform_error_exit_3(self):
        self.write_config({"be.unit": self.unit("--passed", "1")})
        os.environ["FAKE_LOYIHACHI_FAIL"] = "spec"
        self.assertEqual(self.main("run", "-q"), 3)
        self.assertTrue(any("sinov uchun yiqildi" in x for x in self.out), self.out)
        self.assertTrue((self.plugin() / "status.json").is_file())

    def test_no_spec_skips_table(self):
        os.environ.pop("LOYIHACHI_SPEC")
        self.write_config({"be.unit": self.unit("--passed", "1")})
        self.assertEqual(self.main("run", "-q"), 0)
        self.assertEqual([c for c in self.calls() if c[0] == "spec"], [])

    def test_keep_reports_and_publish_again(self):
        self.write_config({"be.unit": self.unit("--passed", "1")}, keep_reports=2)
        for _ in range(3):
            self.assertEqual(self.main("run", "-q", "--no-backlog"), 0)
        self.assertEqual(len(list((self.plugin() / "reports").iterdir())), 2)
        n = len(self.calls())
        self.assertEqual(self.main("publish", "--no-backlog"), 0)
        self.assertGreater(len(self.calls()), n)
        self.assertEqual(self.main("status"), 0)
        self.assertTrue(any("Yangilangan" in x for x in self.out))

    def test_init_from_loyihachi_repos(self):
        mob = git_repo(self.tmp / "mob")
        (mob / "pubspec.yaml").write_text("name: demo\nflutter:\n  generate: true\n", encoding="utf-8")
        (mob / "test").mkdir()
        (mob / "test" / "a_test.dart").write_text("import 'package:test/test.dart';\nvoid main() { test('a', () {}); }\n",
                                                   encoding="utf-8")
        (self.repo / "build.gradle").write_text("plugins { id 'java' }\n", encoding="utf-8")
        os.environ["LOYIHACHI_REPOS"] = json.dumps({
            "backend": {"path": str(self.repo)}, "mobile": {"path": str(mob), "role": "mobile"}})
        self.assertEqual(self.main("init"), 0, self.err)
        cfg = config.load(paths.project_config("demo-loyiha"))
        self.assertEqual(set(cfg.repos), {"backend", "mobile"})
        self.assertEqual(cfg.kinds["be.unit"].repo, "backend")
        self.assertEqual(cfg.kinds["mob.unit"].repo, "mobile")
        self.assertEqual(self.main("init"), 0)  # bor — qayta yozmaydi
        self.assertTrue(any("bor" in x for x in self.out))

    def test_repo_without_role_uses_key(self):
        os.environ["LOYIHACHI_REPOS"] = json.dumps({"backend": {"path": str(self.repo)}})
        self.write_config({"be.unit": self.unit("--passed", "1")})
        self.assertEqual(self.main("run", "-q", "-k", "be.unit"), 0)
        os.environ["LOYIHACHI_REPOS"] = json.dumps({"backend": {"path": str(self.repo), "role": "mobile"}})
        self.assertEqual(self.main("publish"), 0)
        repos = [c[c.index("--repo") + 1] for c in self.calls() if c[0] == "spec" and "Unit" in c]
        self.assertEqual(repos, ["backend", "mobile"])

    def test_outside_platform_exit_2(self):
        os.environ.pop("LOYIHACHI_WORKSPACE")
        self.assertEqual(self.main("status"), 2)
        self.assertIn("loyihachi qa", self.err)

    def test_backlog_items_security_and_regression(self):
        data = {"suites": [
            {"kind": "be.security", "repo": "backend", "status": "failed", "cases": [
                {"name": "401 · GET /api/x", "status": "failed"}, {"name": "ok", "status": "passed"}]},
            {"kind": "be.api", "repo": "backend", "status": "error", "message": "spec yo'q", "cases": []},
        ], "regression": {"baseline": "r1", "new_failures": ["be.unit · backend · A › b"]}}
        items = adapter.backlog_items(data)
        self.assertEqual([i[0] for i in items], ["yuqori", "o'rta", "o'rta"])
        self.assertEqual(items[2][2], "backend")

    def test_note_redacts_and_truncates(self):
        n = adapter._note("a|b " + "x" * 300 + " +998 90 000 00 00")  # sintetik telefon
        self.assertLessEqual(len(n), adapter.NOTE_LIMIT)
        self.assertNotIn("|", n)
        self.assertNotIn("000 00 00", adapter._note("tel +998 90 000 00 00"))  # sintetik telefon


class AdapterVerifyTest(AdapterBase):
    """`loyihachi qa verify` — spec'dagi AC ssenariylari, jadval qatori, panel kartochkasi."""

    def setUp(self):
        super().setUp()
        import fake_api
        self.srv, self.base = fake_api.start()
        self._tok = os.environ.get("QA_TOKEN_ALICE")
        os.environ["QA_TOKEN_ALICE"] = "tok-alice"  # sintetik (fake_api.TOKENS)
        specs = self.ws / "docs" / "specs"
        specs.mkdir(parents=True)
        (specs / "0042-arizalar.md").write_text(
            "# 0042\n\n- [ ] **AC1** — Profil ko'rinadi\n- [ ] **AC2** — Limit tekshiriladi\n", encoding="utf-8")
        data = {"project": {"name": "demo-loyiha"}, "repos": {"backend": {"path": str(self.repo), "stack": "gradle"}},
                "kinds": {"be.unit": self.unit("--passed", "2")},
                "api": {"base_url": self.base, "user": "alice"},
                "security": {"users": {"alice": {"role": "user", "token_env": "QA_TOKEN_ALICE"}}}}
        p = paths.project_config("demo-loyiha")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(config.dumps(data), encoding="utf-8")

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        if self._tok is None:
            os.environ.pop("QA_TOKEN_ALICE", None)
        else:
            os.environ["QA_TOKEN_ALICE"] = self._tok
        super().tearDown()

    def scen(self):
        from sinovchi import verify as v
        d = v.scenarios_dir("demo-loyiha", "0042")
        d.mkdir(parents=True, exist_ok=True)
        (d / "AC1.toml").write_text('ac = "AC1"\n[[steps]]\nrequest = { method = "GET", path = "/api/me" }\n'
                                    'expect = { status = 200 }\n', encoding="utf-8")
        (d / "AC2.toml").write_text('ac = "AC2"\n[[steps]]\nrequest = { method = "GET", path = "/api/items", '
                                    'query = { limit = "abc" } }\nexpect = { status = 400 }\n', encoding="utf-8")
        return d

    def test_verify_publishes_acceptance_row_and_card(self):
        self.scen()
        self.assertEqual(self.main("verify", "-q"), 1)
        spec = [c for c in self.calls() if c[0] == "spec"]
        rows = {c[c.index("--kind") + 1]: c for c in spec}
        self.assertIn("Qabul ssenariylari (QA)", rows)
        self.assertIn("Unit", rows)  # regressiya ham yuritildi
        self.assertNotIn("Qo'lda QA (dev stend)", rows)
        a = rows["Qabul ssenariylari (QA)"]
        self.assertEqual((a[a.index("--repo") + 1], a[a.index("--result") + 1]), ("_all", "fail"))
        self.assertEqual(a[a.index("--note") + 1], "AC 1/2: AC2 o'tmadi")
        self.assertEqual(a[a.index("--cmd") + 1], "loyihachi qa verify")
        self.assertEqual([c for c in self.calls() if c[0] == "backlog"], [])  # AC topilmalari vazifaga qaytadi
        st = json.loads((self.plugin() / "status.json").read_text(encoding="utf-8"))
        card = st["cards"][1]
        self.assertEqual((card["label"]["en"], card["value"], card["tone"]), ("Acceptance criteria (AC)", "1/2", "bad"))
        rdir = self.plugin() / st["links"][0]["href"].rsplit("/", 1)[0]
        self.assertTrue((rdir / "media" / "acceptance" / "AC2.html").is_file())

    def test_verify_only_acceptance_and_spec_errors(self):
        self.scen()
        self.assertEqual(self.main("verify", "-q", "--no-regression", "--no-backlog"), 1)
        kinds = [c[c.index("--kind") + 1] for c in self.calls() if c[0] == "spec"]
        self.assertNotIn("Unit", kinds)
        os.environ.pop("LOYIHACHI_SPEC")
        self.assertEqual(self.main("verify"), 2)
        self.assertIn("spec raqami kerak", self.err)
        (self.ws / "docs" / "specs" / "0042-boshqa.md").write_text("# x\n", encoding="utf-8")
        self.assertEqual(self.main("verify", "--spec", "0042"), 2)
        self.assertIn("bir nechta fayl", self.err)

    def test_scenario_init_and_check(self):
        self.assertEqual(self.main("scenario", "check"), 1)
        self.assertTrue(any("Ssenariysiz AC: AC1, AC2" in x for x in self.out))
        self.assertEqual(self.main("scenario", "init"), 0)
        self.assertEqual(self.main("scenario", "check"), 0)


class AdapterAuditTest(unittest.TestCase):
    def test_rows_and_backlog(self):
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
