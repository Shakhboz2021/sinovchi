import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from helpers import FAKE, ROOT, TmpHome, git_repo

from sinovchi import cli, config, paths, results
from sinovchi import run as runner

PY = sys.executable


def make_cfg(repo: Path, kinds: dict, name="demo", **extra) -> config.Config:
    data = {"project": {"name": name}, "repos": {"be": {"path": str(repo), "stack": "gradle"}}, "kinds": kinds}
    data.update(extra)
    return config.parse(data)


def report_kind(*args, report="build/test-results/TEST-demo.xml", **kw):
    return {"repo": "be", "cmd": [PY, FAKE, "--report", report, *args], "reports": ["build/test-results/*.xml"], **kw}


class RunTest(TmpHome):
    def setUp(self):
        super().setUp()
        self.repo = git_repo(self.tmp / "repo")

    def run_cfg(self, kinds, **kw):
        cfg = make_cfg(self.repo, kinds, **kw)
        return runner.run(cfg)

    def test_pass_fail_counts_and_schema(self):
        run, run_dir, data = self.run_cfg({
            "be.unit": report_kind("--passed", "3", "--failed", "1", "--skipped", "1"),
        })
        self.assertEqual(results.check(data), [])
        s = data["summary"]
        self.assertEqual((s["cases"], s["passed"], s["failed"], s["skipped"]), (5, 3, 1, 1))
        self.assertEqual(data["status"], "failed")
        su = data["suites"][0]
        self.assertEqual(su["exit_code"], 1)
        self.assertTrue((run_dir / su["reports"][0]).is_file())
        self.assertTrue(run_dir.is_relative_to(paths.data_dir()))

    def test_passed_and_flaky(self):
        _, _, data = self.run_cfg({"be.unit": report_kind("--passed", "2", "--flaky", "1")})
        self.assertEqual(data["status"], "flaky")
        self.assertEqual(data["summary"]["flaky"], 1)

    def test_log_and_reports_redacted(self):
        # sintetik qiymatlar fake_build.py dan
        _, run_dir, data = self.run_cfg({"be.unit": report_kind("--passed", "1", "--failed", "1", "--log-pii")})
        log = (run_dir / data["suites"][0]["log"]).read_text(encoding="utf-8")
        for raw in ("000 00 00", "4111 1111", "12345678901234", "abcdefghijklmnopqrstuvwxyz012345"):
            self.assertNotIn(raw, log)
        self.assertIn("‹yashirildi:telefon›", log)
        rep = (run_dir / data["suites"][0]["reports"][0]).read_text(encoding="utf-8")
        self.assertNotIn("000 00 00", rep)
        msgs = " ".join(c["message"] for c in data["suites"][0]["cases"])
        self.assertNotIn("000 00 00", msgs)

    def test_stale_reports_ignored(self):
        old = self.repo / "build" / "test-results" / "TEST-old.xml"
        old.parent.mkdir(parents=True)
        old.write_text('<testsuite><testcase name="old"/></testsuite>')
        past = time.time() - 3600
        import os
        os.utime(old, (past, past))
        _, _, data = self.run_cfg({"be.unit": report_kind("--passed", "1")})
        names = [c["name"] for c in data["suites"][0]["cases"]]
        self.assertEqual(names, ["ok0"])

    def test_no_report_is_error_not_pass(self):
        _, _, data = self.run_cfg({"be.unit": {"repo": "be", "cmd": [PY, FAKE], "reports": ["build/*.xml"]}})
        self.assertEqual(data["suites"][0]["status"], "error")
        self.assertIn("hisobot topilmadi", data["suites"][0]["message"])

    def test_exit_parser(self):
        _, _, data = self.run_cfg({
            "be.static": {"repo": "be", "cmd": [PY, FAKE, "--exit", "0"]},
            "mob.static": {"repo": "be", "cmd": [PY, FAKE, "--exit", "3"]},
        })
        st = {s["kind"]: s["status"] for s in data["suites"] if s["kind"] != "regression"}
        self.assertEqual(st, {"be.static": "passed", "mob.static": "failed"})

    def test_passing_tests_but_nonzero_exit(self):
        _, _, data = self.run_cfg({"be.unit": report_kind("--passed", "2", "--exit", "2")})
        self.assertEqual(data["suites"][0]["status"], "error")

    def test_missing_command(self):
        _, _, data = self.run_cfg({"be.unit": {"repo": "be", "cmd": ["sinovchi-yoq-buyruq"], "reports": ["x.xml"]}})
        self.assertEqual(data["suites"][0]["status"], "error")
        self.assertIn("buyruq topilmadi", data["suites"][0]["message"])

    def test_timeout(self):
        t0 = time.time()
        _, _, data = self.run_cfg({"be.unit": report_kind("--sleep", "30", timeout=1)})
        self.assertLess(time.time() - t0, 20)
        self.assertEqual(data["suites"][0]["status"], "error")
        self.assertIn("vaqt tugadi", data["suites"][0]["message"])

    def test_missing_repo_dir(self):
        cfg = make_cfg(self.tmp / "yoq", {"be.unit": report_kind()})
        _, _, data = runner.run(cfg)
        self.assertEqual(data["suites"][0]["status"], "error")

    def test_gitguard_flags_trace_in_repo(self):
        """AC6: repo'da kuzatiladigan fayl qolsa — error; build/ (ignored) — muammo emas."""
        _, _, data = self.run_cfg({"be.unit": report_kind("--passed", "1", "--touch", "IZ.txt")})
        su = data["suites"][0]
        self.assertEqual(su["status"], "error")
        self.assertIn("IZ.txt", su["repo_changes"])

    def test_clean_repo_after_run(self):
        before = subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain"], capture_output=True, text=True).stdout
        _, _, data = self.run_cfg({"be.unit": report_kind("--passed", "1")})
        after = subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain"], capture_output=True, text=True).stdout
        self.assertEqual(before, after)
        self.assertEqual(data["suites"][0]["repo_changes"], [])
        self.assertEqual(data["status"], "passed")

    def test_disabled_kind_skipped_unless_asked(self):
        cfg = make_cfg(self.repo, {"be.unit": report_kind("--passed", "1"),
                                   "be.integration": report_kind("--passed", "1", enabled=False)})
        self.assertEqual([k.id for k in runner.select(cfg)], ["be.unit"])
        self.assertEqual([k.id for k in runner.select(cfg, kinds=["be.integration"])], ["be.integration"])

    def test_parallel_repos(self):
        """Ikki repo'ning ishi bir-birini kutadi: ketma-ket yursa, birinchisi hech qachon tugamaydi. Mashina tezligiga bog'liq emas."""
        repo2 = git_repo(self.tmp / "repo2")
        meet = ("import sys, time, pathlib\nd, me, other = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3]\n(d / me).touch()\n"
                "end = time.time() + float(sys.argv[4])\nwhile not (d / other).exists():\n    if time.time() > end: sys.exit(1)\n    time.sleep(0.05)\n")

        def go(second, wait):
            d = Path(tempfile.mkdtemp(dir=self.tmp))
            cfg = config.parse({
                "project": {"name": "demo"},
                "repos": {"be": {"path": str(self.repo)}, "app": {"path": str(repo2)}},
                "kinds": {"be.unit": {"repo": "be", "cmd": [PY, "-c", meet, str(d), "a", "b", str(wait)]},
                          "mob.unit": {"repo": second, "cmd": [PY, "-c", meet, str(d), "b", "a", str(wait)]}},
            })
            return {s["kind"]: s["status"] for s in runner.run(cfg)[2]["suites"]}
        got = go("app", 90)
        self.assertEqual((list(got)[:2], got["be.unit"], got["mob.unit"]), (["be.unit", "mob.unit"], "passed", "passed"))
        self.assertNotEqual(go("be", 0.3)["be.unit"], "passed")            # bitta repo ichida — ketma-ket

    def test_clean_keeps_newest(self):
        cfg = make_cfg(self.repo, {"be.static": {"repo": "be", "cmd": [PY, FAKE]}})
        for _ in range(3):
            runner.run(cfg)
        runs = runner.list_runs("demo")
        self.assertEqual(len(runs), 3)
        removed = runner.clean("demo", 1)
        self.assertEqual(removed, runs[:2])
        self.assertEqual(runner.list_runs("demo"), runs[2:])


