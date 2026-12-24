import io
import re
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from helpers import FAKE, FIXTURES, TmpHome, git_repo

from sinovchi import baseline, cli, config, report
from sinovchi import run as runner

PY = sys.executable


class D(TmpHome):
    def setUp(self):
        super().setUp()
        self.repo = git_repo(self.tmp / "be")

    def cfg(self, kinds, stack="other"):
        return config.parse({"project": {"name": "demo"}, "repos": {"be": {"path": str(self.repo), "stack": stack}},
                             "kinds": kinds})

    def unit(self, *args, **kw):
        return {"repo": "be", "cmd": [PY, FAKE, "--report", "build/t/TEST-x.xml", *args], "reports": ["build/t/*.xml"],
                **kw}

    def suite(self, data, kind):
        return next(s for s in data["suites"] if s["kind"] == kind)


class RerunTest(D):
    def test_flaky_detected_with_rerun(self):
        state = self.tmp / "state"
        _, _, data = runner.run(self.cfg({"be.unit": self.unit("--passed", "2", "--fail-once", str(state), rerun=True)}))
        su = self.suite(data, "be.unit")
        self.assertEqual(su["status"], "flaky")
        bad = [c for c in su["cases"] if c["name"] == "bad0"][0]
        self.assertEqual(bad["status"], "flaky")
        self.assertIn("1-urinishda yiqildi", bad["message"])
        self.assertIn("flaky 1", su["message"])
        self.assertEqual(data["summary"]["flaky"], 1)

    def test_no_rerun_means_failed(self):
        state = self.tmp / "state"
        _, _, data = runner.run(self.cfg({"be.unit": self.unit("--passed", "2", "--fail-once", str(state))}))
        self.assertEqual(self.suite(data, "be.unit")["status"], "failed")

    def test_real_failure_stays_failed(self):
        _, run_dir, data = runner.run(self.cfg({"be.unit": self.unit("--passed", "1", "--failed", "1", rerun=True)}))
        su = self.suite(data, "be.unit")
        self.assertEqual(su["status"], "failed")
        self.assertIn("yana yiqildi 1", su["message"])
        self.assertTrue((run_dir / "logs" / "be.unit.be.rerun.log").is_file())


class RegressionTest(D):
    def test_first_run_has_no_baseline(self):
        _, _, data = runner.run(self.cfg({"be.unit": self.unit("--passed", "2")}))
        reg = self.suite(data, "regression")
        self.assertEqual(reg["status"], "not_applicable")
        self.assertIsNone(data["regression"]["baseline"])
        self.assertEqual(data["summary"]["cases"], 2)  # regressiya hisobga olinmaydi

    def test_new_failure_fixed_and_pinned(self):
        r1 = runner.run(self.cfg({"be.unit": self.unit("--passed", "2")}))[2]
        r2 = runner.run(self.cfg({"be.unit": self.unit("--passed", "1", "--failed", "1")}))[2]
        reg = self.suite(r2, "regression")
        self.assertEqual(reg["status"], "failed")
        self.assertEqual(r2["regression"]["baseline"], r1["run_id"])
        self.assertEqual(r2["regression"]["new_failures"], ["be.unit · be · demo.CalcTest › bad0"])
        self.assertEqual(r2["regression"]["new_tests"], 1)
        self.assertEqual(r2["regression"]["removed_tests"], 1)  # ok1 yo'qoldi

        r3 = runner.run(self.cfg({"be.unit": self.unit("--passed", "2")}))[2]
        self.assertEqual(self.suite(r3, "regression")["status"], "passed")
        self.assertEqual(r3["regression"]["baseline"], r2["run_id"])

        baseline.pin("demo", r1["run_id"])
        r4 = runner.run(self.cfg({"be.unit": self.unit("--passed", "1", "--failed", "1")}))[2]
        self.assertEqual(r4["regression"]["baseline"], r1["run_id"])
        self.assertTrue(r4["regression"]["pinned"])
        runner.clean("demo", 1)
        self.assertIn(r1["run_id"], runner.list_runs("demo"))   # qadalgan baza saqlandi
        self.assertIn(r4["run_id"], runner.list_runs("demo"))

    def test_partial_run_not_counted_as_removed(self):
        kinds = {"be.unit": self.unit("--passed", "2"),
                 "be.static": {"repo": "be", "cmd": [PY, FAKE]}}
        runner.run(self.cfg(kinds))
        r2 = runner.run(self.cfg(kinds), kinds=["be.unit"])[2]
        self.assertEqual(r2["regression"]["removed_tests"], 0)
        self.assertEqual(r2["regression"]["compared_suites"], 1)

    def test_single_kind_run_does_not_hide_the_full_one(self):
        kinds = {"be.unit": self.unit("--passed", "2"), "be.static": {"repo": "be", "cmd": [PY, FAKE]}}
        full = runner.run(self.cfg(kinds))[2]["run_id"]
        only = runner.run(self.cfg(kinds), kinds=["be.static"])[2]["run_id"]
        kinds["be.unit"] = self.unit("--passed", "1", "--failed", "1")
        r = runner.run(self.cfg(kinds))[2]["regression"]
        self.assertEqual((r["baseline"], len(r["new_failures"])), (full, 1))
        r = runner.run(self.cfg(kinds), kinds=["be.static"])[2]["regression"]
        self.assertGreater(r["baseline"], only)                                    # hammasi mos — eng yangisi

    def test_static_line_numbers_ignored(self):
        def data(line, st="failed"):
            return {"suites": [{"kind": "be.static", "repo": "be", "cases": [
                {"name": f"LineLength @ src/A.java:{line}", "classname": "error", "status": st}]}]}
        diff = baseline.compare(data(12), data(10))
        self.assertEqual(diff["new_failures"], [])
        self.assertEqual(len(diff["still_failing"]), 1)


