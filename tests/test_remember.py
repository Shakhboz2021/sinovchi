import json
import os
import subprocess
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from helpers import TmpHome, git_repo
from sinovchi import config, paths, remember, study
from test_study import sh

MAIL = "t@" + "example.invalid"
ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": MAIL, "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": MAIL}


def commit(r, msg="x"):
    subprocess.run(["git", "-C", str(r), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(r), "commit", "-q", "-m", msg], check=True, env={**os.environ, **ENV})


class RememberTest(TmpHome):
    def setUp(self):
        super().setUp()
        self.r = git_repo(self.tmp / "shop")
        (self.r / "a.py").write_text("def f(x):\n    return x\n")
        (self.r / "pyproject.toml").write_text('[project]\nname = "shop"\n')
        commit(self.r)
        self.toml = paths.project_config("shop")

    def add(self, *args):
        """(chiqish matni, profile.json, fayllar o'qildimi)."""
        with mock.patch.object(study, "scan", wraps=study.scan) as scan:
            code, out = sh("study", *(args or (str(self.r),)))
        self.assertEqual(code, 0, out)
        name = tomllib.loads(max(paths.projects_dir().glob("*.toml"), key=lambda f: f.stat().st_mtime).read_text())["project"]["name"]
        return out, json.loads((study.profile_dir(name) / "profile.json").read_text()), scan.called

    def test_ac1_unchanged(self):
        self.assertTrue(self.add()[2])
        with self.toml.open("a") as f:
            f.write('\n# mening izohim\n[web]\nbase_url = "http://localhost:9"\n')
        first = self.add()[1]                            # sozlama nusxasi yangilanadi
        text = self.toml.read_text()
        self.toml.unlink()
        out, again, read = self.add()
        self.assertFalse(read)
        self.assertEqual(self.toml.read_text(), text)
        self.assertIn("Oldingi sozlama tiklandi", out)
        self.assertIn("Git o'zgarmagan", out)
        self.assertTrue(again["memory"]["cached"])
        self.assertEqual({k: again["profile"][k] for k in ("files", "lines", "untested")}, {k: first["profile"][k] for k in ("files", "lines", "untested")})
        self.assertEqual([s["id"] for s in again["suggestions"] if s["kinds"]], [s["id"] for s in first["suggestions"] if s["kinds"]])

    def test_ac2_every_change_is_seen(self):
        self.add()

        def edit():
            (self.r / "a.py").write_text("def f(x):\n    return y\n")      # hajmi bir xil

        def edit_again():
            (self.r / "a.py").write_text("def f(x):\n    return z\n")
        for what, n in ((edit, 1), (edit_again, 1), (lambda: (self.r / "yangi.py").write_text("x = 1\n"), 1), (lambda: commit(self.r), 2),
                        (lambda: (self.r / "yangi.py").unlink(), 1)):
            self.toml.unlink()
            what()
            _, d, read = self.add()
            self.assertTrue(read)
            self.assertFalse(d["memory"]["cached"])
            self.assertGreaterEqual(d["memory"]["changed"], 1)
            self.assertLessEqual(d["memory"]["changed"], n)
            self.assertFalse(self.add()[2])

    def test_same_tree_other_commit(self):
        self.add()
        subprocess.run(["git", "-C", str(self.r), "commit", "-q", "--allow-empty", "-m", "bo'sh"], check=True, env={**os.environ, **ENV})
        self.assertFalse(self.add()[2])

    def test_ac3_user_settings_and_new_kinds(self):
        self.add()
        cfg = tomllib.loads(self.toml.read_text())
        del cfg["kinds"]["src.formats"]
        cfg["kinds"]["sec.deps"]["enabled"] = False
        self.toml.write_text(config.dumps(cfg))
        self.add()
        self.toml.unlink()
        (self.r / "package.json").write_text('{"name": "w", "scripts": {"test": "vitest run"}, "devDependencies": {"vitest": "1"}}')
        commit(self.r)
        out, _, _ = self.add()
        kinds = tomllib.loads(self.toml.read_text())["kinds"]
        self.assertNotIn("src.formats", kinds)
        self.assertIs(kinds["sec.deps"]["enabled"], False)
        self.assertIn("be.unit", kinds)
        self.assertIn("Yangi aniqlandi", out)

    def test_merge(self):
        old = '[project]\nname = "p"\n[repos.a]\npath = "/x"\n[kinds."be.unit"]\nrepo = "a"\ncmd = ["a"]\nparser = "exit"\n'
        fresh = old.replace('["a"]', '["b"]')
        self.assertEqual(remember.merge(old, old, fresh), (fresh, []))                  # qo'lda tegilmagan — yangisi
        mine = old + '[safety]\nallowed_hosts = ["h"]\n'
        self.assertEqual(remember.merge(mine, old, fresh), (mine, []))                  # qo'lda tegilgan — o'zi qoladi

    def test_ac4_no_git(self):
        p = self.tmp / "oddiy"
        p.mkdir()
        (p / "a.py").write_text("x = 1\n")
        self.add(str(p))
        f = paths.project_config("oddiy")
        f.unlink()
        out, d, read = self.add(str(p))
        self.assertTrue(read)
        self.assertIn("Oldingi sozlama tiklandi", out)
        self.assertEqual((d["memory"]["git"], d["memory"]["cached"]), (False, False))

    def test_subfolder_is_not_cached(self):
        (self.r / "ichki").mkdir()
        self.assertIsNone(remember.state(self.r / "ichki"))              # u yerda .gitignore dagi fayllar ham o'qiladi

    def test_ac5_last_run(self):
        self.add()
        self.assertEqual(sh("run", "-p", "shop", "-k", "src.formats", "-q")[0], 0)
        self.toml.unlink()
        out, d, _ = self.add()
        self.assertTrue(d["memory"]["last_run"] and d["memory"]["same_since_run"])
        self.assertIn("shundan beri kod o'zgarmagan", out)
        (self.r / "a.py").write_text("x = 2\n")
        self.assertFalse(self.add()[1]["memory"]["same_since_run"])

    def test_ac6_other_folder_same_name(self):
        self.add()
        self.toml.unlink()
        other = git_repo(self.tmp / "boshqa" / "shop")
        self.add(str(other))
        self.assertFalse(self.toml.exists())
        self.assertIn(str(other.resolve()), paths.project_config("shop-2").read_text())
        self.add()                                       # eskisi o'z nomi bilan qaytadi
        self.assertIn(str(self.r.resolve()), self.toml.read_text())

    def test_custom_name_is_found(self):
        self.add(str(self.r), "--name", "dokon")
        paths.project_config("dokon").unlink()
        self.add()
        self.assertTrue(paths.project_config("dokon").exists())

    def test_ac7_fresh_and_forget(self):
        self.add()
        self.assertTrue(self.add("-p", "shop")[2])
        self.toml.unlink()
        import shutil
        shutil.rmtree(remember.folder("shop"))
        out, _, read = self.add()
        self.assertTrue(read)
        self.assertNotIn("tiklandi", out)

    def test_ac8_repo_untouched_and_env_unread(self):
        (self.r / ".env").write_text("T=" + "maxfiy-qiymat\n")
        before = subprocess.run(["git", "-C", str(self.r), "status", "--porcelain"], capture_output=True).stdout
        self.add()
        self.add()
        self.assertEqual(subprocess.run(["git", "-C", str(self.r), "status", "--porcelain"], capture_output=True).stdout, before)
        for f in remember.folder("shop").iterdir():
            self.assertNotIn("maxfiy-qiymat", f.read_text())

    def test_broken_memory_is_ignored(self):
        self.add()
        (remember.folder("shop") / "memory.json").write_text("{buzuq")
        self.assertTrue(self.add()[2])
        (remember.folder("shop") / "config.toml").write_text("[[[")
        self.toml.unlink()
        self.assertTrue(self.add()[2])


if __name__ == "__main__":
    unittest.main()
