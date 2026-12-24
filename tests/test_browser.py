"""Brauzer Sinovçi papkasida turadi; yo'qolsa xabar nima qilishni aytadi (0014)."""
import io
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest import mock

from helpers import TmpHome

from sinovchi import cli, video
from sinovchi.drivers import accept, webperf, websmoke

GONE = "browserType.launch: Executable doesn't exist at /x/chrome\n" + "║ Looks like Playwright was just installed ║\n" * 12
HINT = "sinovchi tools install playwright"


class BrowserTest(TmpHome):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("PLAYWRIGHT_BROWSERS_PATH", None)
        self.module = accept.tools_dir() / "node_modules" / "playwright"
        self.module.mkdir(parents=True)

    def test_env(self):
        self.assertNotIn("PLAYWRIGHT_BROWSERS_PATH", accept.browser_env(str(self.module)))       # eski o'rnatish
        own = accept.tools_dir() / "browsers"
        own.mkdir()
        env = accept.browser_env(str(self.module))
        self.assertEqual((env["PLAYWRIGHT_BROWSERS_PATH"], env["PATH"]), (str(own), os.environ["PATH"]))
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = "/boshqa"
        self.assertEqual(accept.browser_env(str(self.module))["PLAYWRIGHT_BROWSERS_PATH"], "/boshqa")

    def test_missing_browser_says_what_to_do(self):
        own = accept.tools_dir() / "browsers"
        own.mkdir()
        cfg = SimpleNamespace(web=SimpleNamespace(base_url="http://127.0.0.1:1/"), allowed_hosts=["127.0.0.1"])
        for mod in (webperf, websmoke):
            with mock.patch.object(mod.shutil, "which", return_value="/node"), \
                    mock.patch.object(mod.subprocess, "run", return_value=SimpleNamespace(returncode=1, stdout="", stderr=GONE)) as run:
                r = mod.check(SimpleNamespace(config=cfg, run_dir=self.tmp, covers=[]))
            self.assertEqual(r["status"], "error")
            self.assertIn(HINT, r["message"])
            self.assertEqual(run.call_args.kwargs["env"]["PLAYWRIGHT_BROWSERS_PATH"], str(own), mod.__name__)
        with self.assertRaisesRegex(video.VideoError, HINT):
            video._run(["/bin/sh", "-c", 'printf "%s" "$1" >&2; exit 1', "sh", GONE], "slaydlar")
        self.assertIn("boshqa xato", accept.browser_trouble("boshqa xato"))

    def test_install_goes_to_own_folder(self):
        with mock.patch("shutil.which", return_value="/npm"), mock.patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run, \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["tools", "install", "playwright"]), 0)
        self.assertEqual([c.kwargs["env"]["PLAYWRIGHT_BROWSERS_PATH"] for c in run.call_args_list], [str(accept.tools_dir() / "browsers")] * 2)
        self.assertTrue((accept.tools_dir() / "browsers").is_dir())


if __name__ == "__main__":
    unittest.main()
