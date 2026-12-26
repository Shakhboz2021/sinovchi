"""0022: har commit toza nusxada, ota commit bilan. Haqiqiy git repo va haqiqiy unittest."""
import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT, TmpHome
from sinovchi import cli, commits, config, dismiss, paths, results
from sinovchi import run as runner

WHO = {f"GIT_{a}_{b}": v for a in ("AUTHOR", "COMMITTER") for b, v in (("NAME", "t"), ("EMAIL", "t" + "@example.invalid"))}
CART = "def total(items):\n    return sum(p * n for p, n in items)\n"
TEST = "import unittest\nfrom shop import cart\n\n\nclass Cart(unittest.TestCase):\n    def test_total(self):\n        self.assertEqual(6, cart.total([(2, 3)]))\n"


class Repo(TmpHome):
    def setUp(self):
        super().setUp()
        self.app = self.tmp / "app"
        self.app.mkdir()
        self.git("init", "-q", "-b", "main")
        self.first = self.commit("start", {".gitignore": ".env\n__pycache__/\n", "shop/__init__.py": "", "shop/cart.py": CART, "tests/__init__.py": "", "tests/test_cart.py": TEST})
        self.configure()

    def configure(self, cmd=(sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-v"), extra=""):
        f = paths.project_config("shop")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f'[project]\nname = "shop"\n[repos.app]\npath = {json.dumps(str(self.app))}\nstack = "python"\n[kinds."be.unit"]\nrepo = "app"\n'
                     f'cmd = {json.dumps(list(cmd))}\nparser = "unittest"\n{extra}', encoding="utf-8")
        self.cfg = config.load(f)

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.app), *a], check=True, capture_output=True, text=True, env={**os.environ, **WHO}).stdout.strip()

    def commit(self, msg, files=None, drop=()):
        for r, t in (files or {}).items():
            (self.app / r).parent.mkdir(parents=True, exist_ok=True)
            (self.app / r).write_text(t, encoding="utf-8")
        for r in drop:
            (self.app / r).unlink()
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", msg)
        return self.git("rev-parse", "HEAD")

    def check(self, ref="HEAD", **k):
        return commits.check(self.cfg, ref, **k)

    def left(self):
        return [p.name for p in (paths.data_dir() / "commits").glob("*.work-*")]