class CliTest(TmpHome):
    def setUp(self):
        super().setUp()
        self.repo = git_repo(self.tmp / "svc")

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_init_writes_outside_repo(self):
        (self.repo / "gradlew").write_text("#!/bin/sh\n")
        (self.repo / "build.gradle").write_text("apply plugin: 'java'\n")
        code, out, _ = self.cli("init", str(self.repo), "--name", "svc")
        self.assertEqual(code, 0, out)
        cfgfile = paths.project_config("svc")
        self.assertTrue(cfgfile.is_file())
        c = config.load(cfgfile)
        self.assertEqual(c.kinds["be.unit"].cmd, ["./gradlew", "test"])
        status = subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain"], capture_output=True, text=True).stdout
        self.assertEqual(status.strip(), "?? build.gradle\n?? gradlew".strip())  # faqat test o'zi yaratganlari
        code, _, err = self.cli("init", str(self.repo), "--name", "svc")
        self.assertEqual(code, 2)
        self.assertIn("allaqachon", err)

    def test_init_refuses_config_inside_repo(self):
        code, _, err = self.cli("init", str(self.repo), "--output", str(self.repo / "qa.toml"))
        self.assertEqual(code, 2)
        self.assertFalse((self.repo / "qa.toml").exists())

    def test_run_report_runs_clean(self):
        cfgfile = self.tmp / "demo.toml"
        cfgfile.write_text(config.dumps({
            "project": {"name": "demo"}, "repos": {"be": {"path": str(self.repo)}},
            "kinds": {"be.unit": report_kind("--passed", "2", "--failed", "1")},
        }))
        code, out, _ = self.cli("run", "-c", str(cfgfile))
        self.assertEqual(code, 1)
        self.assertIn("bad0", out)
        code, out, _ = self.cli("run", "-c", str(cfgfile), "--json", "-k", "be.unit")
        self.assertEqual(json.loads(out)["summary"]["cases"], 3)
        code, out, _ = self.cli("report", "-c", str(cfgfile))
        self.assertEqual(code, 0)
        self.assertIn("2/3", out)
        code, out, _ = self.cli("runs", "-c", str(cfgfile))
        self.assertEqual(len(out.strip().splitlines()), 2)
        code, out, _ = self.cli("clean", "-c", str(cfgfile), "--keep", "1")
        self.assertEqual(len(runner.list_runs("demo")), 1)

    def test_errors(self):
        code, _, err = self.cli("run")
        self.assertEqual(code, 2)
        self.assertIn("sinovchi init", err)
        code, _, err = self.cli("check", "-c", str(self.tmp / "yoq.toml"))
        self.assertEqual(code, 2)


