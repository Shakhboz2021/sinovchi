"""0016: Xcode loyihasini aniqlash, simulyator tanlash, xcodebuild logi."""
import json
import plistlib
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from helpers import TmpHome

from sinovchi import config, detect, lang, run
from sinovchi.drivers import xcode

LOG = """Test Suite 'FeeTests' started at 2026-12-24 14:46:19.281.
Test Case '-[MiniTests.FeeTests testBad]' started.
/r/MiniTests/T.swift:6: error: -[MiniTests.FeeTests testBad] : XCTAssertEqual failed: ("2") is not equal to ("3") - narx
Test Case '-[MiniTests.FeeTests testBad]' failed (0.499 seconds).
Test Case '-[MiniTests.FeeTests testOk]' started.
Test Case '-[MiniTests.FeeTests testOk]' passed (0.001 seconds).
Test Case '-[MiniTests.FeeTests testSkip]' started.
Test Case '-[MiniTests.FeeTests testSkip]' skipped (0.002 seconds).
◇ Test yangiUsul() started.
✔ Test yangiUsul() passed after 0.001 seconds.
◇ Test "nomli test" started.
✘ Test "nomli test" recorded an issue at T.swift:10:36: Expectation failed: fee(200) == 1
✘ Test "nomli test" failed after 0.007 seconds with 1 issue.
✘ Test run with 2 tests in 0 suites failed after 0.016 seconds with 1 issue.
"""
SCHEME = '<Scheme><TestAction><Testables><TestableReference skipped = "{0}"></TestableReference></Testables></TestAction></Scheme>'


def pbx(sdk="iphoneos", tests=True):
    objs = {"A": {"isa": "PBXNativeTarget", "name": "Mini", "productType": "com.apple.product-type.application"},
            "C": {"isa": "XCBuildConfiguration", "buildSettings": {"SDKROOT": sdk}}}
    if tests:
        objs["B"] = {"isa": "PBXNativeTarget", "name": "MiniTests", "productType": "com.apple.product-type.bundle.unit-test"}
    return plistlib.dumps({"objects": objs})


@unittest.skipUnless(sys.platform == "darwin", "plutil faqat macOS'da")
class DetectTest(TmpHome):
    def make(self, data, scheme=None):
        p = self.tmp / "app" / "Mini.xcodeproj"
        (p / "xcshareddata" / "xcschemes").mkdir(parents=True)
        (p / "project.pbxproj").write_bytes(data)
        if scheme:
            (p / "xcshareddata" / "xcschemes" / "Mini Dev.xcscheme").write_text(scheme)
        return detect.detect(self.tmp / "app")

    def test_target_name_without_scheme(self):
        d = self.make(pbx())
        cmd = d["kinds"]["mob.unit"]["cmd"]
        self.assertEqual(d["stacks"], ["xcode"])
        self.assertEqual(cmd[cmd.index("-scheme") + 1], "Mini")
        self.assertIn("id={simulator}", cmd)
        self.assertNotIn("CODE_SIGNING_ALLOWED=NO", cmd)
        self.assertEqual(xcode.project(self.tmp / "app" / "Mini.xcodeproj"), {"tests": True, "apps": ["Mini"], "ui": [], "ios": True, "mac": False})

    def test_shared_scheme_and_mac(self):
        cmd = self.make(pbx("macosx"), SCHEME.format("NO"))["kinds"]["mob.unit"]["cmd"]
        self.assertEqual(cmd[cmd.index("-scheme") + 1], "Mini Dev")
        self.assertIn("platform=macOS", cmd)
        self.assertIn("CODE_SIGNING_ALLOWED=NO", cmd)

    def test_ui_tests_are_skipped(self):
        objs = plistlib.loads(pbx())["objects"]
        objs["U"] = {"isa": "PBXNativeTarget", "name": "MiniUITests", "productType": "com.apple.product-type.bundle.ui-testing"}
        d = self.make(plistlib.dumps({"objects": objs}))
        self.assertIn("-skip-testing:MiniUITests", d["kinds"]["mob.unit"]["cmd"])
        self.assertTrue(any("MiniUITests" in n for n in d["notes"]))

    def test_no_tests(self):
        d = self.make(pbx(tests=False), SCHEME.format("YES"))
        self.assertNotIn("mob.unit", d["kinds"])
        self.assertTrue(any("sxema topilmadi" in n for n in d["notes"]))