class CommitTest(Repo):
    def test_ac1_only_the_commit_is_checked(self):
        self.commit("break", {"shop/cart.py": CART.replace("p * n", "p")})
        (self.app / "shop/cart.py").write_text(CART, encoding="utf-8")          # tuzatilgan, lekin saqlanmagan
        (self.app / "yangi.txt").write_text("x", encoding="utf-8")
        self.git("add", "yangi.txt")
        state = lambda: (self.git("status", "--porcelain"), (self.app / ".git/index").read_bytes(), self.git("for-each-ref"), sorted(p.name for p in (self.app / ".git").iterdir()))  # noqa: E731
        before = state()
        self.assertEqual(self.check()["verdict"], "buzdi")
        self.assertEqual(state(), before)
        self.assertFalse((self.app / ".sinovchi").exists())
        self.assertEqual(self.left(), [])

    def test_ac1_absolute_path_in_command_points_to_the_copy(self):
        self.configure((sys.executable, "-B", "-m", "unittest", "discover", "-s", str(self.app / "tests"), "-t", str(self.app), "-v"))
        self.commit("break", {"shop/cart.py": CART.replace("p * n", "p")})
        (self.app / "shop/cart.py").write_text(CART, encoding="utf-8")
        self.assertEqual(self.check()["verdict"], "buzdi")

    def test_ac2_ac4_broken_commit(self):
        sha = self.commit("simplify", {"shop/cart.py": CART.replace("p * n", "p")})
        e = self.check()
        self.assertEqual((e["verdict"], e["sha"], e["parent"], e["subject"]), ("buzdi", sha, self.first, "simplify"))
        self.assertEqual(len(e["new"]), 1)
        self.assertIn("test_total", e["new"][0])
        self.assertEqual(e["messages"][e["new"][0]], "«6» va «2» teng chiqishi kerak edi")
        d = results.read(paths.runs_dir("shop@commit") / e["run"] / "results.json")
        self.assertEqual(d["commit"], {"sha": sha, "parent": self.first, "subject": "simplify"})
        self.assertEqual(results.read(paths.runs_dir("shop@commit") / d["regression"]["baseline"] / "results.json")["commit"]["sha"], self.first)
        self.assertFalse(paths.runs_dir("shop").exists())                       # oddiy run'lar tarixiga aralashmaydi

    def test_ac3_old_failure_is_not_blamed_and_fix_is_seen(self):
        self.commit("break", {"shop/cart.py": CART.replace("p * n", "p")})
        self.commit("other", {"shop/cart.py": CART.replace("p * n", "p") + "\n\ndef empty():\n    return []\n"})
        e = self.check()
        self.assertEqual((e["verdict"], e["new"], len(e["still"])), ("buzmadi", [], 1))
        self.commit("fix", {"shop/cart.py": CART})
        e = self.check()
        self.assertEqual((e["verdict"], len(e["fixed"]), e["still"]), ("buzmadi", 1, []))

    def test_ac4_parent_is_reused_and_root_has_no_base(self):
        self.commit("a", {"shop/cart.py": CART + "\n"})
        self.commit("b", {"shop/cart.py": CART + "\n# b\n"})
        seen = []
        self.check("HEAD~1", progress=seen.append)
        self.assertTrue(any("ota commit" in x for x in seen))
        seen.clear()
        self.check("HEAD", progress=seen.append)
        self.assertFalse(any("ota commit" in x for x in seen))
        self.assertEqual([x["subject"] for x in commits.history(self.cfg)], ["b", "a"])      # asos uchun yurgan «start» ro'yxatda yo'q
        e = self.check(self.first)
        self.assertEqual(e["verdict"], "tekshirilmagan")
        self.assertIn("solishtirish asosi yo'q", e["why"][0])

    def test_ac4_base_is_the_parent_not_the_last_run(self):
        a = self.commit("a", {"shop/cart.py": CART + "\n"})
        self.commit("b", {"README.md": "x\n"})
        base = self.check(a)["run"]
        self.check(a, force=True)                                               # a ning yangi run'i asos bo'ladi
        base, old = commits.ledger(paths.data_dir() / "commits" / "shop.app.json")["commits"][a]["run"], base
        self.assertNotEqual(base, old)
        self.check(self.first)                                                  # oradagi boshqa commit
        e = self.check()
        self.assertEqual(results.read(paths.runs_dir("shop@commit") / e["run"] / "results.json")["regression"]["baseline"], base)

    def test_ac4_other_settings_need_a_new_base(self):
        self.commit("a", {"shop/cart.py": CART + "\n"})
        self.check()
        self.configure(extra='[kinds."src.formats"]\nrepo = ""\ndriver = "formats"\n[kinds."src.secrets"]\nrepo = ""\ndriver = "secrets"\nenabled = false\n')
        seen = []
        e = self.check(progress=seen.append)
        self.assertTrue(any("ota commit" in x for x in seen))
        self.assertFalse(any("src.secrets" in x for x in seen))                 # o'chirilgan tur bu yerda ham yurmaydi
        self.assertEqual(e["verdict"], "buzmadi")

    def test_ac5_code_without_tests(self):
        self.commit("pay", {"shop/pay.py": "def pay():\n    return 1\n"})
        e = self.check()
        self.assertEqual(e["verdict"], "tekshirilmagan")
        self.assertEqual(e["why"], ["o'zgargan kodga bog'langan test importlardan topilmadi: shop/pay.py"])
        self.commit("docs", {"README.md": "x\n"})
        self.assertEqual(self.check()["verdict"], "buzmadi")
        self.commit("go", {"main.go": "package main\n"})
        self.assertIn("bilib bo'lmaydi: main.go", self.check()["why"][0])

    def test_ac5_unfinished_run(self):
        self.commit("a", {"shop/cart.py": CART + "\n"})
        self.configure(("yoq-buyruq",))
        e = self.check()
        self.assertEqual(e["verdict"], "tekshirilmagan")
        self.assertTrue(any("yoq-buyruq" in w for w in e["why"]), e["why"])
        self.assertTrue(any("birorta testi yurmadi" in w for w in e["why"]))
        self.configure((sys.executable, "-c", "import time; time.sleep(60)"), "timeout = 1\n")
        self.assertTrue(any("vaqt tugadi" in w for w in self.check()["why"]))

    def test_ac6_removed_and_skipped_tests(self):
        two = TEST + "\n    def test_empty(self):\n        self.assertEqual(0, cart.total([]))\n"
        self.commit("two", {"tests/test_cart.py": two})
        self.commit("less", {"tests/test_cart.py": TEST.replace("    def test_total", "    @unittest.skip('keyin')\n    def test_total")})
        e = self.check()
        self.assertEqual((len(e["removed"]), len(e["stopped"])), (1, 1))
        self.assertIn("test_empty", e["removed"][0])
        self.assertIn("test_total", e["stopped"][0])
        self.assertEqual(e["verdict"], "tekshirilmagan")                        # birorta test natija bermadi

    def test_ac7_flaky_is_not_broken(self):
        mark = self.tmp / "bir-marta"
        shaky = TEST + f"\n    def test_shaky(self):\n        import pathlib\n        p = pathlib.Path({str(mark)!r})\n        old = p.exists()\n        p.touch()\n        self.assertTrue(old)\n"
        self.commit("shaky", {"tests/test_cart.py": shaky})
        e = self.check()
        self.assertEqual((e["verdict"], e["new"], len(e["flaky"])), ("buzmadi", [], 1))

    def test_ac10_verdict_outlives_the_run(self):
        self.commit("break", {"shop/cart.py": CART.replace("p * n", "p")})
        self.check()
        runner.clean("shop@commit", 0)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["commits", "-p", "shop"]), 0)
        self.assertIn("buzdi", out.getvalue())
        self.commit("next", {"README.md": "x\n"})                              # asos run'i yo'q: qayta yuradi, eski hukm o'zgarmaydi
        self.assertEqual(len(self.check()["still"]), 1)
        self.assertEqual([x["verdict"] for x in commits.history(self.cfg) if x["subject"] == "break"], ["buzdi"])

    def test_ac11_missing_local_files(self):
        (self.app / ".env").write_text("KEY=maxfiy-qiymat\n", encoding="utf-8")
        self.commit("env", {"tests/test_env.py": "import unittest\n\n\nclass Env(unittest.TestCase):\n    def test_env(self):\n        open('.env').close()\n"})
        self.configure((sys.executable, "-c", "open('.env')"))
        e = self.check()
        self.assertEqual((e["verdict"], e["missing"]), ("tekshirilmagan", [".env"]))
        for f in paths.data_dir().rglob("*"):
            if f.is_file():
                self.assertNotIn(b"maxfiy-qiymat", f.read_bytes(), f)

    def test_dismissed_finding_stays_dismissed(self):
        self.assertEqual(dismiss.path("shop@commit"), dismiss.path("shop"))
        item = {"kind": "sec.sast", "repo": "_all", "classname": "", "name": "qoida @ app/shop/a.py", "at": "qoida @ app/shop/a.py:3", "message": "m", "reason": "ataylab", "when": ""}
        dismiss.save("shop", [item])

        def left(project, where):
            s = results.Suite(kind="sec.sast", repo="_all", cmd="", status="failed", cases=[results.Case(name=f"qoida @ {where}", status="failed", message="m")])
            dismiss.apply(project, [s])
            return s.status
        self.assertEqual(left("shop@commit", "shop/a.py:9"), "passed")          # bitta repo: nomda «app/» yo'q
        self.assertEqual(left("shop@commit", "app/shop/a.py:3"), "passed")
        self.assertEqual(left("shop@commit", "shop/b.py:3"), "failed")
        self.assertEqual(left("shop", "shop/a.py:3"), "failed")                 # oddiy run'da qoida o'zgarmagan

    def test_cli_codes_and_errors(self):
        self.commit("break", {"shop/cart.py": CART.replace("p * n", "p")})
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["commit", "-p", "shop", "-q"]), 1)
            self.assertEqual(cli.main(["commit", self.first, "-p", "shop", "-q"]), 3)
            self.assertEqual(cli.main(["commit", "yoq", "-p", "shop"]), 2)
            self.assertEqual(cli.main(["commit", "--again", "HEAD", "-p", "shop", "--json"]), 1)
        self.assertIn("buzildi: be.unit · app", out.getvalue())
        self.assertIn("commit topilmadi: yoq", err.getvalue())

    def test_two_git_repos_need_a_choice(self):
        other = self.tmp / "other"
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        self.configure(extra=f'[repos.other]\npath = {json.dumps(str(other))}\nstack = "other"\n')
        with self.assertRaisesRegex(commits.CommitError, "-r app, -r other"):
            self.check()
        self.commit("a", {"shop/cart.py": CART + "\n"})
        self.assertEqual(self.check(repo="app")["verdict"], "buzmadi")


