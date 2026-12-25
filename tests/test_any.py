"""0004: istalgan kirish — bazaviy tekshiruvlar, binary/image auditi, web, eksport, video matni."""
import io
import json
import os
import struct
import subprocess
import unittest
import xml.etree.ElementTree as ET
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from helpers import TmpHome, git_repo

from sinovchi import cli, exporters, paths, video
from sinovchi import run as runner
from sinovchi.drivers import accept, anyinput, binaudit, imageaudit, websmoke

# sintetik qiymatlar: bo'laklab yozilgan, hech qaysi servisda mavjud emas
GH = "gh" + "p_" + "a1B2" * 9
KEY = "-----BEGIN " + "PRIVATE KEY-----"


def sh_main(*args):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = cli.main(list(args))
    return code, buf.getvalue()


def elf(etype=3, stack=6, relro=True):
    phs = [(0x6474E551, stack), (2, 6)] + ([(0x6474E552, 4)] if relro else [])
    h = b"\x7fELF" + bytes([2, 1, 1]) + b"\0" * 9 + struct.pack("<HHIQQQIHHHHHH", etype, 62, 1, 0, 64, 0, 0, 64, 56, len(phs), 0, 0, 0)
    return h + b"".join(struct.pack("<II", t, f) + b"\0" * 48 for t, f in phs)


