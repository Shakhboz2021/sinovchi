import json
import os
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from helpers import TmpHome, git_repo
from sinovchi import atlas, config, paths, remember, results, study
from sinovchi import run as runner
from test_study import sh


def files(**texts):
    """{"a__b.py": matn} → xarita fayllari (`__` — papka)."""
    out = {}
    for k, v in texts.items():
        r = k.replace("__", "/").replace("_dot_", ".")
        f = study.facts(r, lambda v=v: v)
        out[r] = {"h": str(hash(v)), **({"f": f} if f else {})}
    return out


def m(d):
    return files(**{k.replace("/", "__"): v for k, v in d.items()})


class LinksTest(unittest.TestCase):
    def reach(self, d, start):
        return set(atlas.Graph(m(d)).reach([start])) - {start}

    def test_dart(self):
        d = {"pubspec.yaml": "name: app\n", "ui/pubspec.yaml": "name: ui\n", "lib/a.dart": "class A {}\n", "ui/lib/w.dart": "class W {}\n",
             "lib/b.dart": "import 'a.dart';\nimport 'package:ui/w.dart' show W;\n", "lib/c.dart": "import 'dart:io';\nexport \n  'package:app/b.dart';\npart 'c.g.dart';\n",
             "lib/c.g.dart": "part of 'c.dart';\n", "lib/z.dart": "import 'x.dart'\n    if (dart.library.io) 'a.dart';\n",
             "test/c_test.dart": "import 'package:app/c.dart';\n"}
        self.assertEqual(self.reach(d, "lib/a.dart"), {"lib/b.dart", "lib/c.dart", "lib/z.dart", "test/c_test.dart"})
        self.assertEqual(self.reach(d, "ui/lib/w.dart"), {"lib/b.dart", "lib/c.dart", "test/c_test.dart"})
        self.assertEqual(self.reach(d, "lib/c.g.dart"), {"lib/c.dart", "test/c_test.dart"})

    def test_python(self):
        d = {"src/pkg/util.py": "x = 1\n", "src/pkg/core.py": "from .util import x\n", "src/pkg/api.py": "from . import (\n    core as c,\n    other)\n",
             "tests/test_api.py": "import os, pkg.api\n", "tests/test_o.py": "import json\n"}
        self.assertEqual(self.reach(d, "src/pkg/util.py"), {"src/pkg/core.py", "src/pkg/api.py", "tests/test_api.py"})

    def test_js(self):
        d = {"package.json": '{"name": "w", "dependencies": {"react": "1", "@x/y": "1"}}', "src/a.ts": "export const a = 1\n",
             "src/b.tsx": "import React from 'react'\nimport z from '@x/y/z'\nimport { a } from './a.js'\nimport fs from 'node:fs'\n",
             "src/u/index.ts": "export * from '../b'\n", "src/c.vue": "const u = require('@/u')\n", "src/b.test.ts": "import('./c.vue')\n"}
        self.assertEqual(self.reach(d, "src/a.ts"), {"src/b.tsx", "src/u/index.ts", "src/c.vue", "src/b.test.ts"})
        self.assertFalse(atlas.Graph(m(d)).unclear)

    def test_jvm(self):
        d = {"m/src/main/java/a/S.java": "package a;\nclass S {}\n", "m/src/main/java/a/T.java": "package a;\nclass T { S s; }\n",
             "m/src/main/kotlin/b/U.kt": "package b\nimport a.T\n", "m/src/test/java/b/UTest.java": "package b;\nclass UTest { U u; }\n",
             "m/src/main/java/c/V.java": "package c;\nimport a.*;\n"}
        self.assertEqual(self.reach(d, "m/src/main/java/a/S.java"),
                         {"m/src/main/java/a/T.java", "m/src/main/java/c/V.java", "m/src/main/kotlin/b/U.kt", "m/src/test/java/b/UTest.java"})

    def test_swift(self):
        d = {"Core/Sources/Kit/Card.swift": "public struct Card {}\nprivate struct Row {}\n", "Core/Sources/Kit/CardExt.swift": "extension Card {}\n",
             "Core/Sources/Kit/Text.swift": "extension String { var x: Int { 1 } }\n", "Core/Sources/All/All.swift": "@_exported import Kit\n",
             "F/Sources/Pay/PayVM.swift": "import All\n@MainActor\nfinal class PayVM { let c: Card; enum State {} }\n",
             "F/Sources/Other/Row.swift": "struct Row { let c: Card }  // Kit import qilinmagan\n",
             "F/Sources/Pay/Doc.swift": "// PayVM haqida\nstruct Doc { @State var a = 1 }\n",
             "App/Main.swift": "import Pay\nstruct Main { let v = PayVM() }\n", "F/Tests/PayTests/PayVMTests.swift": "@testable import Pay\nfinal class PayVMTests { let v: PayVM }\n"}
        up = {"F/Sources/Pay/PayVM.swift", "App/Main.swift", "F/Tests/PayTests/PayVMTests.swift"}
        self.assertEqual(self.reach(d, "Core/Sources/Kit/Card.swift"), up | {"Core/Sources/Kit/CardExt.swift"})
        self.assertEqual(self.reach(d, "Core/Sources/Kit/CardExt.swift"), up)
        self.assertEqual(self.reach(d, "F/Sources/Other/Row.swift"), set())
        self.assertEqual(atlas.impact(m(d), m(d), ["Core/Sources/Kit/Text.swift"])["wide"], ["Core/Sources/Kit/Text.swift"])
        new = m({**d, "Core/Sources/Kit/Card.swift": "public struct Karta {}\n"})
        self.assertEqual(atlas.impact(new, m(d), ["Core/Sources/Kit/Card.swift"])["tests"], ["F/Tests/PayTests/PayVMTests.swift"])

    def test_deleted_file_still_has_impact(self):
        old = m({"a.py": "", "b.py": "import a\n", "test_b.py": "import b\n"})
        new = m({"b.py": "", "test_b.py": "import b\n"})
        self.assertEqual(atlas.impact(new, old, ["a.py", "b.py"])["tests"], ["test_b.py"])

    def test_pick_is_full_when_unsure(self):
        base = {"a.py": "", "test_a.py": "import a\n", "test_z.py": ""}
        self.assertEqual(atlas.pick(m(base), m(base), ["a.py", "README.md"], atlas.PY), (["test_a.py"], ""))
        for bad in ("conftest.py", "data.json", "pyproject.toml", "native.c", "x.js"):
            self.assertIsNone(atlas.pick(m(base), m(base), [bad], atlas.PY)[0], bad)

    def test_unclear_import_depends_on_everything(self):
        """Dinamik import qiladigan faylga yetadigan test hech qachon tushib qolmaydi; yetmaydigani tanlanmaydi."""
        d = m({"a.py": "", "p.py": "import importlib\nimportlib.import_module(n)\n", "test_a.py": "import a\n", "test_p.py": "import p\n", "test_z.py": ""})
        self.assertEqual(atlas.pick(d, d, ["a.py"], atlas.PY)[0], ["test_a.py", "test_p.py"])
        self.assertEqual(atlas.pick(d, d, ["test_z.py"], atlas.PY)[0], ["test_z.py"])      # bitta test o'zgarsa — faqat o'zi
        for src in ("import x from 'mystery/y'\n", "require(name)\n", "import(`./${n}`)\n"):
            js = m({"package.json": "{}", "a.js": "", "p.js": src, "p.test.js": "import './p'\n", "z.test.js": ""})
            self.assertEqual(atlas.pick(js, js, ["a.js"], atlas.JS)[0], ["p.test.js"], src)

    def test_files_loaded_by_the_test_tool(self):
        """conftest.py ishlatadigan modul o'zgarsa — uning ostidagi hamma test."""
        d = m({"db.py": "", "tests/conftest.py": "import db\n", "tests/test_a.py": "", "tests/x/test_b.py": "", "other/test_c.py": ""})
        self.assertEqual(atlas.pick(d, d, ["db.py"], atlas.PY)[0], ["tests/conftest.py", "tests/test_a.py", "tests/x/test_b.py"])
        d = m({"lib/f.dart": "", "test/flutter_test_config.dart": "import '../lib/f.dart';\n", "test/a_test.dart": ""})
        self.assertIn("test/a_test.dart", atlas.pick(d, d, ["lib/f.dart"], atlas.DART)[0])
        d = m({"package.json": "{}", "src/api.ts": "", "src/setupTests.ts": "import './api'\n", "src/a.test.ts": ""})
        self.assertIn("src/a.test.ts", atlas.pick(d, d, ["src/api.ts"], atlas.JS)[0])