class PackageTest(TmpHome):
    def cmd(self, text, resolved=False):
        d = self.tmp / "p"
        d.mkdir(exist_ok=True)
        (d / "Package.swift").write_text(text)
        if resolved:
            (d / "Package.resolved").write_text("{}")
        return next(iter(detect.detect(d)["kinds"].items()))

    def test_ios_only_package_uses_simulator(self):
        one = 'let package = Package(\n name: "Kit", platforms: [\n .iOS(.v17)\n], products: [.library(name: "Kit", targets: ["Kit"])%s])'
        kind, k = self.cmd(one % "")
        self.assertEqual(kind, "mob.unit")
        self.assertEqual((k["parser"], k["cmd"][k["cmd"].index("-scheme") + 1]), ("xcodebuild", "Kit"))
        self.assertIn("id={simulator}", k["cmd"])
        self.assertNotIn("-onlyUsePackageVersionsFromResolvedFile", k["cmd"])
        _, k = self.cmd(one % ', .library(name: "B", targets: ["B"])', resolved=True)
        self.assertEqual(k["cmd"][k["cmd"].index("-scheme") + 1], "Kit-Package")
        self.assertIn("-onlyUsePackageVersionsFromResolvedFile", k["cmd"])

    def test_mac_package_stays_on_swift_test(self):
        for p in ("platforms: [.iOS(.v17), .macOS(.v14)],", "", "// platforms: [.iOS(.v17)],\n"):
            self.assertEqual(self.cmd(f'let package = Package(name: "Kit", {p} products: [])')[1]["cmd"][:2], ["swift", "test"], p)

    def test_ios_package_has_no_backend_gap(self):
        c = {"project": {"name": "p"}, "repos": {"r": {"path": str(self.tmp), "stack": "swift"}}}
        for kind, gap in (("mob.unit", []), ("src.secrets", ["be.unit"])):
            cfg = config.parse({**c, "kinds": {kind: {"repo": "r", "cmd": ["x"], "parser": "exit"}}})
            self.assertEqual(run.gaps(cfg), gap)

    def test_build_error_is_explained_as_build(self):
        self.assertEqual(lang.topic("mob.unit", "yig'ilmadi: T/A.swift:10"), "build")
        for code, word in (("uz", "Build bo'lmadi"), ("ru", "не собрался"), ("en", "did not build")):
            self.assertIn(word, lang.explain("build", code)[0])


class QueueTest(TmpHome):
    def test_one_at_a_time_and_closed_after(self):
        log, busy = [], []

        def fake(cfg, k, *a):
            busy.append(1)
            log.append((k.cmd[0], len(busy)))
            time.sleep(0.05)
            busy.pop()
            if k.cmd[1] == "yiqil":
                raise RuntimeError
        cfg = mock.Mock(repos={"r": mock.Mock(path=self.tmp)})
        kinds = [config.KindConf(id=n, kind="mob.unit", repo="r", cmd=["id={simulator}", n]) for n in ("a", "b", "yiqil")]
        with mock.patch.object(run, "_run_kind", fake), mock.patch.object(xcode, "simulator", return_value=("U1", "")), \
                mock.patch.object(xcode, "close") as close, ThreadPoolExecutor(3) as ex:
            done = [ex.submit(run.run_kind, cfg, k, self.tmp) for k in kinds]
            errors = [f.exception() for f in done]
        self.assertEqual(log, [("id=U1", 1)] * 3)
        self.assertEqual(sum(e is not None for e in errors), 1)
        self.assertEqual(close.call_args_list, [mock.call("U1")] * 3)
        with mock.patch.object(xcode, "simulator", return_value=("", "band")), mock.patch.object(xcode, "close") as close:
            s = run.run_kind(cfg, kinds[0], self.tmp)
        self.assertEqual((s.status, s.message, close.called), ("error", "band", False))


class SimulatorTest(unittest.TestCase):
    def pick(self, states):
        dev = {"com.apple.CoreSimulator.SimRuntime.iOS-26-0": [{"name": "iPhone 16", "udid": "ESKI", "state": "Shutdown"}] if "eski" in states else [],
               "com.apple.CoreSimulator.SimRuntime.iOS-27-2": [{"name": f"iPhone {i}", "udid": f"U{i}", "state": s} for i, s in enumerate(states) if s != "eski"]}
        with mock.patch.object(xcode.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps({"devices": dev}).encode(), b"")):
            return xcode.simulator()

    def test_open_simulator_is_never_used(self):
        self.assertEqual(self.pick(["Booted", "Shutdown", "eski"]), ("U1", ""))
        self.assertEqual(self.pick(["Booted", "eski"]), ("ESKI", ""))
        udid, why = self.pick(["Booted", "Booted"])
        self.assertEqual(udid, "")
        self.assertIn("band", why)