class StopTest(TmpHome):
    """To'xtatilgan run darhol chiqadi, uning testlari (va ularning bolalari) ishlab qolmaydi, navbatdagi tur boshlanmaydi."""

    def stopped(self, sig, *kinds):
        repo = git_repo(self.tmp / "repo")
        d = paths.projects_dir()
        d.mkdir(parents=True)
        slow = "import os,subprocess,time;p=subprocess.Popen(['sleep','60']);open('build/pids','a').write(f'{os.getpid()} {p.pid} ');time.sleep(60)"
        rows = "".join(f"[kinds.'{k}']\nrepo='be'\ncmd=[{json.dumps(PY)}, '-c', {json.dumps(slow)}]\nparser='exit'\n" for k in kinds)
        (d / "demo.toml").write_text(f"[project]\nname='demo'\n[repos.be]\npath={json.dumps(str(repo))}\nstack='python'\n{rows}", encoding="utf-8")
        (repo / "build").mkdir()
        p = subprocess.Popen([PY, "-m", "sinovchi", "run", "-p", "demo"], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        f, end = repo / "build" / "pids", time.time() + 30
        while not (f.exists() and len(f.read_text().split()) == 2) and time.time() < end:
            time.sleep(0.05)
        t0 = time.time()
        p.send_signal(sig)
        try:
            out = p.communicate(timeout=20)[0].decode()
        finally:
            p.kill()
            pids = [int(x) for x in f.read_text().split()]
            alive = [x for x in pids if self.alive(x)]
            for x in alive:
                os.kill(x, signal.SIGKILL)
        self.assertEqual((p.returncode, len(pids), alive), (130, 2, []), out)
        self.assertLess(time.time() - t0, 7)

    def test_progress_line_is_one_write(self):
        writes = []

        class Out(io.StringIO):
            def write(self, s):
                writes.append(s)
                return len(s)

        d = paths.projects_dir()
        d.mkdir(parents=True)
        repo = git_repo(self.tmp / "repo")
        (d / "demo.toml").write_text(f"[project]\nname='demo'\n[repos.be]\npath={json.dumps(str(repo))}\nstack='python'\n"
                                     "[kinds.'be.unit']\nrepo='be'\ncmd=['true']\nparser='exit'\n", encoding="utf-8")
        with redirect_stdout(Out()):
            cli.main(["run", "-p", "demo"])
        self.assertIn("→ be.unit (be)\n", writes)

    @staticmethod
    def alive(pid):
        r = subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True).stdout.strip()
        return bool(r) and not r.startswith("Z")

    def test_interrupt(self):
        self.stopped(signal.SIGINT, "be.unit", "be.static")

    def test_terminate(self):
        self.stopped(signal.SIGTERM, "be.unit")


if __name__ == "__main__":
    unittest.main()