class FolderTest(TmpHome):
    def setUp(self):
        super().setUp()
        self.r = git_repo(self.tmp / "shop", ignore=("build/", "local.properties", "gen/", "*.log")).resolve()
        (self.r / "a.py").write_text("def f(x):\n    return x\n")
        (self.r / "b.py").write_text("import a\n")
        (self.r / "test_b.py").write_text("import b\n\ndef test_b():\n    assert b.a.f(1) == 1\n")
        (self.r / "test_c.py").write_text("def test_c():\n    assert True\n")
        self.d = self.r / ".sinovchi"

    def study(self, *more):
        code, out = sh("study", *(more or (str(self.r),)))
        self.assertEqual(code, 0, out)
        return json.loads((study.profile_dir("shop") / "profile.json").read_text()), out

    def status(self):
        return subprocess.run(["git", "-C", str(self.r), "status", "--porcelain", "-uall"], capture_output=True, text=True).stdout

    def test_ac1_hidden_from_git(self):
        before = self.status()
        self.study()
        self.assertTrue((self.d / "index.json").is_file() and (self.d / "context.md").is_file())
        self.assertEqual(self.status(), before)

    def test_ac2_only_changed_is_read_and_result_is_the_same(self):
        self.study()
        (self.r / "a.py").write_text("def f(x):\n    if x:\n        return 1\n    return x\n")
        d, _ = self.study()
        self.assertEqual((d["memory"]["read"], d["memory"]["changed"]), (1, 1))
        full, _ = self.study("-p", "shop")
        self.assertEqual(full["memory"]["read"], full["memory"]["total"])
        self.assertEqual(full["profile"], d["profile"])

    def test_touch_does_not_count(self):
        self.study()
        os.utime(self.r / "a.py", (1, 1))
        self.assertTrue(self.study()[0]["memory"]["cached"])

    def test_ac3_ignored_by_git(self):
        (self.r / "build").mkdir()
        (self.r / "gen").mkdir()
        self.study()
        for f, n in (("local.properties", 1), ("gen/x.py", 1), ("build/y.py", 0), ("z.log", 0)):
            (self.r / f).write_text("k = 1\n")
            self.assertEqual(self.study()[0]["memory"]["changed"], n, f)

    def test_ac4_impact_in_context(self):
        self.study()
        (self.r / "a.py").write_text("def f(x):\n    return 2\n")
        d, out = self.study()
        i = d["memory"]["impact"]
        self.assertEqual((i["changed"], i["affected"], i["tests"]), (1, 1, 1))
        text = (self.d / "context.md").read_text()
        self.assertIn("### Tegishli testlar (1)\n- test_b.py", text)
        self.assertIn("1 o'zgargan fayl", out)
        code, out = sh("map", "-p", "shop", "--impact", "a.py")
        self.assertEqual(code, 0)
        self.assertIn("- b.py", out)
        self.assertEqual(sh("map", "-p", "shop", "--impact", "yoq.py")[0], 2)

    def test_ac7_secrets_and_export(self):
        mark = "maxfiy" + "-qiymat-777"
        (self.r / ".env").write_text("T=" + mark + "\n")
        (self.r / "local.properties").write_text("k=" + mark + "\n")
        self.study()
        f = self.tmp / "ulash"
        self.assertEqual(sh("map", "-p", "shop", "--export", str(f))[0], 0)
        f = self.tmp / "ulash.sinovchi"
        for x in [f, *self.d.iterdir(), *[x for x in paths.data_dir().rglob("*") if x.is_file()]]:
            self.assertNotIn(mark, x.read_text(), x)
        d = json.loads(f.read_text())
        self.assertNotIn(".env", json.dumps(d["files"]))
        self.assertNotIn("local.properties", json.dumps(d["files"]))
        self.assertNotIn(str(self.r), f.read_text())
        code, out = sh("map", str(f))
        self.assertEqual(code, 0)
        self.assertIn("shop (source)", out)
        (self.tmp / "begona.sinovchi").write_text("boshqa narsa")
        self.assertEqual(sh("map", "-p", "shop", "--export", str(self.tmp / "begona.sinovchi"))[0], 2)
        self.assertEqual(sh("map", str(self.tmp / "begona.sinovchi"))[0], 2)
        self.assertEqual(sh("study", str(f))[0], 2)

    def test_ac8_foreign_or_broken_is_not_trusted(self):
        self.study()
        f = self.d / "index.json"
        d = json.loads(f.read_text())
        d["files"]["README.md"]["f"] = {"sum": "SOXTA"}
        f.write_text(json.dumps(d))
        got, _ = self.study()
        self.assertEqual(got["memory"]["read"], got["memory"]["total"])
        self.assertNotIn("SOXTA", (self.d / "context.md").read_text())
        f.write_text("{buzuq")
        self.study()

    def test_ac8_symlink_and_tracked(self):
        out = self.tmp / "tashqari"
        out.mkdir()
        self.d.symlink_to(out)
        d, _ = self.study()
        self.assertEqual(list(out.iterdir()), [])
        self.assertTrue(any("yozib bo'lmaydi" in n for n in d["notes"]))
        self.assertTrue(self.study()[0]["memory"]["cached"])
        self.d.unlink()
        self.d.mkdir()
        (self.d / "x").write_text("ularniki")
        subprocess.run(["git", "-C", str(self.r), "add", "-f", ".sinovchi/x"], check=True)
        self.study()
        self.assertEqual([x.name for x in self.d.iterdir()], ["x"])

    def test_code_outside_inner_packages_is_covered(self):
        r = git_repo(self.tmp / "ios").resolve()
        for f, t in (("Core/Package.swift", "// swift-tools-version:5.9\n"), ("Core/Sources/Kit/A.swift", "public struct Alpha {}\n"),
                     ("App/Main.swift", "import Kit\nstruct Main { let a: Alpha }\n")):
            (r / f).parent.mkdir(parents=True, exist_ok=True)
            (r / f).write_text(t)
        self.assertEqual(sh("study", str(r))[0], 0)
        self.assertTrue((r / ".sinovchi" / "index.json").is_file())
        self.assertIn("- App/Main.swift", sh("map", "-p", "ios", "--impact", "Core/Sources/Kit/A.swift")[1])
        w = self.tmp / "ish"                             # har biri alohida git repo — umumiy ildiz qo'shilmaydi
        for n in ("a", "b"):
            (git_repo(w / n) / "pyproject.toml").write_text('[project]\nname = "x"\n')
        self.assertEqual(sh("study", str(w))[0], 0)
        self.assertEqual(sorted(p.name for p in w.iterdir()), ["a", "b"])

    def test_read_only_folder(self):
        if os.geteuid() == 0:
            self.skipTest("root")
        self.r.chmod(stat.S_IRUSR | stat.S_IXUSR)
        try:
            self.assertEqual(self.study()[0]["memory"]["changed"], None)
        finally:
            self.r.chmod(0o755)

    def test_ac9_file_target(self):
        f = self.tmp / "sozlama.json"
        f.write_text("{}")
        self.assertEqual(sh("test", str(f), "--name", "bitta")[0], 0)
        s = self.tmp / "sozlama.json.sinovchi"
        d = json.loads(s.read_text())
        self.assertTrue(d["same_since_run"] and d["last_run"]["status"] and d["context"])
        f.write_text('{"a": 1}')
        self.assertEqual(sh("study", "-p", "bitta")[0], 0)
        self.assertFalse(json.loads(s.read_text())["same_since_run"])
        self.assertIn("sozlama", sh("map", str(s))[1])