class LogTest(unittest.TestCase):
    def test_both_frameworks(self):
        got = {c.name: c for c in xcode.parse_log(LOG, Path("/r"))}
        self.assertEqual({n: c.status for n, c in got.items()},
                         {"testBad": "failed", "testOk": "passed", "testSkip": "skipped", "yangiUsul()": "passed", "nomli test": "failed"})
        self.assertEqual(got["testBad"].duration, 0.499)
        self.assertIn("MiniTests/T.swift:6: XCTAssertEqual failed", got["testBad"].message)
        self.assertIn("T.swift:10: Expectation failed", got["nomli test"].message)

    def test_every_swift_test_is_counted(self):
        """Haqiqiy loyihada 149 testdan 143 tasi o'qilgan edi."""
        log = ('✔ Test "bo\'sh (getKey → "")" passed after 0.039 seconds.\n'
               "\u200b✔ Test map(outcome:expected:) with 3 test cases passed after 0.004 seconds.\n"
               "✘ Test render() recorded an issue at A.swift:4:1: Expectation failed: 1 == 2\n"
               "✘ Test render() failed after 0.1 seconds with 1 issue.\n"
               "✔ Test render() passed after 0.1 seconds.\n"
               '✘ Test "a "b" c" recorded an issue with 1 argument x → 5 at B.swift:9:1: Expectation failed: x\n'
               '✘ Test "a "b" c" failed after 0.1 seconds with 1 issue.\n'
               "✘ Test run with {} tests in 2 suites failed after 1.0 seconds with 2 issues.\n")
        got = {c.name: c for c in xcode.parse_log(log.format(5), Path("/r"))}
        self.assertEqual({n: c.status for n, c in got.items()}, {'bo\'sh (getKey → "")': "passed", "map(outcome:expected:)": "passed",
                                                               "render()": "failed", "render() (2)": "passed", 'a "b" c': "failed"})
        self.assertIn("A.swift:4", got["render()"].message)
        self.assertIn("B.swift:9", got['a "b" c'].message)
        lost = xcode.parse_log(log.format(7), Path("/r"))[-1]
        self.assertEqual((lost.classname, lost.name), (xcode.ENV, "Xcode 7 ta test yurdi deydi, logdan 5 tasi o'qildi"))
        late = xcode.parse_log("✔ Test r() passed after 0.1 seconds.\n✘ Test r() recorded an issue at A.swift:4:1: xato\n✘ Test r() failed after 0.1 seconds.\n", Path("/r"))
        self.assertEqual([(c.name, c.status, c.message) for c in late], [("r()", "passed", ""), ("r() (2)", "failed", "A.swift:4: xato")])

        two = "✘ Test r() recorded an issue at {0}.swift:4:1: xato\n✘ Test r() failed after 0.1 seconds.\n"
        self.assertEqual([c.message for c in xcode.parse_log(two.format("A") + two.format("B"), Path("/r"))], ["A.swift:4: xato", "B.swift:4: xato"])

    def test_crash_and_broken_build(self):
        got = xcode.parse_log("Test Case '-[A.B testX]' started.\nRestarting after unexpected exit\n", Path("/r"))
        self.assertEqual([(c.name, c.status) for c in got], [("testX", "error")])
        got = xcode.parse_log("/r/A.swift:3:5: error: cannot find 'x' in scope\n** TEST FAILED **\n", Path("/r"))
        self.assertEqual([(c.name, c.status) for c in got], [("yig'ilmadi: A.swift:3", "failed")])
        self.assertIn("cannot find", got[0].message)
        got = xcode.parse_log("xcodebuild: error: noma'lum sabab\n", Path("/r"))
        self.assertEqual([(c.name, c.status) for c in got], [("yig'ish", "error")])


class TroubleTest(TmpHome):
    METAL = "error: error: cannot execute tool 'metal' due to missing Metal Toolchain; use: xcodebuild -downloadComponent MetalToolchain"
    CLONE = "  Failed to clone repository https://git.example.invalid/a/kit:"

    def attempt(self, *lines):
        code = "import sys; print(sys.argv[1]); sys.exit(65)"
        cfg = mock.Mock(repos={"r": mock.Mock(path=self.tmp)})
        k = config.KindConf(id="mob.unit", repo="r", parser="xcodebuild", cmd=[sys.executable, "-c", code, "\n".join(lines)])
        return run._attempt(cfg, k, self.tmp, {})

    def test_computer_setup_is_not_a_failed_test(self):
        s = self.attempt(self.METAL, self.CLONE, self.CLONE)
        self.assertEqual((s.status, s.cases), ("error", []))
        self.assertIn("-downloadComponent MetalToolchain", s.message)
        self.assertTrue(s.message.startswith("Xcode'ning"), s.message)
        self.assertEqual(s.message.count("https://git.example.invalid/a/kit — login"), 1)

    def test_code_error_is_named_next_to_setup(self):
        s = self.attempt(self.METAL, f"{self.tmp}/T/A.swift:10:63: error: extra argument 'columns' in call", "|   `- error: extra argument 'columns' in call")
        self.assertEqual((s.status, [(c.name, c.status) for c in s.cases]), ("failed", [("yig'ilmadi: T/A.swift:10", "failed")]))
        self.assertIn("Metal", s.message)


if __name__ == "__main__":
    unittest.main()