class JudgeTest(unittest.TestCase):
    CMD = {("be.unit", "a")}

    def data(self, *cases, status="passed", kind="be.unit", message=""):
        return {"suites": [{"kind": kind, "repo": "a", "status": status, "message": message,
                            "cases": [{"name": n, "classname": "", "status": s, "message": ""} for n, s in cases]}]}

    def judge(self, cur, base, **k):
        return commits.judge(cur, base, self.CMD, **k)

    def test_parent_that_did_not_finish_blames_nobody(self):
        e = self.judge(self.data(("t", "failed"), status="failed"), self.data(status="error"))
        self.assertEqual((e["verdict"], e["new"]), ("tekshirilmagan", []))
        self.assertIn("kim buzgani", e["why"][0])

    def test_broken_wins_over_unchecked(self):
        e = self.judge(self.data(("t", "failed"), status="error"), self.data(("t", "passed")), loose=(["x.py"], []))
        self.assertEqual((e["verdict"], len(e["why"])), ("buzdi", 2))

    def test_new_vulnerability_without_package_change(self):
        cur, base = self.data(("t", "passed")), self.data(("t", "passed"))
        cur["suites"] += self.data(("GHSA-1 @ lock", "failed"), kind="sec.deps", status="failed")["suites"]
        base["suites"] += self.data(kind="sec.deps")["suites"]
        e = self.judge(cur, base, packages=False)
        self.assertEqual((e["verdict"], len(e["outside"])), ("buzmadi", 1))
        self.assertEqual(self.judge(cur, base, packages=True)["verdict"], "buzdi")

    def test_rerun_must_really_pass(self):
        cur, base = self.data(("t", "failed"), status="failed"), self.data(("t", "passed"))
        for second, want in ((self.data(("t", "passed")), "buzmadi"), (self.data(("t", "failed")), "buzdi"), (self.data(("t", "skipped")), "buzdi"), (self.data(), "buzdi")):
            self.assertEqual(self.judge(cur, base, again=second)["verdict"], want)


