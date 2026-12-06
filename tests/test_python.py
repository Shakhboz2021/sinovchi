import json
import sys
from pathlib import Path

from helpers import FIXTURES, TmpHome, git_repo

from sinovchi import config, detect
from sinovchi import run as runner
from sinovchi.drivers import python as pyt


def by_name(cases):
    return {(c.classname, c.name): c for c in cases}


class UnittestParserTest(TmpHome):
    def test_real_verbose_output(self):
        cases = by_name(pyt.parse_unittest((FIXTURES / "unittest_verbose.txt").read_text(encoding="utf-8")))
        st = {k[1]: c.status for k, c in cases.items()}
        self.assertEqual(st, {"yuklanish: test_broken": "error", "test_doc": "passed", "test_error": "error",
                              "test_fail": "failed", "test_ok": "passed", "test_print": "passed",
                              "test_skip": "skipped", "test_sub": "failed", "test_xfail": "passed"})
        self.assertEqual(cases[("test_demo.Calc", "test_skip")].message, "hali emas")
        self.assertIn("RuntimeError: kutilmagan", cases[("test_demo.Calc", "test_error")].message)
        self.assertIn("yoq_modul_xyz", cases[("", "yuklanish: test_broken")].message)

    def test_old_python_ids_and_print_split(self):
        text = ("test_ok (pkg.mod.Calc) ... ok\n"
                "test_out (pkg.mod.Calc) ... bosilgan matn\nok\n"
                "test_bad (pkg.mod.Calc) ... FAIL\n\n" + "=" * 70 + "\nFAIL: test_bad (pkg.mod.Calc)\n" + "-" * 70 +
                "\nAssertionError: 1 != 2\n\n" + "-" * 70 + "\nRan 3 tests in 0.001s\n\nFAILED (failures=1)\n")
        cases = by_name(pyt.parse_unittest(text))
        self.assertEqual({k: c.status for k, c in cases.items()},
                         {("pkg.mod.Calc", "test_ok"): "passed", ("pkg.mod.Calc", "test_out"): "passed",
                          ("pkg.mod.Calc", "test_bad"): "failed"})
        self.assertEqual(cases[("pkg.mod.Calc", "test_bad")].message, "AssertionError: 1 != 2")


class PytestParserTest(TmpHome):
    def test_verbose_output(self):
        cases = by_name(pyt.parse_pytest((FIXTURES / "pytest_verbose.txt").read_text(encoding="utf-8")))
        st = {k: c.status for k, c in cases.items()}
        self.assertEqual(st, {
            ("tests/test_calc.py", "test_ok"): "passed", ("tests/test_calc.py", "test_fail"): "failed",
            ("tests/test_calc.py", "test_skip"): "skipped", ("tests/test_calc.py", "test_param[1-2]"): "passed",
            ("tests/test_calc.py::TestCls", "test_m"): "error", ("tests/test_calc.py", "test_xf"): "passed",
            ("tests/test_calc.py", "test_xp"): "failed", ("", "yuklanish: tests/test_broken.py"): "error"})
        self.assertEqual(cases[("tests/test_calc.py", "test_fail")].message, "assert 2 == 3")
        self.assertEqual(cases[("tests/test_calc.py", "test_skip")].message, "hali emas")


class PythonDetectAndRunTest(TmpHome):
    def make_repo(self, pytest=False):
        repo = git_repo(self.tmp / "py", ignore=("__pycache__/",))
        (repo / "pyproject.toml").write_text("[project]\nname = \"demo\"\n" + ("[tool.pytest.ini_options]\n" if pytest else ""),
                                             encoding="utf-8")
        (repo / "tests").mkdir()
        (repo / "tests" / "test_a.py").write_text(
            "import unittest\n\nclass A(unittest.TestCase):\n"
            "    def test_ok(self):\n        self.assertTrue(True)\n\n"
            "    def test_bad(self):\n        self.assertEqual(1, 2)\n", encoding="utf-8")
        return repo

    def test_detect_unittest_and_pytest(self):
        d = detect.detect(self.make_repo())
        self.assertEqual(d["stack"], "python")
        k = d["kinds"]["be.unit"]
        self.assertEqual((k["parser"], k["cmd"][1:]), ("unittest", ["-m", "unittest", "discover", "-s", "tests", "-v"]))
        self.assertEqual(k["env"], {"PYTHONDONTWRITEBYTECODE": "1"})
        (self.tmp / "py" / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
        k = detect.detect(self.tmp / "py")["kinds"]["be.unit"]
        self.assertEqual(k["parser"], "pytest")
        self.assertIn("no:cacheprovider", k["cmd"])

    def test_non_python_repo_untouched(self):
        repo = git_repo(self.tmp / "other")
        self.assertEqual(detect.detect(repo)["stack"], "other")

    def test_real_unittest_run_leaves_no_trace(self):
        repo = self.make_repo()
        d = detect.detect(repo)["kinds"]["be.unit"]
        cfg = config.parse({"project": {"name": "py"}, "repos": {"py": {"path": str(repo), "stack": "python"}},
                            "kinds": {"be.unit": {"repo": "py", "cmd": [sys.executable] + d["cmd"][1:],
                                                  "parser": "unittest", "env": d["env"]}}})
        _, _, data = runner.run(cfg)
        su = data["suites"][0]
        self.assertEqual(su["status"], "failed", su.get("message"))
        self.assertEqual(sorted((c["name"], c["status"]) for c in su["cases"]),
                         [("test_bad", "failed"), ("test_ok", "passed")])
        self.assertFalse(list(repo.rglob("__pycache__")))
        self.assertEqual(data["gaps"], [])
