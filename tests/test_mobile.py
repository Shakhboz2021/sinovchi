import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from helpers import FIXTURES, TmpHome, git_repo

from sinovchi import config
from sinovchi import run as runner
from sinovchi.drivers import flutter, i18n

PY = sys.executable
MACHINE = (FIXTURES / "flutter_machine.jsonl").read_text(encoding="utf-8")


def write_tests(repo: Path):
    t = repo / "test"
    t.mkdir(parents=True, exist_ok=True)
    (t / "math_test.dart").write_text("void main() { group('m', () { test('adds', () {}); }); }")
    (t / "greeting_widget_test.dart").write_text("void main() { testWidgets('w', (t) async {}); }")
    (t / "greeting_golden_test.dart").write_text(
        "void main() { testWidgets('g', (t) async { await expectLater(x, matchesGoldenFile('g.png')); }); }")
    (t / "demo_pkg_test.dart").write_text("void main() { test('adds one', () {}); }")
    (t / "helpers.dart").write_text("// test emas")


class MachineParserTest(unittest.TestCase):
    def test_real_flutter_stream(self):
        cases = flutter.parse_machine(MACHINE, Path("/repo"))
        st = {c.name: c.status for c in cases}
        self.assertEqual(st, {"adds one to input values": "passed", "math adds": "passed", "math fails": "failed",
                              "math skipped": "skipped", "shows title": "passed", "golden": "error"})
        by = {c.name: c for c in cases}
        self.assertIn("Expected: <3>", by["math fails"].message)
        self.assertEqual(by["math fails"].classname, "test/math_test.dart")
        self.assertEqual(by["math skipped"].message, "later")
        self.assertIn("EXCEPTION CAUGHT", by["golden"].message)   # print xabarlari ham qo'shiladi
        self.assertGreaterEqual(by["math fails"].duration, 0)

    def test_load_failure_becomes_case(self):
        stream = "\n".join(json.dumps(e) for e in [
            {"type": "suite", "suite": {"id": 0, "path": "/repo/test/broken_test.dart"}},
            {"type": "testStart", "test": {"id": 1, "name": "loading /repo/test/broken_test.dart", "suiteID": 0}, "time": 0},
            {"type": "error", "testID": 1, "error": "Compilation failed", "stackTrace": "", "isFailure": False},
            {"type": "testDone", "testID": 1, "result": "error", "hidden": True, "skipped": False, "time": 5},
        ])
        cases = flutter.parse_machine(stream, Path("/repo"))
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0].status, "error")
        self.assertEqual(cases[0].name, "yuklanish: test/broken_test.dart")

    def test_garbage_ignored(self):
        self.assertEqual(flutter.parse_machine("salom\n[1,2]\n{bad json\n"), [])


class ClassifyTest(TmpHome):
    def test_select_files(self):
        write_tests(self.tmp)
        self.assertEqual(flutter.select_files(self.tmp, "unit"), ["test/demo_pkg_test.dart", "test/math_test.dart"])
        self.assertEqual(flutter.select_files(self.tmp, "widget"), ["test/greeting_widget_test.dart"])
        self.assertEqual(flutter.select_files(self.tmp, "golden"), ["test/greeting_golden_test.dart"])
        self.assertEqual(len(flutter.select_files(self.tmp, "all")), 4)
        self.assertEqual(flutter.select_files(self.tmp / "nope", "all"), [])


class AnalyzeTest(unittest.TestCase):
    def test_real_output(self):
        f = flutter.parse_analyze((FIXTURES / "dart_analyze.txt").read_text(), Path("/repo"))
        self.assertEqual([x[:3] for x in f], [("warning", "UNUSED_LOCAL_VARIABLE", "lib/greeting.dart:9"),
                                             ("warning", "UNUSED_IMPORT", "test/greeting_widget_test.dart:1")])
        self.assertEqual(flutter.parse_analyze("Analyzing...\nNo issues found!\n"), [])


