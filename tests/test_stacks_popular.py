"""0021: PHP, Ruby, C/C++ (CMake), Elixir, Deno, Scala, Terraform va Django. Namunalar shu vositalarning haqiqiy chiqishidan olingan."""
import json
import subprocess
import sys
from pathlib import Path

from helpers import TmpHome, git_repo

from sinovchi import config, detect, junit
from sinovchi import run as runner
from sinovchi.drivers import anyinput, deno, elixir, infra, php, ruby
from sinovchi.drivers import python as pyt

MINITEST = """Run options: -v --seed 1

# Running:

Shop::PriceTest#test_narx = 5 bo'lsin = 0.00 s = .
CartTest#test_wrong = 0.02 s = F
CartTest#test_later = 0.00 s = S
CartTest#test_boom = 0.00 s = E

Finished in 0.005972s, 837.2405 runs/s, 502.3443 assertions/s.

  1) Failure:
CartTest#test_wrong [test/a_test.rb:4]:
yig'indi.
Expected: 3
  Actual: 2

  2) Skipped:
CartTest#test_later [test/a_test.rb:6]:
hali emas

  3) Error:
CartTest#test_boom:
ArgumentError: yaroqsiz
    test/a_test.rb:5:in 'CartTest#test_boom'

4 runs, 3 assertions, 1 failures, 1 errors, 1 skips
"""

MIX = """Running ExUnit with seed: 759274, max_cases: 1


CalcTest [test/calc_test.exs]
  * test later [L#7]\r  * test later (skipped) [L#7]
  * test adds [L#3]\r  * test adds (0.01ms) [L#3]
  * test boom [L#5]\r  * test boom (7.1ms) [L#5]

  1) test boom (CalcTest)
     test/calc_test.exs:5
     ** (ArgumentError) yaroqsiz
     stacktrace:
       test/calc_test.exs:5: (test)

  * test blok ichida (qavsli) [L#9]\r  * test blok ichida (qavsli) (0.01ms) [L#9]

Finished in 0.03 seconds (0.00s async, 0.03s sync)
"""


def files(root: Path, **texts) -> Path:
    for name, text in texts.items():
        f = root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    return root


