import io
import os
import subprocess
import tarfile
import tomllib
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

from helpers import TmpHome, git_repo

from sinovchi import cli, config, paths
from sinovchi import run as runner
from sinovchi import targets as tg

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",  # sintetik muallif
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


def zipf(path: Path, names: dict) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for n, data in names.items():
            z.writestr(n, data)
    return path


class ClassifyTest(TmpHome):
    def k(self, thing, **kw):
        return tg.classify(str(thing), **kw).kind

    def test_local_things(self):
        d = self.tmp
        (d / "src").mkdir()
        app = d / "Demo.app"
        app.mkdir()
        (app / "Info.plist").write_bytes(b"<plist/>")
        cases = {
            d / "src": "source",
            app: "ios-app",
            zipf(d / "a.zip", {"x/readme.txt": "a"}): "archive",
            zipf(d / "app.apk", {"AndroidManifest.xml": b"\x03\x00", "classes.dex": b""}): "apk",
            zipf(d / "app.aab", {"base/manifest/AndroidManifest.xml": b""}): "aab",
            zipf(d / "app.ipa", {"Payload/Demo.app/Info.plist": b""}): "ipa",
            zipf(d / "sim.zip", {"Demo.app/Info.plist": b""}): "ios-app",
        }
        tgz = d / "s.tar.gz"
        with tarfile.open(tgz, "w:gz") as t:
            t.add(d / "src", arcname="src")
        cases[tgz] = "archive"
        macho = d / "tool"
        macho.write_bytes(b"\xcf\xfa\xed\xfe" + b"\0" * 16)
        cases[macho] = "binary"
        sh = d / "run.sh"
        sh.write_text("#!/bin/sh\necho hi\n")
        sh.chmod(0o755)
        cases[sh] = "binary"
        for thing, want in cases.items():
            self.assertEqual(self.k(thing), want, thing)
        plain = d / "notes.txt"
        plain.write_text("x")
        self.assertEqual(self.k(plain), "file")          # 0004: noma'lum fayl xato emas
        self.assertEqual(self.k(plain, as_kind="binary"), "binary")

    def test_urls(self):
        cases = {
            "https://github.com/acme/shop": "git",
            "https://gitlab.com/acme/shop.git": "git",
            # sintetik manzil (example.invalid)
            "git@gitlab.example.invalid:acme/shop.git": "git",
            "https://gitlab.acme.invalid/team/backend": "git",
            "https://staging.acme.invalid/": "web",
            "http://localhost:8080/v3/api-docs": "api",
            "https://dev.acme.invalid/openapi.yaml": "api",
            "docker://acme/shop:1.2": "image",
        }
        for thing, want in cases.items():
            self.assertEqual(self.k(thing), want, thing)
        self.assertEqual(tg.classify("docker://acme/shop:1.2").location, "acme/shop:1.2")

    def test_rejects(self):
        # sintetik manzil (example.invalid)
        for bad in ("https://user:secret@gitlab.example.invalid/a/b.git", "/yoq/papka", "acme/shop:1.2", ""):
            with self.assertRaises(tg.TargetError, msg=bad):
                tg.classify(bad)
        with self.assertRaises(tg.TargetError):
            tg.classify("x", as_kind="nimadir")


class UnpackTest(TmpHome):
    def test_zip_single_root_is_flattened(self):
        a = zipf(self.tmp / "p.zip", {"proj/pubspec.yaml": "name: x\n", "proj/lib/a.dart": "", "__MACOSX/._x": ""})
        out = tg.unpack(a, self.tmp / "out")
        self.assertEqual(out, self.tmp / "out")
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["lib", "pubspec.yaml"])

    def test_zip_slip_and_tar_symlink_rejected(self):
        a = zipf(self.tmp / "bad.zip", {"../evil.txt": "x"})
        with self.assertRaises(tg.TargetError):
            tg.unpack(a, self.tmp / "o1")
        self.assertFalse((self.tmp / "evil.txt").exists())
        t = self.tmp / "bad.tar"
        with tarfile.open(t, "w") as tf:
            info = tarfile.TarInfo("link")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tf.addfile(info)
        with self.assertRaises(tg.TargetError):
            tg.unpack(t, self.tmp / "o2")


