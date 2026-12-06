import ast
import tomllib
import unittest
from pathlib import Path

from helpers import ROOT, TmpHome

from sinovchi import config, detect, junit, redact, results
from sinovchi.jsonschema_lite import validate


class RedactTest(unittest.TestCase):
    def test_patterns(self):
        # sintetik qiymatlar
        src = ("tel +998 90 000 00 00; tel2 998900000000; karta 4111 1111 1111 1111; "
               "pinfl 12345678901234; pasport AA1234567; mail demo@example.com; "
               "jwt eyJhbGciOi.eyJzdWIiOiIx.c2lnbmF0dXJl; Bearer abcdefghijklmnop12; password=hunter22")
        out = redact.redact(src)
        for raw in ("000 00 00", "998900000000", "4111", "12345678901234", "AA1234567", "demo@example.com",
                    "eyJhbGciOi", "abcdefghijklmnop12", "hunter22"):
            self.assertNotIn(raw, out, raw)
        for kind in ("telefon", "karta", "pinfl", "pasport", "pochta", "token", "sir"):
            self.assertIn(f"‹yashirildi:{kind}›", out, kind)

    def test_non_luhn_number_kept(self):
        self.assertEqual(redact.redact("id 1234 5678 9012 3456"), "id 1234 5678 9012 3456")

    def test_plain_text_untouched(self):
        for s in ("BUILD SUCCESSFUL in 12s; 42 tests completed, 2026-12-06",
                  "401 (tokensiz/yaroqsiz token)", "uuid 00000000-0000-0000-0000-000000000000"):
            self.assertEqual(redact.redact(s), s)

    def test_findings(self):
        # sintetik: ochiq test karta raqami
        self.assertEqual(redact.findings("ok"), [])
        self.assertIn("karta", redact.findings("4111111111111111"))


class ConfigTest(unittest.TestCase):
    BASE = {"project": {"name": "demo"}, "repos": {"be": {"path": "/tmp/x", "stack": "gradle"}},
            "kinds": {"be.unit": {"repo": "be", "cmd": ["./gradlew", "test"], "reports": ["build/*.xml"]}}}

    def test_valid(self):
        c = config.parse(self.BASE)
        self.assertEqual(c.name, "demo")
        self.assertEqual(c.kinds["be.unit"].parser, "junit")
        self.assertEqual(c.kinds["be.unit"].timeout, 1800)
        self.assertEqual(c.keep_runs, 50)

    def test_errors(self):
        bad = [
            {**self.BASE, "extra": {}},
            {**self.BASE, "project": {"name": "Bad Name"}},
            {**self.BASE, "kinds": {"be.nope": {"repo": "be", "cmd": ["x"]}}},
            {**self.BASE, "kinds": {"be.unit": {"repo": "nope", "cmd": ["x"]}}},
            {**self.BASE, "kinds": {"be.unit": {"repo": "be", "cmd": "x"}}},
            {**self.BASE, "kinds": {"be.unit": {"repo": "be", "cmd": ["x"], "parser": "junit"}}},
            {**self.BASE, "kinds": {"be.unit": {"repo": "be", "cmd": ["x"], "timeout": 0}}},
            {**self.BASE, "repos": {"be": {"path": "/x", "stack": "cobol"}}},
            {**self.BASE, "retention": {"keep_runs": -1}},
            {**self.BASE, "kinds": {"be.unit": {"repo": "be", "cmd": ["x"], "reports": ["/abs/*.xml"]}}},
            {**self.BASE, "kinds": {"be.unit": {"repo": "be", "cmd": ["x"], "reports": ["../up/*.xml"]}}},
        ]
        for b in bad:
            with self.assertRaises(config.ConfigError, msg=str(b)):
                config.parse(b)

    def test_dumps_roundtrip(self):
        data = {"project": {"name": "demo"},
                "repos": {"be": {"path": '/tmp/a "b"', "stack": "gradle"}},
                "kinds": {"be.unit": {"repo": "be", "cmd": ["./gradlew", "test"], "reports": ["**/*.xml"],
                                      "env": {"A": "1"}, "enabled": False, "timeout": 60}}}
        back = tomllib.loads(config.dumps(data))
        self.assertEqual(back, data)
        config.parse(back)


class JUnitTest(unittest.TestCase):
    def test_surefire_and_statuses(self):
        # sintetik telefon
        xml = """<testsuite name="s"><testcase classname="a.B" name="ok" time="0.5"/>
        <testcase classname="a.B" name="f" time="1,200.5"><failure message="boom">at +998 90 000 00 00</failure></testcase>
        <testcase classname="a.B" name="e"><error message="npe"/></testcase>
        <testcase classname="a.B" name="s"><skipped/></testcase>
        <testcase classname="a.B" name="fl"><flakyFailure message="x"/></testcase></testsuite>"""
        cases = junit.parse_text(xml)
        self.assertEqual([c.status for c in cases], ["passed", "failed", "error", "skipped", "flaky"])
        self.assertEqual(cases[0].duration, 0.5)
        self.assertEqual(cases[1].duration, 1200.5)
        self.assertNotIn("000 00 00", cases[1].message)

    def test_testsuites_root(self):
        xml = '<testsuites><testsuite><testcase name="a"/></testsuite><testsuite><testcase name="b"/></testsuite></testsuites>'
        self.assertEqual(len(junit.parse_text(xml)), 2)

    def test_not_junit(self):
        with self.assertRaises(junit.JUnitError):
            junit.parse_text("<html/>")
        with self.assertRaises(junit.JUnitError):
            junit.parse_text("<testsuite>")


