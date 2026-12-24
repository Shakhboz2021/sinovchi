"""0016: Xcode loyihasini aniqlash, simulyator tanlash, xcodebuild logi."""
import json
import plistlib
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from helpers import TmpHome

from sinovchi import detect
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
        self.assertEqual(xcode.project(self.tmp / "app" / "Mini.xcodeproj"), {"tests": True, "apps": ["Mini"], "ios": True, "mac": False})

    def test_shared_scheme_and_mac(self):
        cmd = self.make(pbx("macosx"), SCHEME.format("NO"))["kinds"]["mob.unit"]["cmd"]
        self.assertEqual(cmd[cmd.index("-scheme") + 1], "Mini Dev")
        self.assertIn("platform=macOS", cmd)
        self.assertIn("CODE_SIGNING_ALLOWED=NO", cmd)

    def test_no_tests(self):
        d = self.make(pbx(tests=False), SCHEME.format("YES"))
        self.assertNotIn("mob.unit", d["kinds"])
        self.assertTrue(any("sxema topilmadi" in n for n in d["notes"]))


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

    def test_crash_and_broken_build(self):
        got = xcode.parse_log("Test Case '-[A.B testX]' started.\nRestarting after unexpected exit\n", Path("/r"))
        self.assertEqual([(c.name, c.status) for c in got], [("testX", "error")])
        got = xcode.parse_log("/r/A.swift:3:5: error: cannot find 'x' in scope\n** TEST FAILED **\n", Path("/r"))
        self.assertEqual([(c.name, c.status) for c in got], [("yig'ish", "error")])
        self.assertIn("cannot find", got[0].message)


if __name__ == "__main__":
    unittest.main()
