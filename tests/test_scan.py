"""Push oldidan izlar skaneri: `scripts/scan.py`."""
import io
import runpy
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from helpers import TmpHome, git_repo

SCAN = Path(__file__).resolve().parent.parent / "scripts" / "scan.py"
LEAK = "pass" + "word: juda" + "maxfiy1"
TRACE = "Generated " + "by x"


class ScanTest(TmpHome):
    def go(self, r):
        out = io.StringIO()                              # shu jarayonda: qamrov o'lchovi ham ko'radi
        with mock.patch.object(sys, "argv", [str(SCAN), str(r)]), redirect_stdout(out), self.assertRaises(SystemExit) as e:
            runpy.run_path(str(SCAN), run_name="__main__")
        return e.exception.code, out.getvalue()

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

    def test_names_only_in_the_connect_list(self):
        r, name = git_repo(self.tmp / "r"), "Copi" + "lot"
        (r / "sinovchi").mkdir()
        f = r / "sinovchi" / "assistants.toml"
        f.write_text(f'name = "{name}"\n')
        self.assertEqual(self.go(r)[0], 0)
        f.write_text("generated " + "by x\n")
        self.assertEqual(self.go(r)[0], 1)
        f.rename(r / "assistants.toml")
        (r / "assistants.toml").write_text(f'name = "{name}"\n')
        self.assertEqual(self.go(r)[0], 1)

    def test_marked_test_values_are_allowed(self):
        r = git_repo(self.tmp / "r")
        (r / "tests").mkdir()
        (r / "tests" / "t.py").write_text(f"# sintetik\n# {LEAK}\n")
        self.assertEqual(self.go(r)[0], 0)
        (r / "t.py").write_text(f"# sintetik\n# {LEAK}\n")
        self.assertEqual(self.go(r)[0], 1)


class ProjectDataTest(TmpHome):
    """Tekshirilgan loyiha ma'lumoti repo'ga tushmaydi: nomlar sozlamadan olinadi."""

    def setUp(self):
        super().setUp()
        self.go = lambda r: ScanTest.go(self, r)
        d = self.tmp / "config" / "projects"
        d.mkdir(parents=True)
        (d / "acme-shop.toml").write_text('[project]\nname = "acme-shop"\n[repos."ZQX-Features"]\npath = "/x/Globex/shop/Features"\n')
        self.r = git_repo(self.tmp / "r")
        (d / "own.toml").write_text(f'[project]\nname = "ozimniki"\n[repos.r]\npath = "{self.r}"\n')

    def commit(self, msg):
        for a in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t", "commit", "-q", "--allow-empty", "-m", msg]):
            subprocess.run(["git", "-C", str(self.r), *a], check=True)

    def test_names_of_checked_projects_are_found(self):
        (self.r / "a.py").write_text("x = 'Acme Shop'\n# ZQX\n# globex\n# ozimniki, features, zqxa\n")
        code, out = self.go(self.r)
        self.assertEqual(code, 1)
        self.assertEqual([n for n in range(1, 5) if f"a.py:{n}: tekshirilgan loyiha nomi" in out], [1, 2, 3])

    def test_name_left_in_an_unpushed_commit(self):
        f = self.r / "a.py"
        f.write_text("acme-shop\n")
        self.commit("bir")
        f.write_text("toza\n")
        self.commit("ikki")
        code, out = self.go(self.r)
        self.assertEqual((code, out.count("yuborilmagan commit"), "a.py:" in out), (1, 1, False))      # o'chirgan commit aybdor emas

    def test_file_name_and_message(self):
        (self.r / "globex.txt").write_text("")
        self.commit("acme_shop uchun")
        out = self.go(self.r)[1]
        self.assertIn("globex.txt: fayl nomida", out)
        self.assertIn("(acme_shop)", out)

    def test_push_is_stopped(self):
        remote = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
        hook = self.r / ".git" / "hooks" / "pre-push"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{SCAN}" "{self.r}"\n')
        hook.chmod(0o755)
        push = ["git", "-C", str(self.r), "push", "-q", str(remote), "HEAD:refs/heads/main"]
        (self.r / "a.py").write_text("acme-shop\n")
        self.commit("x")
        self.assertNotEqual(subprocess.run(push, capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run(["git", "-C", str(remote), "branch"], capture_output=True, text=True).stdout, "")


if __name__ == "__main__":
    unittest.main()