"""0001 B: Rust (cargo test, clippy), .NET (TRX), Swift (SwiftPM), Python statik tahlili (ruff)."""
import shutil
import sys
import unittest
from pathlib import Path

from helpers import FIXTURES, TmpHome, git_repo

from sinovchi import config, detect
from sinovchi import run as runner
from sinovchi.drivers import dotnet, rust
from sinovchi.drivers import python as pyt

TOOL = str(FIXTURES / "fake_tool.py")


def by_name(cases):
    return {(c.classname, c.name): c for c in cases}


class CargoParserTest(TmpHome):
    def test_targets_failures_and_build_error(self):
        cases = by_name(rust.parse_cargo((FIXTURES / "cargo_test.txt").read_text(encoding="utf-8")))
        self.assertEqual({k: c.status for k, c in cases.items()}, {
            ("src/lib.rs", "tests::adds"): "passed",
            ("src/lib.rs", "tests::later"): "skipped",
            ("src/lib.rs", "tests::panics"): "passed",
            ("src/lib.rs", "tests::wrong"): "failed",
            ("tests/api.rs", "health"): "passed",
            ("doc-tests calc", "src/lib.rs - add (line 3)"): "passed",
            ("cli", "kompilyatsiya"): "error"})
        wrong = cases[("src/lib.rs", "tests::wrong")].message
        self.assertIn("left: 2", wrong)
        self.assertNotIn("RUST_BACKTRACE", wrong)
        self.assertEqual(cases[("src/lib.rs", "tests::later")].message, "hali emas")
        build = cases[("cli", "kompilyatsiya")].message
        self.assertIn("cannot find value `y`", build)
        self.assertNotIn("Compiling", build)

    def test_nothing(self):
        self.assertEqual(rust.parse_cargo("error: no such command: `test`\n"), [])


class ClippyParserTest(TmpHome):
    def test_findings_deduplicated(self):
        f = rust.parse_clippy((FIXTURES / "clippy.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(f, [
            ("warning", "clippy::needless_return", "src/lib.rs:5", "unneeded `return` statement"),
            ("error", "clippy::absurd_extreme_comparisons", "src/lib.rs:10",
             "this comparison involving the minimum or maximum element for this type contains a case that is "
             "always true or always false")])

    def test_clippy_missing(self):
        self.assertIsNone(rust.parse_clippy("error: no such command: `clippy`\n"))
        self.assertEqual(rust.parse_clippy('{"reason":"build-finished","success":true}\n'), [])


class TrxParserTest(TmpHome):
    def test_outcomes(self):
        cases = by_name(dotnet.parse_trx(FIXTURES / "dotnet.trx"))
        self.assertEqual({k: c.status for k, c in cases.items()}, {
            ("Calc.Tests.MathTests", "Adds"): "passed",
            ("Calc.Tests.MathTests", "Divides(a: 4, b: 0)"): "failed",
            ("Calc.Tests.MathTests", "Later"): "skipped",
            ("Calc.Tests.SlowTests", "Hangs"): "error"})
        bad = cases[("Calc.Tests.MathTests", "Divides(a: 4, b: 0)")]
        self.assertEqual(bad.duration, 1.25)
        self.assertIn("Expected: 2", bad.message)
        self.assertIn("MathTests.cs:line 21", bad.message)
        self.assertEqual(cases[("Calc.Tests.SlowTests", "Hangs")].message, "natija: Timeout")

    def test_not_trx(self):
        p = self.tmp / "x.trx"
        p.write_text("<testsuite/>")
        with self.assertRaises(dotnet.TrxError):
            dotnet.parse_trx(p)


class RuffParserTest(TmpHome):
    def test_findings(self):
        f = pyt.parse_ruff((FIXTURES / "ruff_json.txt").read_text(encoding="utf-8"), Path("/work/api"))
        self.assertEqual(f, [("error", "F401", "app/main.py:1", "`os` imported but unused"),
                             ("error", "syntax", "app/bad.py:3", "SyntaxError: Expected an expression")])
        self.assertEqual(pyt.parse_ruff("[]\n", self.tmp), [])
        self.assertIsNone(pyt.parse_ruff("ruff: command not found\n", self.tmp))