class ChangedRunTest(TmpHome):
    """`run --changed` — soxta pytest bilan: qaysi fayllar berilganini yozib qoladi."""

    def setUp(self):
        super().setUp()
        self.r = git_repo(self.tmp / "shop").resolve()
        for n, t in (("a.py", "x = 1\n"), ("b.py", "import a\n"), ("test_b.py", "import b\n"), ("test_c.py", "y = 1\n"), ("test_d.py", "y = 1\n"), ("s.json", "{}")):
            (self.r / n).write_text(t)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.fake = self.bin / "pytest"
        self.fake.write_text(f"#!{sys.executable}\n" + """import sys, pathlib
here = pathlib.Path(__file__).parent
bad = (here / "bad").read_text().split() if (here / "bad").exists() else []
fs = sys.argv[1:] or sorted(p.name for p in pathlib.Path(".").glob("test_*.py"))
(here / "ran").write_text(" ".join(fs))
for f in fs:
    print(f"{f}::test_x " + ("FAILED" if f in bad else "PASSED") + " [ 10%]")
sys.exit(1 if set(bad) & set(fs) else 0)
""")
        self.fake.chmod(0o755)
        f = paths.project_config("shop")
        f.parent.mkdir(parents=True)
        f.write_text(config.dumps({"project": {"name": "shop"}, "repos": {"shop": {"path": str(self.r), "stack": "python"}},
                                   "kinds": {"be.unit": {"repo": "shop", "cmd": [str(self.fake)], "parser": "pytest"}}}))

    def run_(self, changed=True):
        (self.bin / "ran").unlink(missing_ok=True)
        run, d, data = runner.run(config.load(paths.project_config("shop")), changed=changed)
        ran = (self.bin / "ran").read_text().split() if (self.bin / "ran").exists() else None
        return ran, next(s for s in data["suites"] if s["kind"] == "be.unit"), data, d

    ALL = ["test_b.py", "test_c.py", "test_d.py"]

    def test_ac5_only_affected(self):
        self.assertEqual(self.run_()[0], self.ALL)       # hali to'liq yurmagan
        (self.r / "a.py").write_text("x = 2\n")
        ran, s, data, d = self.run_()
        self.assertEqual(ran, ["test_b.py"])
        self.assertTrue(s["message"].startswith("qisman: 1/3"))
        from sinovchi import report
        self.assertEqual(report.verdict(data)[0], "conditional")
        self.assertEqual(data["regression"]["removed_tests"], 0)
        self.assertEqual(self.run_()[0], ["test_b.py"])  # asos — to'liq yugurish, qismani emas
        self.run_(changed=False)
        ran, s, data, _ = self.run_()
        self.assertIsNone(ran)
        self.assertEqual(s["status"], "not_applicable")

    def test_ac5_failed_before_runs_again(self):
        (self.bin / "bad").write_text("test_c.py")
        self.run_(changed=False)
        (self.r / "a.py").write_text("x = 2\n")
        self.assertEqual(self.run_()[0], ["test_b.py", "test_c.py"])

    def test_partial_is_not_a_baseline(self):
        (self.bin / "bad").write_text("test_c.py")
        first = self.run_(changed=False)[2]["run_id"]
        (self.r / "test_d.py").write_text("y = 2\n")
        self.run_()
        data = self.run_(changed=False)[2]
        self.assertEqual(data["regression"]["baseline"], first)
        self.assertEqual(data["regression"]["new_failures"], [])

    def test_ac6_full_when_unsure(self):
        self.run_(changed=False)
        (self.r / "s.json").write_text("[]")
        self.assertEqual(self.run_()[0], self.ALL)
        f = paths.project_config("shop")
        f.write_text(f.read_text().replace('parser = "pytest"', 'parser = "pytest"\nenv = { A = "1" }'))
        (self.r / "a.py").write_text("x = 3\n")
        self.assertEqual(self.run_()[0], self.ALL)

    def test_run_id_is_not_masked(self):
        rid = "20261224-083537"                          # 14 raqami karta tekshiruvidan (Luhn) o'tadi
        d = paths.runs_dir("shop") / rid
        d.mkdir(parents=True)
        with mock.patch.object(runner, "new_run_dir", return_value=(rid, d)):
            self.run_(changed=False)
        self.assertIn(rid, (self.r / ".sinovchi" / "last-run.md").read_text())
        (self.r / "a.py").write_text("x = 2\n")
        self.assertIn(rid, self.run_()[1]["message"])

    def test_last_run_note_and_old_bases(self):
        (self.bin / "bad").write_text("test_c.py")
        for _ in range(3):
            data = self.run_(changed=False)[2]
        t = (self.r / ".sinovchi" / "last-run.md").read_text()
        self.assertIn("test_c.py", t)
        self.assertEqual([x.stem for x in remember._bases("shop").iterdir()], [data["run_id"]])
        self.assertEqual(results.check(data), [])