class I18nTest(TmpHome):
    def make(self, arbs: dict, dart: dict = None, l10n=None):
        r = self.tmp / "app"
        (r / "lib" / "l10n").mkdir(parents=True)
        for name, data in arbs.items():
            (r / "lib" / "l10n" / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        for name, text in (dart or {}).items():
            p = r / "lib" / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        if l10n:
            (r / "l10n.yaml").write_text(l10n)
        return r

    def test_arb_checks(self):
        r = self.make({
            "app_uz.arb": {"@@locale": "uz", "hello": "Salom, {name}!", "@hello": {"placeholders": {"name": {}}},
                           "bye": "Xayr", "title": "Pensiya hisoboti", "brand": "Loyiha"},
            "app_ru.arb": {"@@locale": "ru", "hello": "Привет, {user}!", "bye": "", "title": "Pensiya hisoboti",
                           "brand": "Loyiha", "old": "x"},
            "app_en.arb": {"hello": "Hi, {name}!", "bye": "Bye", "title": "Pension report"},
        }, l10n="arb-dir: lib/l10n\ntemplate-arb-file: app_uz.arb\n")
        cases, msg = i18n.check_arb(r, {"allow_same": ["brand"]})
        st = {c.name: c for c in cases}
        self.assertEqual(st["i18n · en: yetishmagan kalitlar"].status, "failed")
        self.assertIn("brand", st["i18n · en: yetishmagan kalitlar"].message)
        self.assertEqual(st["i18n · ru: yetishmagan kalitlar"].status, "passed")
        self.assertIn("old", st["i18n · ru: ortiqcha kalitlar"].message)
        self.assertIn("bye", st["i18n · ru: bo'sh qiymatlar"].message)
        self.assertIn("title", st["i18n · ru: tarjima qilinmagan"].message)
        self.assertNotIn("brand", st["i18n · ru: tarjima qilinmagan"].message)  # allow_same
        self.assertIn("hello", st["i18n · ru: placeholder'lar"].message)
        self.assertEqual(st["i18n · en: placeholder'lar"].status, "passed")
        self.assertIn("asl: app_uz.arb", msg)

    def test_hardcoded_text(self):
        r = self.make({"app_uz.arb": {"a": "A"}}, {
            "screen.dart": "Text('Xush kelibsiz'),\nText(l10n.title),\nTextField(decoration: InputDecoration(hintText: \"Ism kiriting\")),\n"
                           "Text('\\$count'),\nText('Ok'), // i18n-ignore\n// Text('izoh')\nText('12:30'),\n",
            "gen/app_localizations_uz.dart": "Text('Generatsiya')",
            "model.g.dart": "Text('Generated')",
        })
        hits = i18n.hardcoded(r, {})
        self.assertEqual([(f, n) for f, n, _ in hits], [("lib/screen.dart", 1), ("lib/screen.dart", 3)])
        cases, msg = i18n.run(r, {})
        self.assertTrue(any(c.name == "i18n · kodda qattiq matn · lib/screen.dart" and c.status == "failed" for c in cases))
        self.assertIn("qattiq matn: 2 ta", msg)
        self.assertEqual(i18n.hardcoded(r, {"exclude": ["lib/screen.dart"]}), [])

    def test_missing_arb_dir(self):
        r = self.tmp / "noarb"
        (r / "lib").mkdir(parents=True)
        cases, msg = i18n.check_arb(r, {})
        self.assertEqual(cases, [])
        self.assertIn("topilmadi", msg)


class FlutterRunTest(TmpHome):
    def setUp(self):
        super().setUp()
        self.repo = git_repo(self.tmp / "app")
        write_tests(self.repo)
        subprocess.run(["git", "-C", str(self.repo), "add", "-A"], check=True)
        # sintetik muallif
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "commit", "-q", "-m", "tests"], check=True)

    def cfg(self, kinds):
        return config.parse({"project": {"name": "demo"}, "repos": {"app": {"path": str(self.repo), "stack": "flutter"}},
                             "kinds": kinds})

    def test_split_runs_and_golden_media(self):
        fake = [PY, str(FIXTURES / "fake_flutter.py"), "test", "--machine"]
        _, run_dir, data = runner.run(self.cfg({
            "mob.unit": {"repo": "app", "cmd": fake, "parser": "flutter"},
            "mob.golden": {"repo": "app", "cmd": fake, "parser": "flutter"},
        }))
        s = {x["kind"]: x for x in data["suites"]}
        self.assertIn("test/math_test.dart", s["mob.unit"]["cmd"])
        self.assertNotIn("golden", s["mob.unit"]["cmd"])
        golden = s["mob.golden"]
        g = next(c for c in golden["cases"] if c["name"] == "golden")
        self.assertEqual(g["status"], "error")
        self.assertEqual(len(g["media"]), 1)
        self.assertTrue((run_dir / g["media"][0]).is_file())
        # failures/ repo'da qolmadi → gitguard toza
        self.assertFalse((self.repo / "test" / "failures").exists())
        self.assertEqual(golden["repo_changes"], [])

    def test_no_files_not_applicable(self):
        shutil.rmtree(self.repo / "test")
        _, _, data = runner.run(self.cfg({"mob.widget": {"repo": "app", "cmd": ["flutter", "test", "--machine"],
                                                         "parser": "flutter"}}))
        self.assertEqual(data["suites"][0]["status"], "not_applicable")

    def test_analyze_and_i18n_kinds(self):
        out = self.tmp / "an.txt"
        out.write_text((FIXTURES / "dart_analyze.txt").read_text())
        (self.repo / "lib" / "l10n").mkdir(parents=True)
        (self.repo / "lib" / "l10n" / "app_uz.arb").write_text('{"a": "A", "b": "B"}')
        (self.repo / "lib" / "l10n" / "app_ru.arb").write_text('{"a": "А"}')
        _, _, data = runner.run(self.cfg({
            "mob.static": {"repo": "app", "cmd": [PY, "-c", f"import sys;print(open({str(out)!r}).read());sys.exit(2)"],
                           "parser": "dart-analyze", "fail_on": "warning"},
            "mob.i18n": {"repo": "app", "driver": "i18n"},
        }))
        s = {x["kind"]: x for x in data["suites"]}
        self.assertEqual(s["mob.static"]["status"], "failed")
        self.assertEqual(len(s["mob.static"]["cases"]), 2)
        self.assertEqual(s["mob.i18n"]["status"], "failed")


@unittest.skipUnless(shutil.which("flutter") and os.environ.get("SINOVCHI_REAL_FLUTTER"),
                     "haqiqiy Flutter sinovi: SINOVCHI_REAL_FLUTTER=1")
class RealFlutterTest(TmpHome):
    def test_real_package(self):
        repo = self.tmp / "pkg"
        subprocess.run(["flutter", "create", "-t", "package", "--project-name", "demo_pkg", str(repo)],
                       check=True, capture_output=True)
        git_repo(repo, ignore=(".dart_tool/", "build/", "pubspec.lock"))
        (repo / "test" / "fail_test.dart").write_text(
            "import 'package:flutter_test/flutter_test.dart';\nvoid main() { test('bad', () => expect(1, 2)); }\n")
        _, _, data = runner.run(config.parse({
            "project": {"name": "real"}, "repos": {"pkg": {"path": str(repo)}},
            "kinds": {"mob.unit": {"repo": "pkg", "cmd": ["flutter", "test", "--machine"], "parser": "flutter"}}}))
        st = {c["name"]: c["status"] for c in data["suites"][0]["cases"]}
        self.assertEqual(st.get("bad"), "failed")
        self.assertIn("passed", st.values())


if __name__ == "__main__":
    unittest.main()