class DetectBTest(TmpHome):
    def mk(self, name, files):
        r = self.tmp / name
        for rel, text in files.items():
            (r / rel).parent.mkdir(parents=True, exist_ok=True)
            (r / rel).write_text(text)
        return r

    def test_rust(self):
        d = detect.detect(self.mk("rs", {"Cargo.toml": "[package]\nname = \"calc\"\n"}))
        self.assertEqual(d["stack"], "rust")
        self.assertEqual(d["kinds"]["be.unit"], {"cmd": ["cargo", "test", "--no-fail-fast"], "parser": "cargo"})
        self.assertEqual(d["kinds"]["be.static"]["parser"], "clippy")
        self.assertTrue(any("Cargo.lock" in n for n in d["notes"]))

    def test_dotnet(self):
        d = detect.detect(self.mk("net", {"Calc.sln": "", "Calc.Tests/Calc.Tests.csproj": "<Project/>"}))
        self.assertEqual(d["stack"], "dotnet")
        self.assertEqual(d["kinds"]["be.unit"]["reports"], ["**/TestResults/*.trx"])
        self.assertEqual(d["kinds"]["be.unit"]["parser"], "trx")

    def test_swift(self):
        d = detect.detect(self.mk("sw", {"Package.swift": "// swift-tools-version:5.9\n"}))
        self.assertEqual(d["stack"], "swift")
        self.assertEqual(d["kinds"]["be.unit"]["parser"], "swift")
        self.assertIn("--xunit-output", d["kinds"]["be.unit"]["cmd"])

    def test_python_ruff(self):
        r = self.mk("py", {"pyproject.toml": "[project]\nname='x'\n[tool.ruff]\nline-length = 100\n",
                           "tests/test_a.py": ""})
        d = detect.detect(r)
        self.assertEqual(d["kinds"]["be.static"]["cmd"], ["ruff", "check", "--output-format=json", "--no-cache", "."])
        (r / ".venv" / "bin").mkdir(parents=True)
        (r / ".venv" / "bin" / "ruff").write_text("")
        self.assertEqual(detect.detect(r)["kinds"]["be.static"]["cmd"][0], str((r / ".venv" / "bin" / "ruff").resolve()))
        d = detect.detect(self.mk("py2", {"pyproject.toml": "[project]\nname='x'\n", "tests/test_a.py": ""}))
        self.assertNotIn("be.static", d["kinds"])

    def test_monorepo_finds_new_stacks(self):
        root = self.tmp / "mono"
        self.mk("mono", {"engine/Cargo.toml": "[package]\n", "api/Api.csproj": "<Project/>",
                         "ios/Kit/Package.swift": "// swift\n"})
        self.assertEqual({rel: d["stack"] for rel, d in detect.projects(root)},
                         {"engine": "rust", "api": "dotnet", "ios/Kit": "swift"})


class SwiftEnrichTest(TmpHome):
    def test_message_from_log(self):
        from sinovchi.drivers import swift
        from sinovchi.results import Case
        cases = [Case(name="testWrong", classname="KitTests.KitTests", status="failed", message="failure"),
                 Case(name="testOk", classname="KitTests.KitTests", status="passed")]
        log = ("/w/Kit/Tests/KitTests/KitTests.swift:5: error: -[KitTests.KitTests testWrong] : "
               'XCTAssertEqual failed: ("2") is not equal to ("3")\n')
        swift.enrich(cases, log, Path("/w/Kit"))
        self.assertEqual(cases[0].message, 'Tests/KitTests/KitTests.swift:5: XCTAssertEqual failed: ("2") is not equal to ("3")')
        self.assertEqual(cases[1].message, "")


