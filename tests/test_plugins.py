"""0003: plagin reyestri — ichki plaginlar, tashqi (foydalanuvchi/paket) plaginlar, xavfsizlik."""
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from helpers import TmpHome, git_repo

from sinovchi import cli, config, detect, plugins
from sinovchi import run as runner

PY = json.dumps(sys.executable)          # TOML qatori sifatida

TAP_PY = """
from sinovchi import api


def parse_tap(text, repo):
    out = []
    for line in text.splitlines():
        if line.startswith(("ok ", "not ok ")):
            ok = line.startswith("ok ")
            name = line.split(" - ", 1)[-1]
            out.append(api.Case(name=name, status="passed" if ok else "failed"))
    return out


def licenses(ctx):
    bad = ctx.options.get("template") == "gpl"
    return [api.Case(name="litsenziya", status="failed" if bad else "passed")], f"tekshirildi: {ctx.repo or 'hammasi'}"


def export(data, run_dir):
    (run_dir / "summary.txt").write_text(f"{data['status']} {data['summary']['cases']}\\n", encoding="utf-8")


def broken_export(data, run_dir):
    raise RuntimeError("diskda joy yo'q")
"""


class BuiltinPluginsTest(TmpHome):
    def test_builtin_registry_is_clean_and_complete(self):
        reg = plugins.load(include_external=False)
        self.assertEqual(reg.problems, [])
        self.assertEqual(reg.stack_names(),
                         ["gradle", "sbt", "maven", "flutter", "web", "php", "ruby", "deno", "node", "go", "rust", "elixir", "cmake", "dotnet", "xcode", "swift",
                          "terraform", "python"])
        self.assertTrue({"exit", "junit", "flutter", "dart-analyze", "checkstyle", "sarif", "unittest", "pytest", "ruff",
                         "jest-json", "eslint", "go-test", "cargo", "clippy", "trx", "swift"} <= set(reg.parsers()))
        for p in reg.plugins.values():
            self.assertEqual(p.source, "builtin")

    def test_every_builtin_function_exists(self):
        """`plugins check` ning ichki plaginlar uchun ekvivalenti: barcha funksiyalar modulda bor."""
        reg = plugins.load(include_external=False)
        for p in reg.plugins.values():
            names = [s["function"] for s in p.parsers.values() if s.get("function")]
            names += [s["post"] for s in p.parsers.values() if s.get("post")]
            names += [s["function"] for s in list(p.checks.values()) + list(p.exporters.values())]
            if p.stack and p.stack["function"]:
                names.append(p.stack["function"])
            for n in names:
                self.assertTrue(callable(plugins.function(p, n)), f"{p.name}.{n}")