class ParserTest(TmpHome):
    def test_minitest(self):
        got = {(c.classname, c.name): c for c in ruby.parse_minitest(MINITEST)}
        self.assertEqual({k: c.status for k, c in got.items()}, {
            ("Shop::PriceTest", "test_narx = 5 bo'lsin"): "passed", ("CartTest", "test_wrong"): "failed",
            ("CartTest", "test_later"): "skipped", ("CartTest", "test_boom"): "error"})
        self.assertEqual(got["CartTest", "test_wrong"].message, "test/a_test.rb:4\nyig'indi.\nExpected: 3\n  Actual: 2")
        self.assertIn("yaroqsiz", got["CartTest", "test_boom"].message)
        self.assertNotIn("4 runs", got["CartTest", "test_boom"].message)

    def test_rspec_and_a_spec_that_does_not_load(self):
        f = self.tmp / "r.json"
        f.write_text(json.dumps({"version": "3.13", "messages": ["\nAn error occurred while loading ./spec/broken_spec.rb.\nRuntimeError: yuklanmadi"],
                                 "examples": [
            {"description": "a", "full_description": "Savat a", "status": "passed", "file_path": "./spec/a_spec.rb", "run_time": 0.01, "pending_message": None},
            {"description": "b", "full_description": "Savat b", "status": "failed", "file_path": "./spec/a_spec.rb", "run_time": 0.01, "pending_message": None,
             "exception": {"class": "ArgumentError", "message": "yaroqsiz", "backtrace": []}},
            {"description": "c", "full_description": "Savat c", "status": "pending", "file_path": "./spec/a_spec.rb", "run_time": 0, "pending_message": "keyin"}],
            "summary": {"errors_outside_of_examples_count": 1}}), encoding="utf-8")
        got = ruby.parse_rspec(f, self.tmp)
        self.assertEqual([(c.classname, c.name, c.status) for c in got],
                         [("spec/a_spec.rb", "Savat a", "passed"), ("spec/a_spec.rb", "Savat b", "failed"), ("spec/a_spec.rb", "Savat c", "skipped"),
                          ("rspec", "yuklanish", "error")])
        self.assertEqual((got[1].message, got[2].message), ("ArgumentError\nyaroqsiz", "keyin"))
        self.assertIn("broken_spec.rb", got[3].message)

    def test_rubocop(self):
        d = {"metadata": {"rubocop_version": "1.80"}, "files": [{"path": "a.rb", "offenses": [
            {"severity": "convention", "message": "uzun", "cop_name": "Layout/LineLength", "location": {"line": 3}},
            {"severity": "fatal", "message": "sintaksis", "cop_name": "Lint/Syntax", "location": {"line": 9}}]}], "summary": {}}
        self.assertEqual(ruby.parse_rubocop("ogohlantirish\n" + json.dumps(d)),
                         [("info", "Layout/LineLength", "a.rb:3", "uzun"), ("error", "Lint/Syntax", "a.rb:9", "sintaksis")])
        self.assertIsNone(ruby.parse_rubocop("bundler: command not found: rubocop"))

    def test_mix(self):
        for text in (MIX, MIX.replace("\r", "\n")):        # log faylidan o'qilganda `\r` yangi satrga aylanadi
            got = {c.name: c for c in elixir.parse_mix_test(text)}
            self.assertEqual({n: c.status for n, c in got.items()},
                             {"test later": "skipped", "test adds": "passed", "test boom": "failed", "test blok ichida (qavsli)": "passed"})
            self.assertTrue(got["test boom"].message.startswith("** (ArgumentError) yaroqsiz"))
            self.assertNotIn("blok", got["test boom"].message)
        bad = elixir.parse_mix_test("==> demo\nCompiling 3 files (.ex)\n** (Mix) Could not start application ssh")
        self.assertEqual((bad[0].name, bad[0].status), ("kompilyatsiya", "error"))
        self.assertTrue(bad[0].message.startswith("** (Mix) Could not start"))

    def test_phpstan(self):
        d = {"totals": {"errors": 0, "file_errors": 1}, "files": {f"{self.tmp}/src/Calc.php": {"errors": 1, "messages": [
            {"message": "should return string", "line": 4, "ignorable": True, "identifier": "return.type"}]}}, "errors": ["umumiy"]}
        self.assertEqual(php.parse_phpstan("Note: Using configuration file\n" + json.dumps(d), self.tmp),
                         [("error", "phpstan", "", "umumiy"), ("error", "return.type", "src/Calc.php:4", "should return string")])
        self.assertEqual(php.parse_phpstan('{"totals":{"errors":0,"file_errors":0},"files":[],"errors":[]}', self.tmp), [])
        self.assertIsNone(php.parse_phpstan("Fatal error", self.tmp))

    def test_deno_lint(self):
        d = {"version": 1, "diagnostics": [{"filename": f"file://{self.tmp}/o%20z.ts", "range": {"start": {"line": 1, "col": 2}},
                                            "message": "`any` type is not allowed", "code": "no-explicit-any"}], "errors": []}
        self.assertEqual(deno.parse_lint("Check a.ts\n" + json.dumps(d, indent=2), self.tmp),
                         [("error", "no-explicit-any", "o z.ts:1", "`any` type is not allowed")])
        self.assertIsNone(deno.parse_lint("error: not found", self.tmp))

    def test_junit_reason_comes_first(self):
        one = lambda inner, cls="App.CalcTest": junit.parse_text(  # noqa: E731
            f'<testsuite><testcase name="testX" class="App\\CalcTest" classname="{cls}">{inner}</testcase></testsuite>')[0].message
        self.assertEqual(one("<failure>App\\CalcTest::testX\nFailed asserting that 2 is 3.</failure>"), "Failed asserting that 2 is 3.")
        self.assertEqual(one("<failure>App\\CalcTest::testX</failure>"), "App\\CalcTest::testX")
        self.assertEqual(one('<failure message="Failed"/><system-out>Connecting…\nConnection refused</system-out>'), "Connecting…\nConnection refused")
        self.assertEqual(one('<failure message="2 != 3"/><system-out>shovqin</system-out>'), "2 != 3")