class ChangedUnittestTest(TmpHome):
    """`python -m unittest discover` — haqiqiy vosita bilan."""

    def test_ac3(self):
        r = git_repo(self.tmp / "shop").resolve()
        (r / "tests" / "sub").mkdir(parents=True)
        (r / "tests" / "sub" / "__init__.py").write_text("")
        t = "import unittest\nimport {0}\n\n\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertTrue({0}.V)\n"
        for n, x in (("a.py", "V = 1\n"), ("b.py", "V = 1\n"), ("tests/helper.py", "import a\nV = a.V\n"), ("tests/test_a.py", t.format("helper")),
                     ("tests/test_b.py", t.format("b")), ("tests/sub/test_s.py", t.format("a"))):
            (r / n).write_text(x)
        f = paths.project_config("shop")
        f.parent.mkdir(parents=True)

        def write(*more):
            f.write_text(config.dumps({"project": {"name": "shop"}, "repos": {"shop": {"path": str(r), "stack": "python"}}, "kinds": {"be.unit": {
                "repo": "shop", "cmd": [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v", *more], "parser": "unittest",
                "env": {"PYTHONDONTWRITEBYTECODE": "1"}}}}))

        def go(changed=True):
            s = next(s for s in runner.run(config.load(f), changed=changed)[2]["suites"] if s["kind"] == "be.unit")
            return {c["classname"]: c["status"] for c in s["cases"]}, s["message"]
        write()
        self.assertEqual(go()[0], dict.fromkeys(("test_a.T", "test_b.T", "sub.test_s.T"), "passed"))
        (r / "a.py").write_text("V = 0\n")
        got, msg = go()
        self.assertEqual(got, dict.fromkeys(("test_a.T", "sub.test_s.T"), "failed"))
        self.assertTrue(msg.startswith("qisman: 2/3"), msg)
        go(changed=False)
        (r / "a.py").write_text("V = 1\n")
        (r / "b.py").write_text("V = 2\n")
        self.assertEqual(len(go()[0]), 3)
        go(changed=False)
        (r / "b.py").write_text("V = 3\n")
        self.assertEqual(set(go()[0]), {"test_b.T"})
        write("-p", "test_[ab].py")                      # naqsh tushuniladi: undan tashqaridagi test qo'shilmaydi
        go(changed=False)
        (r / "a.py").write_text("V = 5\n")
        self.assertEqual(set(go()[0]), {"test_a.T"})
        write("--locals")                                # notanish bayroq — to'liq
        go(changed=False)
        (r / "b.py").write_text("V = 4\n")
        self.assertEqual(len(go()[0]), 3)


if __name__ == "__main__":
    unittest.main()