class ReportTest(D):
    def test_verdict_levels(self):
        _, _, ok = runner.run(self.cfg({"be.unit": self.unit("--passed", "2")}))
        self.assertEqual(report.verdict(ok)[0], "yes")
        _, _, gappy = runner.run(self.cfg({"be.unit": self.unit("--passed", "2")}, stack="gradle"))
        level, _, why = report.verdict(gappy)
        self.assertEqual(level, "conditional")
        self.assertIn("be.security", gappy["gaps"])
        self.assertTrue(any("qamrovsiz" in w for w in why))
        _, _, bad = runner.run(self.cfg({"be.unit": self.unit("--failed", "1")}))
        self.assertEqual(report.verdict(bad)[0], "no")

    def test_files_self_contained_and_escaped(self):
        script = self.tmp / "xss.py"
        script.write_text(
            "import pathlib\np=pathlib.Path('build/t'); p.mkdir(parents=True, exist_ok=True)\n"
            "(p/'TEST-x.xml').write_text('<testsuite><testcase name=\"x\"><failure message=\"&lt;script&gt;alert(1)&lt;/script&gt;\"/>"
            "</testcase></testsuite>')\n")
        _, run_dir, data = runner.run(self.cfg({"be.unit": {"repo": "be", "cmd": [PY, str(script)],
                                                            "reports": ["build/t/*.xml"]}}))
        page = (run_dir / "report.html").read_text(encoding="utf-8")
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIsNone(re.search(r"""(src|href)=["']?(https?:)?//""", page))
        self.assertIn("Chiqarish mumkinmi", page)
        md = (run_dir / "report.md").read_text(encoding="utf-8")
        self.assertIn("## Regressiya", md)
        self.assertIn("Qo'lda QA: ⏳", md)

    def test_golden_media_in_report(self):
        repo = self.repo
        (repo / "test").mkdir()
        (repo / "test" / "greeting_golden_test.dart").write_text("matchesGoldenFile('g.png'); testWidgets('g', (t) async {});")
        _, run_dir, data = runner.run(self.cfg({"mob.golden": {
            "repo": "be", "cmd": [PY, str(FIXTURES / "fake_flutter.py"), "test", "--machine"], "parser": "flutter"}}))
        page = (run_dir / "report.html").read_text(encoding="utf-8")
        m = re.search(r'<img src="([^"]+)"', page)
        self.assertIsNotNone(m)
        self.assertTrue((run_dir / m.group(1)).is_file())


class CliDTest(D):
    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_diff_baseline_report(self):
        good = self.tmp / "good.toml"
        good.write_text(config.dumps({"project": {"name": "demo"}, "repos": {"be": {"path": str(self.repo)}},
                                      "kinds": {"be.unit": self.unit("--passed", "2")}}))
        bad = self.tmp / "bad.toml"
        bad.write_text(config.dumps({"project": {"name": "demo"}, "repos": {"be": {"path": str(self.repo)}},
                                     "kinds": {"be.unit": self.unit("--passed", "2", "--failed", "1")}}))
        code, out, _ = self.cli("diff", "-c", str(good))
        self.assertEqual(code, 2)
        self.cli("run", "-c", str(good))
        code, out, _ = self.cli("run", "-c", str(bad))
        self.assertIn("Chiqarish mumkinmi: Yo'q", out)
        code, out, _ = self.cli("diff", "-c", str(good))
        self.assertEqual(code, 1)
        self.assertIn("yangi yiqilgan: 1", out)
        first = runner.list_runs("demo")[0]
        code, out, _ = self.cli("baseline", "-c", str(good), "set", first)
        self.assertIn(first, out)
        code, out, _ = self.cli("baseline", "-c", str(good))
        self.assertIn(first, out)
        code, out, _ = self.cli("baseline", "-c", str(good), "clear")
        self.assertIsNone(baseline.pinned("demo"))
        code, out, _ = self.cli("report", "-c", str(good), "--md")
        self.assertTrue(out.startswith("# QA hisoboti — demo"))


if __name__ == "__main__":
    unittest.main()