class SchemaTest(unittest.TestCase):
    def test_lite_validator(self):
        s = {"type": "object", "required": ["a"], "additionalProperties": False,
             "properties": {"a": {"type": "integer", "minimum": 1}, "b": {"enum": ["x"]}}}
        self.assertEqual(validate({"a": 2}, s), [])
        self.assertTrue(validate({"a": 0}, s))
        self.assertTrue(validate({"a": True}, s))
        self.assertTrue(validate({"a": 1, "c": 1}, s))
        self.assertTrue(validate({"a": 1, "b": "y"}, s))

    def test_run_matches_schema(self):
        r = results.Run(project="demo", run_id="20261206-120000", started="t", finished="t")
        r.suites.append(results.Suite(kind="be.unit", repo="be", cmd="x", status="passed",
                                      cases=[results.Case(name="a", status="passed")]))
        self.assertEqual(results.check(r.to_dict()), [])
        bad = r.to_dict()
        bad["suites"][0]["status"] = "ok"
        self.assertTrue(results.check(bad))

    def test_status_rollup(self):
        def run(*sts):
            r = results.Run(project="p", run_id="20261206-120000", started="t")
            r.suites = [results.Suite(kind="be.unit", repo=str(i), cmd="", status=s) for i, s in enumerate(sts)]
            return r.status()
        self.assertEqual(run("passed", "failed", "error"), "failed")
        self.assertEqual(run("passed", "error"), "error")
        self.assertEqual(run("passed", "flaky"), "flaky")
        self.assertEqual(run("skipped", "not_applicable"), "skipped")
        self.assertEqual(run(), "not_applicable")


class DetectTest(TmpHome):
    def test_gradle(self):
        r = self.tmp / "be"
        r.mkdir()
        (r / "gradlew").write_text("#!/bin/sh\n")
        (r / "build.gradle.kts").write_text('plugins { id("checkstyle") }\n'
                                            'dependencies { testImplementation("org.testcontainers:oracle-xe") '
                                            'implementation("org.springdoc:springdoc-openapi") }\n'
                                            'tasks.register<Test>("integrationTest")\n')
        d = detect.detect(r)
        self.assertEqual(d["stack"], "gradle")
        self.assertEqual(d["kinds"]["be.unit"]["cmd"], ["./gradlew", "test"])
        self.assertIn("be.integration", d["kinds"])
        self.assertEqual(d["kinds"]["be.static"]["cmd"], ["./gradlew", "checkstyleMain"])
        self.assertTrue(any("Docker" in n for n in d["notes"]))

    def test_maven(self):
        r = self.tmp / "mvn"
        r.mkdir()
        (r / "pom.xml").write_text("<project><artifactId>maven-failsafe-plugin</artifactId></project>")
        d = detect.detect(r)
        self.assertEqual(d["stack"], "maven")
        self.assertEqual(d["kinds"]["be.unit"]["cmd"][0], "mvn")
        self.assertIn("be.integration", d["kinds"])

    def test_flutter(self):
        r = self.tmp / "app"
        (r / "lib" / "l10n").mkdir(parents=True)
        (r / "lib" / "l10n" / "app_uz.arb").write_text("{}")
        (r / "pubspec.yaml").write_text("name: app\ndependencies:\n  flutter:\n    sdk: flutter\ndev_dependencies:\n  bloc_test: any\n")
        (r / "test").mkdir()
        (r / "test" / "a_test.dart").write_text("void main() { test('x', () {}); }")
        (r / "test" / "b_test.dart").write_text("void main() { testWidgets('x', (t) async {}); }")
        d = detect.detect(r)
        self.assertEqual(d["stack"], "flutter")
        self.assertEqual(d["kinds"]["mob.unit"]["parser"], "flutter")
        self.assertIn("mob.widget", d["kinds"])
        self.assertNotIn("mob.golden", d["kinds"])
        self.assertEqual(d["kinds"]["mob.i18n"], {"driver": "i18n"})
        self.assertEqual(d["kinds"]["mob.static"]["parser"], "dart-analyze")

    def test_unknown_and_missing(self):
        self.assertEqual(detect.detect(self.tmp)["stack"], "other")
        self.assertEqual(detect.detect(self.tmp / "nope")["stack"], "other")


class IndependenceTest(unittest.TestCase):
    """AC1: yadro Loyihaçi haqida hech narsa bilmaydi."""

    def test_no_platform_imports_or_paths(self):
        for f in (ROOT / "sinovchi").rglob("*.py"):
            text = f.read_text(encoding="utf-8")
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                else:
                    continue
                for n in names:
                    self.assertFalse(n.startswith(("loyihachi", "ctl", "devwork", "panel")), f"{f}: {n}")
            low = text.lower()
            for bad in ("loyihachi", "project.json", "state.db"):
                self.assertNotIn(bad, low, f"{f.relative_to(ROOT)}: {bad}")


if __name__ == "__main__":
    unittest.main()
