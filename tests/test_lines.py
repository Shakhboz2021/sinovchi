"""0023: o'zgargan satr testda yurganmi. Haqiqiy git repo, haqiqiy unittest, haqiqiy o'lchov."""
import json
import os
import shutil
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT, TmpHome
from sinovchi import commits, config, lines, paths
from test_commits import CART, TEST, Repo

NEW = sys.version_info >= (3, 12)
REFUND = CART + "\n\ndef refund(paid):\n    return paid\n"


class DiffTest(unittest.TestCase):
    def test_added(self):
        self.assertEqual(lines.added("@@ -1 +1 @@\n-a\n+b\n@@ -5,2 +4,0 @@ def f\n-x\n-y\n@@ -9,0 +8,3 @@\n+a\n"), ([1, 8, 9, 10], 1))

    def test_spans(self):
        self.assertEqual(lines.spans([11, 6, 9, 10]), "6, 9-11")
        self.assertEqual(lines.spans(range(1, 20, 2)), "1, 3, 5, 7, 9, 11 …")


@unittest.skipUnless(NEW, "Python 3.12+ kerak")
class PythonTest(TmpHome):
    def look(self, text, use="", nums=None):
        """`text` modulini yuklab, `use` ni yurgizadi; (yurgan, yurmagan) satrlar."""
        text, out = textwrap.dedent(text).lstrip("\n"), self.tmp / "out"
        (self.tmp / "m.py").write_text(text, encoding="utf-8")
        out.mkdir(exist_ok=True)
        for f in out.iterdir():
            f.unlink()
        subprocess.run([sys.executable, "-B", "-c", f"import m\n{use}"], cwd=self.tmp, check=True, capture_output=True,
                       env={**os.environ, "PYTHONPATH": str(lines.HOOKS), "SINOVCHI_LINES": str(out), "SINOVCHI_LINES_ROOT": str(self.tmp)})
        r = lines.python(text, nums or range(1, len(text.splitlines()) + 1), lines._python_seen(out, self.tmp).get("m.py", set()))
        return r.ran, r.missed

    def test_body_not_called(self):
        self.assertEqual(self.look("def f(a):\n    return a\n"), ([], [1, 2]))
        self.assertEqual(self.look("def f(a):\n    return a\n", "m.f(1)"), ([1, 2], []))

    def test_ac7_one_line_function(self):
        self.assertEqual(self.look("def f(a): return a\ng = lambda a: a\n"), ([], [1, 2]))
        self.assertEqual(self.look("def f(a): return a\ng = lambda a: a\n", "m.f(1); m.g(1)"), ([1, 2], []))

    def test_header_with_decorator_and_long_signature(self):
        code = """
            def wrap(f):
                return f

            @wrap
            def f(
                a: int,
                b=1,
            ) -> int:
                return a
            """
        self.assertEqual(self.look(code)[1], [4, 5, 6, 7, 8, 9])
        self.assertEqual(self.look(code, "m.f(1)")[1], [])

    def test_ac5_nothing_to_run(self):
        code = '''
            """Hujjat
            davomi."""
            # izoh

            from typing import TYPE_CHECKING
            if TYPE_CHECKING:
                import json


            class Base:
                """Hujjat."""
                def later(self):
                    ...
            '''
        self.assertEqual(self.look(code)[1], [])

    def test_branches(self):
        code = """
            def f(a):
                if a:
                    return 1
                else:
                    x = 2
                try:
                    x += 1
                except ValueError:
                    x = 0
                finally:
                    x += 1
                return x
            """
        self.assertEqual(self.look(code, "m.f(0)")[1], [3, 8, 9])
        self.assertEqual(self.look(code, "m.f(1)")[1], [5, 6, 7, 8, 9, 11, 12])

    def test_long_statement(self):
        code = """
            def f():
                return dict(
                    a=1,
                    b=(
                        2
                    ),
                )

            RATES = {
                "a": 1,
                "b": 2,
            }
            """
        self.assertEqual(self.look(code)[1], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(self.look(code, "m.f()")[1], [])

    def test_assert_message_runs_only_on_failure(self):
        code = "def f(a):\n    assert a, (\n        'xabar')\n"
        self.assertEqual(self.look(code)[1], [1, 2, 3])
        self.assertEqual(self.look(code, "m.f(1)")[1], [])

    def test_other_forms(self):
        code = """
            import asyncio
            from dataclasses import dataclass


            @dataclass
            class A:
                x: int = 1

                @property
                def y(self):
                    return [i for i in range(self.x) if i >= 0]


            async def go(n):
                async with asyncio.timeout(5):
                    await asyncio.sleep(0)
                for i in range(n):
                    yield i


            def pick(v):
                global LAST
                match v:
                    case 1:
                        LAST = "bir"
                    case _:
                        LAST = f"{v}"
                while True:
                    break
                with open("m.py") as f:
                    assert f
                return sum(i * 2 for i in range(3))


            async def every():
                return [i async for i in go(2)]
            """
        self.assertEqual(self.look(code, "m.A().y; m.pick(1); m.pick(2); m.asyncio.run(m.every())")[1], [])

    def test_ac6_child_process_killed_and_forked(self):
        code = """
            import os
            def f():
                return 1
            def g():
                return 2
            """
        self.assertEqual(self.look(code, "import subprocess,sys; subprocess.run([sys.executable,'-B','-c','import m,os; m.f(); os._exit(0)'], check=True)")[1], [4, 5])
        if hasattr(os, "fork"):
            self.assertEqual(self.look(code, "import os\np=os.fork()\nif not p:\n    m.g(); os._exit(0)\nos.waitpid(p,0)")[1], [2, 3])

    def test_environment_is_left_as_it_was(self):
        own = self.tmp / "own"
        own.mkdir()
        (own / "sitecustomize.py").write_text("import sys\nsys.mine = 1\n", encoding="utf-8")
        env = {**os.environ, "SINOVCHI_LINES": str(self.tmp), "SINOVCHI_LINES_ROOT": str(self.tmp), "PYTHONPATH": os.pathsep.join([str(lines.HOOKS), str(own)])}
        out = subprocess.run([sys.executable, "-B", "-c", "import sys; print(sys.mine, any('hooks' in p for p in sys.path))"], env=env, capture_output=True, text=True, check=True)
        self.assertEqual((out.stdout, out.stderr), ("1 False\n", ""))


@unittest.skipUnless(NEW, "Python 3.12+ kerak")
class CommitLinesTest(Repo):
    def test_ac1_untested_function_in_a_tested_file(self):
        self.commit("refund", {"shop/cart.py": REFUND})
        self.commit("tiyin", {"shop/cart.py": REFUND.replace("return paid", "return paid * 100")})
        e = self.check()
        self.assertEqual((e["verdict"], e["why"]), ("tekshirilmagan", ["o'zgargan satr testda yurgani ko'rinmadi: shop/cart.py:6"]))
        self.assertEqual((e["lines"]["ran"], e["lines"]["total"]), (0, 1))

    def test_ran_lines_are_fine(self):
        self.commit("same", {"shop/cart.py": CART.replace("p * n for p, n", "n * p for p, n")})
        e = self.check()
        self.assertEqual((e["verdict"], e["lines"]["ran"], e["lines"]["total"], e["lines"]["unmeasured"]), ("buzmadi", 1, 1, []))

    def test_ac3_dynamic_module(self):
        load = "import importlib\nimport unittest\n\n\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertEqual(1, importlib.import_module('shop.' + 'extra').one())\n"
        self.commit("extra", {"shop/extra.py": "def one():\n    return 1\n", "tests/test_extra.py": load})
        self.assertEqual(self.check()["verdict"], "buzmadi")

    def test_two_languages_in_one_commit(self):
        self.commit("ikki", {"shop/cart.py": CART.replace("p * n for p, n", "n * p for p, n"), "tool.rb": "x = 1\n"})
        e = self.check()
        self.assertEqual((e["lines"]["ran"], e["lines"]["unmeasured"]), (1, ["tool.rb: Ruby o'lchovi yozilmadi"]))

    def test_ac5_comment_only(self):
        self.commit("refund", {"shop/cart.py": REFUND})
        self.commit("izoh", {"shop/cart.py": REFUND.replace("    return paid", "    # so'mda\n    return paid")})
        self.assertEqual(self.check()["verdict"], "buzmadi")

    def test_ac8_only_deleted(self):
        self.commit("two", {"shop/cart.py": CART.replace("    return", "    items = list(items)\n    return")})
        self.commit("one", {"shop/cart.py": CART})
        e = self.check()
        self.assertEqual((e["verdict"], e["lines"]["total"], e["lines"]["deleted"]), ("buzmadi", 0, ["shop/cart.py"]))
        self.commit("alone", {"shop/lone.py": "def a():\n    return 1\n\n\ndef b():\n    return 2\n"})
        self.commit("less", {"shop/lone.py": "def a():\n    return 1\n"})
        self.assertIn("bog'langan test importlardan topilmadi: shop/lone.py", self.check()["why"][0])

    def test_ac4_no_record_falls_back_to_imports(self):
        self.configure((sys.executable, "-B", "-E", "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-v"))      # -E: PYTHONPATH o'qilmaydi
        self.commit("refund", {"shop/cart.py": REFUND})
        e = self.check()
        self.assertEqual((e["verdict"], e["lines"]["total"]), ("buzmadi", 0))
        self.assertEqual(e["lines"]["unmeasured"], ["shop/cart.py: o'lchov yozilmadi (Python 3.12+ va PYTHONPATH kerak)"])

    def test_ac9_failure_caused_by_measuring(self):
        odd = TEST + "\n    def test_env(self):\n        import os\n        self.assertNotIn('SINOVCHI_LINES', os.environ)\n"
        self.commit("env", {"tests/test_cart.py": odd})
        self.commit("next", {"shop/cart.py": CART + "\n"})
        with mock.patch.dict(os.environ):                # Sinovçi o'zini tekshirganda bu test ham o'lchov ostida yuradi
            os.environ.pop("SINOVCHI_LINES", None)
            e = self.check("HEAD~1")
        self.assertEqual((e["verdict"], len(e["flaky"])), ("buzmadi", 1))

    def test_repo_in_a_subfolder(self):
        sub = "[repos.app]\npath = "
        self.commit("move", {"back/shop/__init__.py": "", "back/shop/cart.py": REFUND, "back/tests/__init__.py": "", "back/tests/test_cart.py": TEST})
        self.configure()
        f = next((self.tmp).rglob("shop.toml"))
        f.write_text(f.read_text(encoding="utf-8").replace(sub + json.dumps(str(self.app)), sub + json.dumps(str(self.app / "back"))), encoding="utf-8")
        self.cfg = config.load(f)
        self.commit("tiyin", {"back/shop/cart.py": REFUND.replace("return paid", "return paid * 100")})
        self.assertIn("back/shop/cart.py:6", self.check()["why"][0])
        self.commit("teng", {"back/shop/cart.py": REFUND.replace("p * n", "n * p").replace("return paid", "return paid * 100")})
        e = self.check()
        self.assertEqual((e["verdict"], e["lines"]["ran"]), ("buzmadi", 1))

    def test_old_rule_verdict_is_not_reused(self):
        self.commit("a", {"shop/cart.py": REFUND})
        first = self.check()["run"]
        self.assertEqual(self.check()["run"], first)
        self.addCleanup(setattr, commits, "RULE", commits.RULE)
        commits.RULE = "boshqa"
        self.assertNotEqual(self.check()["run"], first)


class Other(Repo):
    """Boshqa tillar: `FILES` dagi loyihada `total` sinalgan, `discount` sinalmagan."""
    def setUp(self):
        super().setUp()
        self.commit("kod", self.FILES)
        f = paths.project_config("shop")
        f.write_text(f'[project]\nname = "shop"\n[repos.app]\npath = {json.dumps(str(self.app))}\nstack = "other"\n[kinds."be.unit"]\nrepo = "app"\n'
                     f'cmd = {json.dumps(self.CMD)}\nparser = "{self.PARSER}"\n', encoding="utf-8")
        self.cfg = config.load(f)

    def both(self, f, tested, untested):
        text = self.FILES[f]
        self.assertIn(tested[0], text)
        self.assertIn(untested[0], text)
        self.commit("sinalgan", {f: text.replace(*tested)})
        e = self.check()
        self.assertEqual((e["verdict"], e["why"], e["lines"]["unmeasured"], e["lines"]["ran"]), ("buzmadi", [], [], 1))
        self.commit("sinalmagan", {f: text.replace(*tested).replace(*untested)})
        e = self.check()
        n = text[:text.index(untested[0])].count("\n") + 1
        self.assertEqual((e["verdict"], e["why"]), ("tekshirilmagan", [f"o'zgargan satr testda yurgani ko'rinmadi: {f}:{n}"]))


@unittest.skipUnless(shutil.which("go"), "go yo'q")
class GoTest(Other):
    CMD, PARSER = ["go", "test", "-json", "./..."], "go-test"
    FILES = {"go.mod": "module acme.test/shop\n\ngo 1.20\n",
             "cart/cart.go": "package cart\n\nfunc Total(p, n int) int {\n\treturn p * n\n}\n\nfunc Discount(p int) int {\n\treturn p - p*10/100\n}\n",
             "api/api_test.go": 'package api\n\nimport (\n\t"testing"\n\n\t"acme.test/shop/cart"\n)\n\nfunc TestTotal(t *testing.T) {\n\tif cart.Total(2, 3) != 6 {\n\t\tt.Fatal("x")\n\t}\n}\n'}

    def test_ac2(self):                                 # test boshqa paketda
        self.both("cart/cart.go", ("p * n", "n * p"), ("p*10/100", "p*20/100"))

    def test_header(self):
        self.both("cart/cart.go", ("Total(p, n int)", "Total(p int, n int)"), ("Discount(p int) int", "Discount(p int) (r int)"))


@unittest.skipUnless(shutil.which("ruby") and subprocess.run(["ruby", "-e", "require 'minitest'; require 'coverage'; exit Coverage.respond_to?(:supported?)"], capture_output=True).returncode == 0, "ruby yoki minitest yo'q")
class RubyTest(Other):
    CMD, PARSER = ["ruby", "test/cart_test.rb", "-v"], "minitest"
    FILES = {"lib/cart.rb": "class Cart\n  def total(p, n)\n    p * n\n  end\n\n  def discount(p) = p - p * 10 / 100\nend\n",
             "test/cart_test.rb": 'require "minitest/autorun"\nrequire_relative "../lib/cart"\n\nclass CartTest < Minitest::Test\n  def test_total\n    assert_equal 6, Cart.new.total(2, 3)\n  end\nend\n'}

    def test_ac2_ac7(self):                             # `def x = …` satri yuklanganda «yuradi», lekin chaqirilmagan
        self.both("lib/cart.rb", ("p * n", "n * p"), ("p * 10 / 100", "p * 20 / 100"))

    def test_simplecov_is_left_alone(self):
        self.commit("next", {"Gemfile.lock": "GEM\n  specs:\n    simplecov (0.22.0)\n", "lib/cart.rb": self.FILES["lib/cart.rb"].replace("p * n", "n * p")})
        e = self.check()
        self.assertEqual(e["verdict"], "tekshirilmagan")
        self.assertIn("simplecov", e["lines"]["unmeasured"][0])


@unittest.skipUnless(shutil.which("cargo") and lines._llvm(), "cargo yoki mos llvm-cov yo'q")
class RustTest(Other):
    CMD, PARSER = ["cargo", "test", "--offline", "--no-fail-fast"], "cargo"
    FILES = {".gitignore": "target/\nCargo.lock\n", "Cargo.toml": '[package]\nname = "shop"\nversion = "0.1.0"\nedition = "2021"\n',
             "src/lib.rs": "pub fn total(p: i32, n: i32) -> i32 {\n    p * n\n}\n\npub fn discount(p: i32) -> i32 {\n    p - p * 10 / 100\n}\n",
             "tests/cart.rs": "#[test]\nfn total() {\n    assert_eq!(shop::total(2, 3), 6);\n}\n"}

    def test_ac2(self):
        self.both("src/lib.rs", ("p * n", "n * p"), ("p * 10 / 100", "p * 20 / 100"))

    def test_own_flags_are_left_alone(self):
        self.commit("conf", {".cargo/config.toml": '[build]\nrustflags = ["-Cdebuginfo=0"]\n'})
        self.commit("next", {"src/lib.rs": self.FILES["src/lib.rs"].replace("p * n", "n * p")})
        self.assertIn("rustflags", self.check()["lines"]["unmeasured"][0])


class ReportTest(unittest.TestCase):
    def test_go_lines_outside_blocks(self):
        src = 'package a\n\nimport "fmt"\n\nconst Rate = 10\n\nfunc F(a int) {\n\tswitch a {\n\tcase 1:\n\t\tfmt.Println(1)\n\t}\n}\n// izoh\n'
        marks = {(8, 8, True, "l"), (10, 10, False, "l")}
        r = lines.report(".go", src, range(1, 14), marks)
        self.assertEqual((r.ran, r.missed), ([5, 7, 8], [9, 10]))
        self.assertEqual(lines.report(".go", src, range(1, 14), set()).ran, [])
        self.assertEqual(lines.report(".go", src, [5], {(8, 8, False, "l")}).missed, [5])          # fayldan hech narsa yurmagan

    def test_go_block_seen_in_two_packages(self):
        self.assertEqual(lines.report(".go", "a\nx()\n", [2], {(2, 2, False, "l"), (2, 2, True, "l")}).ran, [2])


class PackageTest(unittest.TestCase):
    def test_hooks_are_packaged(self):
        self.assertIn('"hooks/*"', (Path(ROOT) / "pyproject.toml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