class RunBTest(TmpHome):
    def test_cargo_clippy_ruff_trx_run(self):
        py = sys.executable
        repo = git_repo(self.tmp / "r", ignore=("TestResults/",))
        cfg = config.parse({"project": {"name": "demo"}, "repos": {"r": {"path": str(repo)}}, "kinds": {
            "be.unit": {"repo": "r", "cmd": [py, TOOL, "--print", str(FIXTURES / "cargo_test.txt"), "--exit", "101"],
                        "parser": "cargo"},
            "be.static": {"repo": "r", "cmd": [py, TOOL, "--print", str(FIXTURES / "clippy.jsonl"), "--exit", "101"],
                          "parser": "clippy"},
            "be.static:py": {"repo": "r", "cmd": [py, TOOL, "--print", str(FIXTURES / "ruff_json.txt"), "--exit", "1"],
                             "parser": "ruff"},
            "be.unit:net": {"repo": "r", "cmd": [py, "-c", "import shutil,sys,os; os.makedirs('TestResults', exist_ok=True);"
                                                 f"shutil.copy({str(FIXTURES / 'dotnet.trx')!r}, 'TestResults/a.trx')"],
                            "reports": ["**/TestResults/*.trx"], "parser": "trx"}}})
        _, run_dir, data = runner.run(cfg)
        statuses = sorted((s["kind"], s["status"], len(s["cases"])) for s in data["suites"] if s["kind"] != "regression")
        self.assertEqual(statuses, [("be.static", "failed", 1), ("be.static", "failed", 2),
                                    ("be.unit", "failed", 4), ("be.unit", "failed", 7)])
        trx = next(s for s in data["suites"] if s["kind"] == "be.unit" and len(s["cases"]) == 4)
        self.assertTrue(trx["reports"] and (run_dir / trx["reports"][0]).is_file())


@unittest.skipUnless(shutil.which("swift"), "swift o'rnatilmagan")
class SwiftRealTest(TmpHome):
    """Haqiqiy SwiftPM paketi: detect → run → JUnit, repo'da iz yo'q (.build/ — .gitignore'da)."""

    def test_real_swift_package(self):
        repo = git_repo(self.tmp / "Kit", ignore=(".build/",))
        (repo / "Package.swift").write_text(
            "// swift-tools-version:5.9\nimport PackageDescription\n"
            "let package = Package(name: \"Kit\", targets: [.target(name: \"Kit\"), "
            ".testTarget(name: \"KitTests\", dependencies: [\"Kit\"])])\n")
        (repo / "Sources" / "Kit").mkdir(parents=True)
        (repo / "Sources" / "Kit" / "Kit.swift").write_text("public func plus(_ a: Int, _ b: Int) -> Int { a + b }\n")
        (repo / "Tests" / "KitTests").mkdir(parents=True)
        (repo / "Tests" / "KitTests" / "KitTests.swift").write_text(
            "import XCTest\n@testable import Kit\nfinal class KitTests: XCTestCase {\n"
            "  func testAdd() { XCTAssertEqual(plus(1, 2), 3) }\n"
            "  func testWrong() { XCTAssertEqual(plus(1, 1), 3) }\n}\n")  # «add» — XCTestCase.add() bilan to'qnashadi
        d = detect.detect(repo)
        k = d["kinds"]["be.unit"]
        cfg = config.parse({"project": {"name": "kit"}, "repos": {"kit": {"path": str(repo), "stack": "swift"}},
                            "kinds": {"be.unit": {"repo": "kit", **k, "timeout": 900}}})
        _, _, data = runner.run(cfg)
        s = data["suites"][0]
        self.assertEqual(s["status"], "failed", s.get("message"))
        st = {c["name"]: c["status"] for c in s["cases"]}
        self.assertEqual((st.get("testAdd"), st.get("testWrong")), ("passed", "failed"))
        wrong = next(c for c in s["cases"] if c["name"] == "testWrong")
        self.assertIn("Tests/KitTests/KitTests.swift:5: XCTAssertEqual failed", wrong["message"])
        self.assertEqual(s["repo_changes"], [])
