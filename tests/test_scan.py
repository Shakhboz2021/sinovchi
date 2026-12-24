"""Push oldidan izlar skaneri: `scripts/scan.py`."""
import subprocess
import sys
import unittest
from pathlib import Path

from helpers import TmpHome, git_repo

SCAN = Path(__file__).resolve().parent.parent / "scripts" / "scan.py"
LEAK = "pass" + "word: juda" + "maxfiy1"
TRACE = "Generated " + "by x"


class ScanTest(TmpHome):
    def go(self, r):
        p = subprocess.run([sys.executable, str(SCAN), str(r)], capture_output=True, text=True)
        return p.returncode, p.stdout

    def test_clean(self):
        r = git_repo(self.tmp / "r")
        self.assertEqual(self.go(r), (0, "izlar skaneri: 0 topilma\n"))

    def test_leak_and_trace(self):
        r = git_repo(self.tmp / "r")
        (r / "a.yml").write_text(f"x: 1\n{LEAK}\n{TRACE}\n")
        code, out = self.go(r)
        self.assertEqual(code, 1)
        self.assertIn("a.yml:2: shaxsiy", out)
        self.assertIn("a.yml:3: iz so'zi", out)
        self.assertNotIn(LEAK.split()[1], out)

    def test_trace_in_commit(self):
        r = git_repo(self.tmp / "r")
        subprocess.run(["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t", "commit", "-q", "--allow-empty", "-m", f"x\n\n{TRACE}"], check=True)
        code, out = self.go(r)
        self.assertEqual(code, 1)
        self.assertIn("commit ", out)

    def test_marked_test_values_are_allowed(self):
        r = git_repo(self.tmp / "r")
        (r / "tests").mkdir()
        (r / "tests" / "t.py").write_text(f"# sintetik\n# {LEAK}\n")
        self.assertEqual(self.go(r)[0], 0)
        (r / "t.py").write_text(f"# sintetik\n# {LEAK}\n")
        self.assertEqual(self.go(r)[0], 1)


if __name__ == "__main__":
    unittest.main()