class GitAndInitTest(TmpHome):
    def make_origin(self):
        src = git_repo(self.tmp / "origin")
        (src / "pyproject.toml").write_text("[project]\nname = \"x\"\n")
        (src / "tests").mkdir()
        (src / "tests" / "test_a.py").write_text(
            "import unittest\n\nclass A(unittest.TestCase):\n    def test_ok(self):\n        pass\n")
        env = {**os.environ, **GIT_ENV}
        subprocess.run(["git", "-C", str(src), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(src), "commit", "-qm", "py"], check=True, env=env)
        return src

    def init(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["init", *args])
        return code, out.getvalue()

    def test_init_git_clone_detect_fetch_and_restore(self):
        src = self.make_origin()
        code, out = self.init(str(src), "--as", "git", "--name", "shop")
        self.assertEqual(code, 0, out)
        cfg = config.load(paths.project_config("shop"))
        r = cfg.repos["origin"]
        self.assertEqual((r.origin_kind, r.origin, r.stack), ("git", str(src), "python"))
        self.assertTrue(r.path.is_relative_to(paths.data_dir() / "sources" / "shop"))
        self.assertIn("be.unit", cfg.kinds)
        # manbaga yangi commit → fetch klonni yangilaydi
        (src / "NEW.md").write_text("yangi\n")
        subprocess.run(["git", "-C", str(src), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(src), "commit", "-qm", "new"], check=True, env={**os.environ, **GIT_ENV})
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["fetch", "-p", "shop"]), 0)
        self.assertTrue((r.path / "NEW.md").is_file())
        # klon o'chib ketsa, run uni qayta oladi
        subprocess.run(["rm", "-rf", str(r.path)], check=True)
        cfg = config.load(paths.project_config("shop"))
        cfg.kinds["be.unit"].cmd[0] = __import__("sys").executable
        _, _, data = runner.run(cfg, ["be.unit"])
        self.assertEqual(data["suites"][0]["status"], "passed", data["suites"][0].get("message"))
        self.assertEqual(subprocess.run(["git", "-C", str(src), "status", "--porcelain"],
                                        capture_output=True, text=True).stdout, "")  # manbaga tegilmadi

    def test_init_mixed_folder_web_and_artifact(self):
        repo = git_repo(self.tmp / "backend")
        apk = zipf(self.tmp / "app-release.apk", {"AndroidManifest.xml": b""})
        code, out = self.init(str(repo), "https://staging.acme.invalid", str(apk), "--name", "mix")
        self.assertEqual(code, 0, out)
        data = tomllib.loads(paths.project_config("mix").read_text())
        self.assertEqual(data["repos"]["backend"]["path"], str(repo.resolve()))
        self.assertNotIn("origin", data["repos"]["backend"])
        self.assertEqual(data["web"]["base_url"], "https://staging.acme.invalid")
        self.assertIn("staging.acme.invalid", data["safety"]["allowed_hosts"])
        self.assertEqual(data["targets"]["app-release"], {"kind": "apk", "location": str(apk.resolve())})
        self.assertIn("app.audit", out)
        cfg = config.load(paths.project_config("mix"))
        self.assertEqual(cfg.targets["app-release"].kind, "apk")

    def test_init_archive_and_api(self):
        a = zipf(self.tmp / "src.zip", {"shop/pyproject.toml": "[project]\nname='x'\n",
                                        "shop/tests/test_a.py": "import unittest\n"})
        code, out = self.init(str(a), "http://localhost:8080/v3/api-docs", "--name", "arx")
        self.assertEqual(code, 0, out)
        cfg = config.load(paths.project_config("arx"))
        r = cfg.repos["src"]
        self.assertEqual((r.origin_kind, r.stack), ("archive", "python"))
        self.assertTrue((r.path / "pyproject.toml").is_file())
        self.assertEqual((cfg.api.base_url, cfg.api.spec), ("http://localhost:8080", "http://localhost:8080/v3/api-docs"))

    def test_config_rejects_credentials_and_bad_targets(self):
        base = {"project": {"name": "x"}, "repos": {"a": {"path": "/tmp/a"}}, "kinds": {}}
        bad = [
            # sintetik manzil (example.invalid)
            {**base, "repos": {"a": {"path": "/tmp/a", "origin": "https://u:p@h.invalid/r.git", "origin_kind": "git"}}},
            {**base, "repos": {"a": {"path": "/tmp/a", "origin_kind": "git"}}},
            {**base, "targets": {"t": {"kind": "exe", "location": "/x"}}},
            {**base, "targets": {"a": {"kind": "apk", "location": "/x"}}},
        ]
        for b in bad:
            with self.assertRaises(config.ConfigError, msg=str(b)):
                config.parse(b)
