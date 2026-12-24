"""0015: testlar sifati — mutatsion sinov, qamrov, beqaror testlar."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from helpers import TmpHome, git_repo

from sinovchi import config, paths
from sinovchi import run as runner
from sinovchi.drivers import quality

CALC = "import os\n\n\ndef fee(x):\n    if x > 100:\n        return x * 2\n    return x + 1\n\n\ndef vip(x):\n    return x >= 10 and x <= 20\n"
STRONG = ("import unittest\nimport calc\n\n\nclass T(unittest.TestCase):\n    def test_fee(self):\n        self.assertEqual([calc.fee(v) for v in (100, 101, 1)], [101, 202, 2])\n"
          "\n    def test_vip(self):\n        self.assertEqual([calc.vip(v) for v in (9, 10, 20, 21)], [False, True, True, False])\n")
WEAK = "import unittest\nimport calc\n\n\nclass T(unittest.TestCase):\n    def test_fee(self):\n        calc.fee(1)\n        calc.vip(15)\n"
BRANCHY = "def b(x):\n" + "".join(f"    if x == {i}:\n        return {i}\n" for i in range(12))
mac = unittest.skipUnless(sys.platform == "darwin", "himoya faqat macOS'da")


class QualityCase(TmpHome):
    def project(self, files, kind, options=None, **unit):
        r = git_repo(self.tmp / "shop").resolve()
        (r / "tests").mkdir(exist_ok=True)
        for n, x in files.items():
            (r / n).write_text(x)
        f = paths.project_config("shop")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(config.dumps({"project": {"name": "shop"}, "repos": {"shop": {"path": str(r), "stack": "python"}}, "kinds": {
            "be.unit": {"repo": "shop", "cmd": [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"], "parser": "unittest",
                        "env": {"PYTHONDONTWRITEBYTECODE": "1"}, **unit},
            kind: {"repo": "", "driver": kind.split(".")[1], **({"options": options} if options else {})}}}))
        return r

    def go(self, kind):
        s = next(s for s in runner.run(config.load(paths.project_config("shop")), kinds=[kind])[2]["suites"] if s["kind"] == kind)
        return s, {c["name"]: c for c in s["cases"]}


class MutationTest(QualityCase):
    @mac
    def test_strong_and_weak_tests(self):
        r = self.project({"calc.py": CALC, "tests/test_calc.py": STRONG}, "test.mutation", {"min": 90})
        s, cases = self.go("test.mutation")
        self.assertEqual(s["status"], "passed", s)
        self.assertIn("testlar sezgirligi 100%", s["message"])
        self.assertEqual((r / "calc.py").read_text(), CALC)                      # asl kod tegilmagan
        self.assertEqual(s.get("repo_changes") or [], [])
        (r / "tests/test_calc.py").write_text(WEAK)
        s, cases = self.go("test.mutation")
        alive = [n for n in cases if n.startswith("sezilmadi @ calc.py:")]
        self.assertGreaterEqual(len(alive), 4)
        self.assertRegex(cases[alive[0]]["message"], r"edi: .*\nbo'ldi: ")
        self.assertEqual(cases["testlar sezgirligi: kamida 90%"]["status"], "failed")
        self.assertEqual(s["status"], "failed")

    @mac
    def test_broken_code_cannot_leave_the_copy(self):
        """Buzilgan shart begona faylni o'chirmoqchi bo'ladi — tizim to'xtatadi."""
        victim = self.tmp / "muhim.txt"
        victim.write_text("asl")
        code = f"import os\n\n\ndef clean(x):\n    if x == 5:\n        os.remove({str(victim)!r})\n    return 1\n"
        self.project({"calc.py": code, "tests/test_calc.py": "import unittest\nimport calc\n\n\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertEqual(calc.clean(1), 1)\n"}, "test.mutation")
        s, _ = self.go("test.mutation")
        self.assertIn("(1/1)", s["message"], s)                                   # buzildi va sezildi: o'chirishga ruxsat berilmadi
        self.assertEqual(victim.read_text(), "asl")

    @mac
    def test_guard_blocks_write_network_and_signal(self):
        import subprocess
        work = (self.tmp / "ish").resolve()
        (work / "tmp").mkdir(parents=True)
        (work / "nusxa").mkdir()
        wrap = quality.guard(work, ["python3"])
        self.assertTrue(wrap)
        bad = {"profil": f"open({str(work / 'himoya.sb')!r}, 'a')", "uy": "import os; open(os.path.expanduser('~/.sinovchi-sinov'), 'w')",
               "tarmoq": "import socket; socket.create_connection(('192.0.2.1', 80), 3)", "dastur": "import subprocess; subprocess.run(['/usr/bin/open', '-g', '-a', 'Yoq-Dastur'])", "signal": f"import os; os.kill({subprocess.os.getpid()}, 0)"}
        for name, src in bad.items():
            p = subprocess.run([*wrap, sys.executable, "-c", src], capture_output=True, text=True)
            self.assertIn("PermissionError", p.stderr, name)
        p = subprocess.run([*wrap, sys.executable, "-c", "import socket; socket.getaddrinfo('example.com', 80)"], capture_output=True, text=True)
        self.assertIn("gaierror", p.stderr)                                       # DNS orqali ham chiqib bo'lmaydi
        ok = "import socket; s = socket.create_server(('127.0.0.1', 0)); socket.create_connection(s.getsockname(), 3)"
        self.assertEqual(subprocess.run([*wrap, sys.executable, "-c", ok], capture_output=True).returncode, 0)

    def test_without_guard_nothing_runs(self):
        self.project({"calc.py": CALC, "tests/test_calc.py": STRONG}, "test.mutation")
        with mock.patch.object(quality, "guard", return_value=None):
            s, _ = self.go("test.mutation")
        self.assertEqual(s["status"], "not_applicable")
        self.assertIn("himoya", s["message"])

    @mac
    def test_failing_tests_are_an_error(self):
        self.project({"calc.py": "import yoq_modul\n", "tests/test_calc.py": STRONG}, "test.mutation")
        s, _ = self.go("test.mutation")
        self.assertEqual(s["status"], "error")
        self.assertIn("nusxada o'tmadi", s["cases"][0]["message"])

    @mac
    def test_build_failure_is_not_a_survivor(self):
        """Yig'ilmagan buzish oldingi yurishning eski hisoboti bilan «o'tdi» bo'lib qolmasin."""
        build = ("import pathlib, sys\ns = pathlib.Path('calc.py').read_text()\nif '!=' in s:\n    sys.exit(1)\n"
                 "pathlib.Path('out.xml').write_text('<testsuite><testcase classname=\"T\" name=\"a\"/></testsuite>')\n")
        r = self.project({"calc.py": "def f(x):\n    return x == 1\n", "build.py": build, "tests/test_calc.py": "import calc\n"}, "test.mutation",
                         cmd=[sys.executable, "build.py"], parser="junit", reports=["out.xml"])
        s, cases = self.go("test.mutation")
        self.assertEqual([n for n in cases if n.startswith("sezilmadi")], [], s)
        self.assertFalse((r / "out.xml").exists())

    @mac
    def test_only_code_reached_by_the_chosen_tests(self):
        """`-p` naqshi: boshqa testlar yurmaydi, ular ishlatadigan kod ham buzilmaydi."""
        self.project({"calc.py": CALC, "other.py": "def g(x):\n    return x == 1\n", "tests/test_calc.py": STRONG,
                      "tests/test_other.py": "import unittest\nimport other\n"}, "test.mutation",
                     cmd=[sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_calc.py", "-v"])
        s, cases = self.go("test.mutation")
        self.assertIn("1 fayl", s["message"])
        self.assertIn("sezgirligi 100%", s["message"])

    def test_places(self):
        def at(text, ext):
            return [(text[a:b], new, n) for a, b, new, n in quality.mutants(text, ext)]
        self.assertEqual(at("x = 'a < b'  # c > d\nif a < b and True:\n    pass\n", ".py"), [("<", "<=", 2), ("and", "or", 2), ("True", "False", 2)])
        self.assertEqual(at("import 'a == b';\nMap < String, int > m;\nfinal y = a && !b; // x || y\nfinal s = 'a' + b;\n", ".dart"), [("&&", "||", 3)])
        self.assertEqual(at("if (a === b) { return `${a < b}`; }\nconsole.log(a == b);\n", ".ts"), [("===", "!==", 1)])
        self.assertEqual(at("return a - b\n", ".py"), [("-", "+", 1)])

    def test_choice_is_spread_and_repeatable(self):
        ms = {"a": [(i, i, "x", i) for i in range(20)], "b": [(1, 1, "x", 1)]}
        got = quality.pick(ms, 5)
        self.assertEqual(got, quality.pick(ms, 5))
        self.assertEqual((len(got), {f for f, _ in got}), (5, {"a", "b"}))

    def test_env_is_not_copied(self):
        r = git_repo(self.tmp / "r")
        (r / ".env").write_text("A=1\n")
        (r / "package.json").write_text("{}")
        (r / "node_modules" / "x").mkdir(parents=True)
        (r / "node_modules" / "x" / "i.js").write_text("1")
        (r / ".gitignore").write_text("node_modules/\n")
        self.assertEqual(quality.copy(r, self.tmp / "c"), "")
        self.assertFalse((self.tmp / "c" / ".env").exists())
        self.assertTrue((self.tmp / "c" / "node_modules" / "x" / "i.js").exists())


class CoverageTest(QualityCase):
    @unittest.skipUnless(sys.version_info >= (3, 12), "sys.monitoring")
    def test_python(self):
        r = self.project({"calc.py": CALC, "branchy.py": BRANCHY, "tests/test_calc.py": WEAK}, "test.coverage", {"min": 90})
        s, cases = self.go("test.coverage")
        self.assertIn("kam-sinalgan @ branchy.py", cases)
        self.assertIn("0/", cases["kam-sinalgan @ branchy.py"]["message"])
        self.assertEqual(cases["qamrov: kamida 90%"]["status"], "failed")
        self.assertEqual(quality.read_python({str(r / "calc.py"): [1, 4, 5, 7, 10, 11]}, r)["calc.py"], (6, 7))       # 6-qator yurmagan
        self.assertEqual(sorted(p.name for p in r.iterdir()), [".git", ".gitignore", ".sinovchi", "README.md", "branchy.py", "calc.py", "tests"])

    @unittest.skipUnless(sys.version_info >= (3, 12), "sys.monitoring")
    def test_failing_tests_are_not_hidden(self):
        """Test yiqilgan bo'lsa foiz ishonchsiz: qamrov «o'tdi» demaydi."""
        self.project({"calc.py": CALC, "tests/test_calc.py": WEAK + "\n    def test_yomon(self):\n        self.fail('x')\n"}, "test.coverage")
        s, cases = self.go("test.coverage")
        self.assertEqual(s["status"], "failed", s)
        self.assertIn("test_yomon", cases["be.unit: o'lchov paytida testlar yiqildi"]["message"])

    def test_readers(self):
        self.assertEqual(quality.read_lcov("SF:lib/a.dart\nDA:1,3\nDA:2,0\nend_of_record\n"), {"lib/a.dart": (1, 2)})
        self.assertEqual(quality.read_summary({"total": {}, "/r/a.ts": {"lines": {"total": 4, "covered": 3}}}), {"/r/a.ts": (3, 4)})
        self.assertEqual(quality.read_go("mode: set\nm/a.go:1.2,3.4 2 1\nm/a.go:5.2,6.4 3 0\n"), {"m/a.go": (2, 5)})
        self.assertEqual(quality.read_llvm({"data": [{"files": [{"filename": "/r/a.swift", "summary": {"lines": {"count": 9, "covered": 2}}}]}]}), {"/r/a.swift": (2, 9)})
        x = '<!DOCTYPE report PUBLIC "x" "y"><report name="r"><package name="uz/a"><sourcefile name="A.java"><counter type="LINE" missed="1" covered="3"/></sourcefile></package></report>'
        self.assertEqual(quality.read_jacoco(x), {"uz/a/A.java": (3, 4)})


class FlakyTest(QualityCase):
    def test_mixed_and_always_failing(self):
        t = ("import pathlib\nimport unittest\nP = pathlib.Path({0!r})\n\n\nclass T(unittest.TestCase):\n    def test_navbat(self):\n        n = int(P.read_text()) if P.exists() else 0\n"
             "        P.write_text(str(n + 1))\n        self.assertEqual(n % 2, 0)\n\n    def test_doim(self):\n        self.fail('x')\n\n    def test_yaxshi(self):\n        pass\n").format(str(self.tmp / "son"))
        self.project({"tests/test_a.py": t}, "test.flaky", {"times": 3})
        s, cases = self.go("test.flaky")
        self.assertEqual([n for n, c in cases.items() if c["status"] == "failed"], ["beqaror: test_navbat"])
        self.assertIn("3 yurishdan 2 tasida o'tdi, 1 tasida yiqildi", cases["beqaror: test_navbat"]["message"])
        self.assertIn("doim yiqiladi 1", s["message"])
        self.assertEqual(s["status"], "failed")

    def test_nothing_to_repeat(self):
        self.project({"tests/test_a.py": WEAK}, "test.flaky", parser="exit")
        self.assertEqual(self.go("test.flaky")[0]["status"], "not_applicable")

    def test_options(self):
        base = {"project": {"name": "p"}, "repos": {"r": {"path": "/x"}}}
        config.parse({**base, "kinds": {"test.flaky": {"driver": "flaky", "options": {"times": 3}}}})
        with self.assertRaises(config.ConfigError):
            config.parse({**base, "kinds": {"test.flaky": {"driver": "flaky", "options": {"times": "3"}}}})


if __name__ == "__main__":
    unittest.main()