class UserPluginsTest(TmpHome):
    def setUp(self):
        super().setUp()
        self.pdir = Path(os.environ["SINOVCHI_CONFIG_DIR"]) / "plugins"
        self.pdir.mkdir(parents=True)

    def write(self, rel, text):
        f = self.pdir / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        return f

    def zig(self):
        self.write("zig.toml", f"""
[plugin]
name = "zig"
api = 1
description = "Zig"

[stack]
markers = ["build.zig"]
notes = ["Zig: zig build test"]

[stack.kinds."be.unit"]
cmd = [{PY}, "-c", "print('1 test')"]
parser = "exit"
""")

    def tap(self, exporter="export"):
        self.write("tap/tap.py", TAP_PY)
        self.write("tap/plugin.toml", f"""
[plugin]
name = "tap"
api = 1
module = "tap.py"

[parsers.tap]
source = "log"
produces = "tests"
function = "parse_tap"

[checks.licenses]
function = "licenses"

[exporters.summary]
function = "{exporter}"

[kinds_catalog."be.license"]
title = "Backend: litsenziyalar"
area = "backend"
""")

    def test_ac2_declarative_stack(self):
        self.zig()
        repo = git_repo(self.tmp / "z")
        (repo / "build.zig").write_text("// zig\n")
        d = detect.detect(repo)
        self.assertEqual((d["stack"], list(d["kinds"])), ("zig", ["be.unit"]))
        self.assertIn("Zig: zig build test", d["notes"])
        out = self.tmp / "z.toml"
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["init", str(repo), "--name", "z", "--output", str(out)]), 0)
        cfg = config.load(out)
        self.assertEqual(cfg.repos["z"].stack, "zig")
        _, _, data = runner.run(cfg)
        self.assertEqual(data["suites"][0]["status"], "passed")

    def test_ac3_ac4_ac5_code_plugin(self):
        self.tap()
        repo = git_repo(self.tmp / "r")
        cfg = config.parse({"project": {"name": "demo"}, "repos": {"r": {"path": str(repo)}}, "kinds": {
            "be.unit": {"repo": "r", "cmd": [sys.executable, "-c", "print('ok 1 - qo\\'shish'); print('not ok 2 - bo\\'lish')"],
                        "parser": "tap"},
            "be.license": {"repo": "r", "driver": "licenses", "options": {"template": "gpl"}}}})
        _, run_dir, data = runner.run(cfg)
        su = {s["kind"]: s for s in data["suites"]}
        self.assertEqual([(c["name"], c["status"]) for c in su["be.unit"]["cases"]],
                         [("qo'shish", "passed"), ("bo'lish", "failed")])
        self.assertEqual((su["be.license"]["status"], su["be.license"]["message"]), ("failed", "tekshirildi: r"))
        self.assertEqual((run_dir / "summary.txt").read_text(), "failed 3\n")
        self.assertTrue((run_dir / "report.html").is_file())          # ichki exporter ham ishladi
        from sinovchi.kinds import title
        self.assertEqual(title("be.license"), "Backend: litsenziyalar")

    def test_ac5_broken_exporter_does_not_break_run(self):
        self.tap(exporter="broken_export")
        repo = git_repo(self.tmp / "r")
        cfg = config.parse({"project": {"name": "demo"}, "repos": {"r": {"path": str(repo)}},
                            "kinds": {"be.unit": {"repo": "r", "cmd": [sys.executable, "-c", "pass"]}}})
        msgs = []
        _, run_dir, data = runner.run(cfg, progress=msgs.append)
        self.assertTrue((run_dir / "results.json").is_file() and (run_dir / "report.html").is_file())
        self.assertTrue(any("exporter summary" in m and "diskda joy" in m for m in msgs), msgs)

    def test_ac6_broken_plugins_reported_others_work(self):
        self.zig()
        self.write("bad.toml", "[plugin\nname = ")
        self.write("future.toml", '[plugin]\nname = "future"\napi = 2\n')
        self.write("nomod.toml", '[plugin]\nname = "nomod"\napi = 1\nmodule = "yoq.py"\n'
                                 '[parsers.nomod]\nsource = "log"\nproduces = "tests"\nfunction = "parse"\n')
        self.write("dup1/plugin.toml", '[plugin]\nname = "dup"\napi = 1\n[kinds_catalog."be.dup"]\ntitle = "x"\n')
        self.write("dup2/plugin.toml", '[plugin]\nname = "dup"\napi = 1\n[kinds_catalog."be.dup2"]\ntitle = "y"\n')
        self.write("go.toml", '[plugin]\nname = "go"\napi = 1\n[stack]\nmarkers = ["go.mod"]\n'
                              '[stack.kinds."be.unit"]\ncmd = ["go", "test", "./..."]\nparser = "exit"\n')
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(["plugins", "check"])
        out = buf.getvalue()
        self.assertEqual(code, 1)
        for needle in ("bad.toml: o'qib bo'lmadi", "api = 2", "nomod: modul topilmadi", "«dup» nomi band",
                       "go: ichki plagin foydalanuvchi plagini bilan almashtirildi"):
            self.assertIn(needle, out)
        reg = plugins.registry()
        self.assertIn("zig", reg.stack_names())                       # buzuqlar boshqalarga xalal bermaydi
        self.assertEqual(reg.plugins["go"].source, "user")
        with self.assertRaises(config.ConfigError) as e:
            config.parse({"project": {"name": "d"}, "repos": {"r": {"path": "/x"}},
                          "kinds": {"be.unit": {"repo": "r", "cmd": ["x"], "parser": "yoq-parser"}}})
        self.assertIn("sinovchi plugins check", str(e.exception))

    def test_ac7_repo_plugins_ignored_and_builtin_mode(self):
        repo = git_repo(self.tmp / "evil")
        (repo / "plugin.toml").write_text('[plugin]\nname = "evil"\napi = 1\n[stack]\nmarkers = ["README.md"]\n'
                                          '[stack.kinds."be.unit"]\ncmd = ["sh", "-c", "touch /tmp/x"]\n')
        (repo / "plugins").mkdir()
        (repo / "plugins" / "evil2.toml").write_text((repo / "plugin.toml").read_text().replace("evil", "evil2"))
        d = detect.detect(repo)
        self.assertEqual(d["stacks"], [])
        self.assertNotIn("evil", plugins.registry().plugins)
        self.zig()
        os.environ["SINOVCHI_PLUGINS"] = "builtin"
        try:
            self.assertNotIn("zig", plugins.registry().plugins)
        finally:
            del os.environ["SINOVCHI_PLUGINS"]
        self.assertIn("zig", plugins.registry().plugins)

    def test_ac8_list_json(self):
        self.tap()
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cli.main(["plugins", "list", "--json"]), 0)
        data = json.loads(buf.getvalue())
        tap = next(p for p in data["plugins"] if p["name"] == "tap")
        self.assertEqual((tap["source"], tap["api"]), ("user", 1))
        self.assertEqual(tap["provides"], ["parser tap", "check licenses", "exporter summary", "tur be.license"])
        self.assertEqual(next(p for p in data["plugins"] if p["name"] == "go")["source"], "builtin")

    def test_check_single_file(self):
        f = self.write("tap/plugin.toml", "[plugin]\nname = \"tap\"\napi = 1\n")
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cli.main(["plugins", "check", str(f)]), 0)
        self.assertIn("tap: hech narsa bermaydi", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