class WatchTest(Repo):
    def watch(self, rounds=1):
        got = []
        commits.watch(self.cfg, report=got.append, every=0, rounds=rounds)
        return [(e["subject"], e["verdict"]) for e in got]

    def test_ac8_every_commit_in_order(self):
        self.commit("a", {"shop/cart.py": CART + "\n"})
        self.assertEqual(self.watch(), [("a", "buzmadi")])                      # birinchi marta: faqat oxirgisi
        self.assertEqual(self.watch(), [])
        self.commit("b", {"shop/cart.py": CART.replace("p * n", "p")})
        self.commit("c", {"README.md": "x\n"})
        self.commit("d", {"shop/cart.py": CART})
        self.assertEqual(self.watch(), [("b", "buzdi"), ("c", "buzmadi"), ("d", "buzmadi")])

    def test_ac8_resumes_after_a_stop(self):
        self.watch()
        for n in "bcd":
            self.commit(n, {"shop/cart.py": CART + f"# {n}\n"})
        real, n = commits.check, []

        def stop(*a, **k):
            n.append(1)
            if len(n) == 2:
                raise KeyboardInterrupt
            return real(*a, **k)
        with mock.patch.object(commits, "check", stop), self.assertRaises(KeyboardInterrupt):
            self.watch()
        self.assertEqual([x for x, _ in self.watch()], ["c", "d"])

    def test_ac8_branches_and_rewritten_history(self):
        self.watch()
        self.git("checkout", "-q", "-b", "yon")
        self.assertEqual(self.watch(), [])                                      # yangi branch, yangi commit yo'q
        self.commit("yon1", {"README.md": "1\n"})
        self.assertEqual([x for x, _ in self.watch()], ["yon1"])
        self.git("commit", "-q", "--amend", "-m", "yon2")
        self.assertEqual([x for x, _ in self.watch()], ["yon2"])
        self.git("reset", "-q", "--hard", "HEAD~1")
        self.assertEqual(self.watch(), [])
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "qo'shildi", self.git("rev-parse", "yon@{1}"))
        self.assertEqual([x for x, _ in self.watch()], ["yon2", "qo'shildi"])

    def test_ac9_stop_leaves_nothing(self):
        pid = self.tmp / "pid"
        self.configure((sys.executable, "-c", f"import os, time; open({str(pid)!r}, 'w').write(str(os.getpid())); time.sleep(60)"))
        p = subprocess.Popen([sys.executable, "-B", str(ROOT / "bin/sinovchi"), "watch", "-p", "shop"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        end = time.time() + 30
        while not (pid.exists() and pid.read_text()) and time.time() < end:
            time.sleep(0.05)
        self.assertTrue(self.left())
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=20)
        self.assertEqual(p.returncode, 130)
        self.assertEqual(self.left(), [])
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid.read_text()), 0)

    def test_background_watch_does_not_pass_ignored_signals(self):
        code = "import signal, sys; sys.exit(signal.getsignal(signal.SIGINT) == signal.SIG_IGN)"
        self.configure((sys.executable, "-c", code))
        (self.tmp / "sh").write_text(f"trap '' INT\nexec {sys.executable} -B {ROOT / 'bin/sinovchi'} commit -p shop -q --json\n", encoding="utf-8")
        p = subprocess.run(["sh", str(self.tmp / "sh")], capture_output=True, text=True, timeout=60)
        self.assertIn("chiqish kodi 0", p.stdout)

    def test_ac9_copy_of_a_killed_check_is_removed(self):
        d = paths.data_dir() / "commits" / "shop.app.work-eski"
        d.mkdir(parents=True)
        self.check()
        self.assertFalse(d.exists())


if __name__ == "__main__":
    unittest.main()