class DetectTest(TmpHome):
    def kinds(self, **texts):
        d = detect.detect(files(self.tmp / "p", **texts))
        return d["stack"], {k: " ".join(v.get("cmd", [])) for k, v in d["kinds"].items()}

    def test_laravel_is_php_not_node(self):
        stack, kinds = self.kinds(**{"composer.json": '{"require-dev": {"phpunit/phpunit": "^12"}}', "package.json": '{"scripts": {"build": "vite"}}'})
        self.assertEqual((stack, kinds), ("php", {"be.unit": "vendor/bin/phpunit --do-not-cache-result --log-junit={out}/junit.xml"}))

    def test_pest_and_phpstan(self):
        _, kinds = self.kinds(**{"composer.json": '{"require-dev": {"pestphp/pest": "^3", "larastan/larastan": "^3"}}'})
        self.assertTrue(kinds["be.unit"].startswith("vendor/bin/pest ") and kinds["be.static"].startswith("vendor/bin/phpstan "))

    def test_ruby(self):
        rails = {"Gemfile": 'gem "rails"\ngem "rubocop-rails-omakase", require: false\n', "bin/rails": "", "test/models/a_test.rb": ""}
        self.assertEqual(self.kinds(**rails), ("ruby", {"be.unit": "bin/rails test -v", "be.static": "bundle exec rubocop --format json --cache false"}))
        _, kinds = self.kinds(**{"Gemfile": 'gem "rspec-rails"\n  gem "standard"\n', "spec/a_spec.rb": ""})
        self.assertIn("rspec", kinds["be.unit"])
        self.assertIn("standardrb", kinds["be.static"])

    def test_cmake(self):
        _, kinds = self.kinds(**{"CMakeLists.txt": "cmake_minimum_required(VERSION 3.21)\nproject(a)\nenable_testing()\n"})
        self.assertIn("ctest", kinds["be.unit"])
        self.assertRegex(kinds["be.unit"], r'--parallel "\$\(getconf')      # sonsiz --parallel xotirani tugatadi
        self.assertEqual(self.kinds(**{"CMakeLists.txt": "project(a)\n"}), ("cmake", {}))

    def test_django(self):
        _, kinds = self.kinds(**{"manage.py": "from django.core.management import x", "requirements.txt": "Django\n", "blog/tests.py": ""})
        self.assertEqual(kinds, {"be.unit": "python3 manage.py test -v 2"})
        _, kinds = self.kinds(**{"pytest.ini": "[pytest]\n"})      # pytest-django sozlangan bo'lsa — u
        self.assertIn("pytest", kinds["be.unit"])

    def test_simple_stacks(self):
        for name, stack, part in (("mix.exs", "elixir", "mix test"), ("deno.json", "deno", "deno test"), ("build.sbt", "sbt", "sbt"), ("main.tf", "terraform", None)):
            with self.subTest(name):
                d = detect.detect(files(self.tmp / stack, **{name: "{}"}))
                self.assertEqual(d["stack"], stack)
                self.assertIn(part or "terraform fmt", " ".join(d["kinds"]["be.unit" if part else "be.static"]["cmd"]))

    def test_monorepo_root_without_tests_hides_nothing(self):
        test = '{"scripts": {"test": "vitest"}, "devDependencies": {"vitest": "3", "react": "19"}}'
        root = files(self.tmp / "m", **{"package.json": '{"private": true}', "apps/a/package.json": test, "vendor/x/package.json": test,
                                        "infra/main.tf": "", "infra/net/main.tf": "", "ex/mix.exs": "", "deps/x/package.json": test, "mix.exs": ""})
        (root / "ex/mix.exs").unlink()
        self.assertEqual([p for p, _ in detect.projects(root)], ["", "apps/a", "infra"])
        (root / "package.json").write_text(test, encoding="utf-8")      # ildizda test bor: u hammasini yuritadi
        self.assertEqual([p for p, _ in detect.projects(root)], ["", "infra"])


class CoveredTest(TmpHome):
    def test_terraform_root_reads_its_folders(self):
        root = files(self.tmp / "tf", **{"main.tf": "", "examples/a/main.tf": ""})
        self.assertEqual([p for p, _ in detect.projects(root)], [""])