def pe(ch):
    b = bytearray(512)
    b[:2] = b"MZ"
    struct.pack_into("<I", b, 0x3C, 0x80)
    b[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<H", b, 0x84, 0x8664)
    struct.pack_into("<H", b, 0x98, 0x20B)
    struct.pack_into("<H", b, 0x98 + 70, ch)
    return bytes(b)


class AnyInputTest(TmpHome):
    def last(self, name):
        d = runner.find_run(name, "latest")
        return d, json.loads((d / "results.json").read_text())

    def test_ac1_everything_gets_a_check(self):
        d = self.tmp / "in"
        d.mkdir()
        (d / "a.xyz").write_bytes(b"\x00\x01\x02")
        (d / "b.txt").write_text("salom")
        (d / "empty").write_bytes(b"")
        (d / "c.jar").write_bytes(b"PK")
        (d / "tool").write_bytes(elf())
        (d / "papka").mkdir()
        for i, p in enumerate(sorted(d.iterdir())):
            code, out = sh_main("test", str(p), "--name", f"n{i}")
            self.assertIn(code, (0, 1), out)
            _, data = self.last(f"n{i}")
            self.assertGreaterEqual(data["summary"]["cases"], 1, p)
            self.assertIn("src.inventory", [s["kind"] for s in data["suites"]])

    def test_test_command_reuses_project_and_refuses_other(self):
        for n in "ab":
            (self.tmp / n).mkdir()
            (self.tmp / n / "x.json").write_text("{}")
        self.assertEqual(sh_main("test", str(self.tmp / "a"), "--name", "p")[0], 0)
        self.assertEqual(sh_main("test", str(self.tmp / "a"), "--name", "p")[0], 0)
        self.assertEqual(len(runner.list_runs("p")), 2)
        self.assertEqual(sh_main("test", str(self.tmp / "b"), "--name", "p")[0], 2)

    def test_same_file_name_gets_next_project_name(self):
        for n in "ab":
            (self.tmp / n).mkdir()
            (self.tmp / n / "x.json").write_text("{}")
        for n in "aba":
            self.assertEqual(sh_main("test", str(self.tmp / n / "x.json"))[0], 0)
        self.assertEqual((len(runner.list_runs("x-json")), len(runner.list_runs("x-json-2"))), (2, 1))

    def test_ac2_secret_found_value_never_written(self):
        repo = git_repo(self.tmp / "r")
        (repo / "conf.py").write_text(f"x = 1\ntoken = '{GH}'\n")
        (repo / "server.pem.txt").write_text(KEY + "\n")
        self.assertEqual(sh_main("test", str(repo), "--name", "r")[0], 1)
        d, data = self.last("r")
        s = next(s for s in data["suites"] if s["kind"] == "src.secrets")
        names = [c["name"] for c in s["cases"] if c["status"] == "failed"]
        self.assertEqual(names, ["github-token @ conf.py:2", "maxfiy-kalit @ server.pem.txt:1"])
        for f in d.rglob("*"):
            if f.is_file():
                self.assertNotIn(GH, f.read_text(encoding="utf-8"), f.name)
        out = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout
        self.assertNotIn(".sinovchi", out)

    def test_ac3_env_not_read_but_tracked_reported(self):
        repo = git_repo(self.tmp / "r")
        env = repo / ".env"
        env.write_text(f"T={GH}\n")
        real = Path.read_bytes

        def guard(p):
            self.assertNotEqual(p.name, ".env", "`.env` o'qilmasligi kerak")
            return real(p)
        with mock.patch.object(Path, "read_bytes", guard):
            found, info, _ = anyinput.secrets(repo)
            self.assertEqual([f for f in found if f[0] == "error"], [])
            self.assertIn(".env: 1 ta", info)
            subprocess.run(["git", "-C", str(repo), "add", "-f", ".env"], check=True)
            found, _, _ = anyinput.secrets(repo)
            anyinput.formats(repo)
        self.assertEqual([(f[0], f[1]) for f in found], [("error", "env-git'da")])

    def test_secret_rules(self):
        def rules(line):
            return [r for _, r in anyinput.scan_line(line)]
        # sintetik qiymatlar
        self.assertEqual(rules('password = "changeme123"'), [])
        self.assertEqual(rules('api_key: "${API_KEY_1}"'), [])
        self.assertEqual(rules('api_key = "q8Zr4Lw9Xv2T"'), ["qattiq-yozilgan-sir"])
        self.assertEqual(rules("postgres://app:" + "Qw3rty99@db/x"), ["url-parol"])
        self.assertEqual(rules("id = 12345678901234"), [])                 # sana emas — PINFL emas
        self.assertEqual(rules("pinfl 3" + "150590" + "1234567"), ["pinfl"])
        self.assertTrue(anyinput.is_sample("src/tests/a.py"))
        self.assertTrue(anyinput.is_sample("a/user_test.go"))
        self.assertFalse(anyinput.is_sample("src/latest.py"))
        self.assertEqual(anyinput.scan_text(GH, "tests/x.py")[0][0], "warning")

    def test_firebase_client_key_is_not_a_secret(self):
        key = "A" + "Iza" + "b" * 35                                       # sintetik
        self.assertEqual(anyinput.scan_text(key, "android/app/google-services.json")[0][0], "info")
        self.assertEqual(anyinput.scan_text(key, "lib/maps.dart")[0][0], "error")

    def test_ac4_formats(self):
        d = self.tmp / "f"
        d.mkdir()
        marker = self.tmp / "ishladi"
        bad = {"a.json": "{,}", "b.toml": "a = ", "c.xml": "<a>", "d.py": "def (:\n", "e.sh": f"touch {marker}\nif then\n",
               "f.zip": "zip emas", "g.pdf": "x", "h.png": "x", "i.txt": "<<<<<<< a\n1\n=======\n2\n>>>>>>> b\n",
               "j.xml": '<!DOCTYPE a [<!ENTITY x "y"><!ENTITY z "&x;&x;">]><a>&z;</a>',
               "k.svg": '<!DOCTYPE a [<!ENTITY x SYSTEM "file:///etc/hosts">]><a>&x;</a>'}
        good = {"ok.json": "{}", "ok.toml": "a = 1", "ok.xml": "<a/>", "ok.py": f"open({str(marker)!r}, 'w')\n", "ok.sh": "echo 1\n",
                "tsconfig.json": "{ // izoh\n}", "chart.json": "{{ .Values }}"}
        for n, t in {**bad, **good}.items():
            (d / n).write_text(t)
        found, _, n = anyinput.formats(d)
        self.assertEqual({f[2] for f in found}, set(bad))
        self.assertTrue(all(f[0] == "error" for f in found))
        self.assertEqual(n, 5)                                             # izohli tsconfig va shablon hisobga olinmaydi
        self.assertFalse(marker.exists())                                  # kod bajarilmadi

    def test_zip_contents_scanned(self):
        z = self.tmp / "a.jar"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("cfg/app.yml", f"t: {GH}\n")
            f.writestr(".env", f"T={GH}\n")
        found, _, _ = anyinput.secrets(z)
        self.assertEqual([x[2] for x in found], ["a.jar!cfg/app.yml:1"])

    def test_monorepo_not_scanned_twice(self):
        ctx = mock.Mock(repo="", repos={"r": self.tmp, "r-a": self.tmp / "a"}, targets={})
        self.assertEqual([n for n, _ in anyinput.roots(ctx)], ["r"])

    def test_nothing_checked_is_not_passed(self):
        (self.tmp / "a.bin").write_bytes(b"\0\1")
        ctx = mock.Mock(repo="", repos={}, targets={"a": {"kind": "file", "location": str(self.tmp / "a.bin")}}, fail_on="error")
        self.assertEqual(anyinput.check_formats(ctx)["status"], "not_applicable")


class BinAuditTest(TmpHome):
    def rules(self, data):
        f = self.tmp / "tool"
        f.write_bytes(data)
        found, info = binaudit.audit(f)
        return {(s, r) for s, r, _, _ in found}, info

    def test_ac5_elf(self):
        got, info = self.rules(elf())
        self.assertEqual(got, set())
        self.assertIn("ELF x86_64; PIE: ha", info)
        got, _ = self.rules(elf(etype=2, stack=7, relro=False))
        self.assertEqual(got, {("warning", "pie-yo'q"), ("error", "bajariladigan-stek"), ("warning", "relro-yo'q")})

    def test_ac5_pe(self):
        self.assertEqual(self.rules(pe(0x4140))[0], {("warning", "imzosiz")})
        self.assertEqual(self.rules(pe(0))[0], {("warning", "imzosiz"), ("warning", "aslr-yo'q"), ("warning", "nx-yo'q")})

    def test_embedded_token_and_broken_header(self):
        got, _ = self.rules(elf() + b"\0" + GH.encode() + b"\0")
        self.assertIn(("error", "ichida-github-token"), got)
        with self.assertRaises(binaudit.BinError):
            self.rules(b"\x7fELF\x02\x01")

    @unittest.skipUnless(Path("/bin/ls").exists() and os.uname().sysname == "Darwin", "faqat macOS")
    def test_real_macho(self):
        found, info = binaudit.audit(Path("/bin/ls"))
        self.assertIn("Mach-O", info)
        self.assertEqual([f for f in found if f[0] == "error"], [])


class ImageAuditTest(unittest.TestCase):
    def test_ac6_analyse(self):
        d = {"Config": {"User": "", "Env": ["PATH=/bin", "DB_PASSWORD=" + "Qz81Lm00", "TOKEN_FILE=/run/x"],
                        "ExposedPorts": {"22/tcp": {}, "8080/tcp": {}}}, "Size": 10, "Os": "linux", "Architecture": "arm64"}
        found, info = imageaudit.analyse("acme/x:1", d, ["RUN curl -H " + GH])
        self.assertEqual([(f[0], f[1]) for f in found], [("warning", "root"), ("error", "env-sir"), ("error", "tarixda-sir"),
                                                         ("warning", "port"), ("info", "healthcheck")])
        self.assertNotIn("Qz81", str(found) + info)

    def test_ac6_no_docker(self):
        ctx = mock.Mock(repo="", targets={"x": {"kind": "image", "location": "a:1"}})
        with mock.patch("shutil.which", return_value=None):
            r = imageaudit.check(ctx)
        self.assertEqual(r["status"], "not_applicable")
        self.assertIn("docker topilmadi", r["message"])


class WebTest(unittest.TestCase):
    OK = {"name": "kompyuter", "status": 200, "console": [], "errors": [], "failed": [], "text": 5, "ms": 10, "headers": {},
          "title": "a", "lang": "uz", "noAlt": 0, "noLabel": 0, "viewport": True, "overflow": 0, "shot": True}

    def test_ac7_analyse(self):
        st = {c.name: c.status for c in websmoke.analyse([self.OK], "http://x", {"kompyuter": "media/a.png"})}
        self.assertEqual(st["kompyuter: sahifa ochildi"], "passed")
        self.assertEqual(st["xavfsizlik sarlavhalari"], "skipped")
        bad = {**self.OK, "name": "telefon", "status": 500, "errors": ["x is not defined"], "overflow": 90}
        st = {c.name: c.status for c in websmoke.analyse([bad], "http://x", {"telefon": "m"})}
        self.assertEqual((st["telefon: sahifa ochildi"], st["telefon: skript xatolari"], st["telefon: ekranga sig'adi"]),
                         ("failed", "failed", "skipped"))
        down = websmoke.analyse([{"name": "kompyuter", "fatal": "net::ERR"}], "http://x", {})
        self.assertEqual([c.status for c in down], ["error"])

    def test_proxy(self):
        env = {"https_proxy": "http://u:p%40@10.0.0.1:3128", "no_proxy": "ichki.invalid"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(accept.browser_proxy("https://a.invalid"),
                             {"server": "http://10.0.0.1:3128", "username": "u", "password": "p@"})
            self.assertIsNone(accept.browser_proxy("https://ichki.invalid"))
            self.assertIsNone(accept.browser_proxy("https://localhost:1"))


def sample_data():
    def c(name, st, msg="", **k):
        return {"name": name, "status": st, "classname": "", "duration": 0.1, "message": msg, "media": [], **k}
    return {"project": "demo", "version": "1", "run_id": "20260101-000000", "started": "2026-01-01T00:00:00+00:00",
            "finished": "2026-01-01T00:00:01+00:00", "duration": 1.0, "status": "failed", "gaps": [],
            "summary": {"suites": 2, "cases": 4, "passed": 1, "failed": 1, "skipped": 1, "error": 0, "flaky": 1},
            "suites": [
                {"kind": "src.secrets", "repo": "_all", "cmd": "", "status": "failed", "duration": 0.2, "message": "", "cases": [
                    c("jwt @ a/b c.py:7", "failed", "yomon\x01 belgi"), c("telefon @ x.txt:1", "skipped", "tel")]},
                {"kind": "be.unit", "repo": "r", "cmd": "", "status": "error", "duration": 0.2, "message": "iz qoldi",
                 "cases": [c("t1", "passed"), c("t2", "flaky")]},
                {"kind": "regression", "repo": "_all", "cmd": "", "status": "failed", "duration": 0, "message": "", "cases": [
                    c("eski", "failed")]}]}


class ExportTest(TmpHome):
    def test_ac8_formats(self):
        d = sample_data()
        for f in (exporters.junit, exporters.sarif, exporters.ctrf):
            f(d, self.tmp)
        root = ET.parse(self.tmp / "junit.xml").getroot()
        self.assertEqual((root.get("tests"), root.get("failures"), root.get("errors"), root.get("skipped")), ("5", "1", "1", "1"))
        s = json.loads((self.tmp / "findings.sarif").read_text())["runs"][0]
        self.assertEqual([(r["level"], r["ruleId"]) for r in s["results"]],
                         [("error", "src.secrets/jwt"), ("warning", "src.secrets/telefon")])
        self.assertEqual(s["results"][0]["locations"][0]["physicalLocation"],
                         {"artifactLocation": {"uri": "a/b%20c.py"}, "region": {"startLine": 7}})
        t = json.loads((self.tmp / "ctrf.json").read_text())["results"]
        self.assertEqual((t["summary"]["tests"], t["summary"]["passed"], t["summary"]["failed"]), (4, 2, 1))


class VideoTest(TmpHome):
    def test_script_follows_result(self):
        sl = video.script(sample_data())
        said = " ".join(s["say"] for s in sl)
        self.assertIn("2 tadan 2 tasi o'tdi", said)
        self.assertNotIn("Jami", said)                       # test va topilma bir songa qo'shilmaydi
        self.assertIn("hozircha chiqarmang", said)
        self.assertEqual([s["kind"] for s in sl], ["title", "tests", "off", "checks", "problem", "problem", "list", "end"])
        d = sample_data()
        d["suites"] = [{**d["suites"][1], "status": "passed"}]
        d["suites"][0]["cases"].pop()
        self.assertIn("chiqarish mumkin", video.script(d)[-1]["say"])

    def test_page_escapes_and_confines_media(self):
        (self.tmp / "run").mkdir()
        (self.tmp / "tashqi.png").write_bytes(b"\x89PNG")
        d = sample_data()
        d["suites"][0]["cases"][0].update(name="<script>x</script>", media=["../tashqi.png"])
        h = video.page(video.script(d), self.tmp / "run")
        self.assertNotIn("<script>x", h)
        self.assertNotIn("data:image", h)

    def test_ac9_no_tts_is_reported(self):
        self.assertIsNone(video.tts_conf())
        with self.assertRaises(video.VideoError):
            video.link(str(self.tmp))
        paths.config_dir().mkdir(parents=True)
        video.tts_file().write_text('model = "/yoq"\npython = "/yoq"\n')
        self.assertIsNone(video.tts_conf())


if __name__ == "__main__":
    unittest.main()