class FalseAlarmTest(TmpHome):
    """Mashhur ochiq loyihalarda chiqqan yolg'on signallar. Har birining yonida haqiqiysi: u sezilaversin."""

    def test_formats(self):
        good = {"logo.svg": '<!DOCTYPE svg [<!ENTITY ns "http://x">]><svg a="&ns;"/>', "copyright.xml": "<?xml version='1.0'?>\n<!-- Copyright $YEAR -->\n",
                "feed.json": '{"a": "$t$",\n $if(x)$ "b": 1 $endif$}', "conf.json": '{\n  %# izoh\n "a": "<%= x %>"}', ".fleet/r.json": "// izoh\n{}",
                "binstub.py": "#!/usr/bin/env ruby\nputs 'a\nb'\n", "new.sh": "if [[ -v X ]]; then echo 1; fi\n"}
        bad = {"only.xml": "<!-- izoh -->\n", "real.py": "#!/usr/bin/env python3\nputs 'a\n", "bad.sh": "if then\n"}
        root = files(self.tmp / "f", **good, **bad)
        self.assertEqual({f[2] for f in anyinput.formats(root)[0]}, set(bad))

    def test_env_files(self):
        root = git_repo(self.tmp / "repo", ignore=())
        files(root, **{".env": "", ".env.local": "", ".env.example-e2e": "", ".env.local.demo": "", "tests/app/.env": ""})
        subprocess.run(["git", "-C", str(root), "add", "-f", "."], check=True)
        got = lambda: {f[2]: f[0] for f in anyinput.secrets(root)[0] if f[1] == "env-git'da"}  # noqa: E731
        self.assertEqual(got(), {".env": "error", ".env.local": "error", "tests/app/.env": "warning"})
        files(root, **{"symfony.lock": "{}"})
        self.assertEqual(got(), {".env": "warning", ".env.local": "error", "tests/app/.env": "warning"})

    def test_url_password_for_reserved_hosts(self):
        cred = "://sri:" + "t3st" + "@"
        for host in ("example.com/x", "db.example.org:80", "127.0.0.1:3000", "localhost", "a.test/x"):
            self.assertEqual(anyinput.scan_line(f"u('http{cred}{host}')"), [], host)
        for host in ("example.com.evil.uz", "db.dokon.uz", "localhost.uz"):
            self.assertEqual(anyinput.scan_line(f"u('http{cred}{host}')"), [("error", "url-parol")], host)

    def test_k8s_secret_and_ci_database(self):
        manifest = "apiVersion: v1\nkind: Secret\nstringData:\n  port: '5432'\n  host: db\n  pass" + "word: s3cr\n"
        self.assertEqual([(f[0], f[1], f[2]) for f in infra.kubernetes(manifest)], [("error", "ochiq-sir", 6)])
        ci = ("on: push\npermissions: read-all\njobs:\n  t:\n    runs-on: x\n    services:\n      db:\n        env:\n          POSTGRES_PASSWORD: postgres\n"
              "          MYSQL_ALLOW_EMPTY_PASSWORD: 'yes'\n    env:\n      API_" + "TOKEN: abcd1234\n      DB_PASSWORD: postgres\n")
        self.assertEqual([(f[0], f[2]) for f in infra.workflow(ci) if f[1] == "ochiq-sir"], [("info", 9), ("error", 12), ("error", 13)])

    def test_docstring_is_not_the_reason(self):
        text = ("test_wrong (shop.tests.CartTest.test_wrong)\nizohli test ... FAIL\n\n" + "=" * 70 + "\nFAIL: test_wrong (shop.tests.CartTest.test_wrong)\nizohli test\n"
                + "-" * 70 + "\nTraceback (most recent call last):\nAssertionError: 2 != 3\n\n" + "-" * 70 + "\nRan 1 test in 0.001s\n")
        c, = pyt.parse_unittest(text)
        self.assertEqual((c.status, c.message), ("failed", "Traceback (most recent call last):\nAssertionError: 2 != 3"))


class OutTest(TmpHome):
    """`{out}`: hisobot repo'dan tashqarida; run'dan keyin na repo'da, na vaqtinchalik papkada iz qoladi."""

    def run_it(self, code, **kind):
        repo = git_repo(self.tmp / "repo")
        cfg = config.parse({"project": {"name": "demo"}, "repos": {"be": {"path": str(repo), "stack": "php"}},
                            "kinds": {"be.unit": {"repo": "be", "cmd": [sys.executable, "-c", code, "{out}"], "reports": ["{out}/junit.xml"], **kind}}})
        return repo, runner.run(cfg)[2]["suites"][0]

    def test_report_is_read_and_removed(self):
        code = ("import sys,pathlib; d=pathlib.Path(sys.argv[1]); d.joinpath('junit.xml').write_text('<testsuite><testcase name=\"a\"/></testsuite>');"
                f"pathlib.Path({str(self.tmp / 'where')!r}).write_text(str(d))")
        repo, s = self.run_it(code)
        self.assertEqual((s["status"], len(s["cases"]), s["repo_changes"]), ("passed", 1, []))
        self.assertFalse(Path((self.tmp / "where").read_text(encoding="utf-8")).exists())
        self.assertTrue(s["cmd"].endswith("/tmp/sinovchi-out"))

    def test_reason_is_the_last_line(self):
        _, s = self.run_it("print('bundler: command not found: rspec\\n'); raise SystemExit(127)")
        self.assertEqual(s["status"], "error")
        self.assertEqual(s["message"], "hisobot topilmadi (junit.xml); chiqish kodi 127; sababi: bundler: command not found: rspec")

    def test_reason_is_the_first_compiler_error(self):
        _, s = self.run_it("print('src/a.cc:3:5: error: x yo\\'q\\nmake: *** Error 2'); raise SystemExit(2)")
        self.assertIn("sababi: src/a.cc:3:5: error: x yo'q", s["message"])

    def test_missing_vendor(self):
        _, s = self.run_it("pass", requires=["vendor"])
        self.assertIn("composer install", s["message"])
