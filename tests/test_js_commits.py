"""0024: JavaScript/TypeScript loyihada commit. Haqiqiy git va Node; Jest va Vitest `SINOVCHI_TEST_JS` papkasida o'rnatilgan bo'lsa ular ham."""
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from sinovchi import cli, commits, config, lines, packages, paths
from test_commits import Repo

SAMPLES = Path(os.environ.get("SINOVCHI_TEST_JS") or "/yoq")
CART = "const twice = require('twice');\nexports.total = (p, n) => {\n  return twice(p) / 2 * n;\n};\nexports.refund = (paid) => {\n  return paid;\n};\n"
TEST = "const { test } = require('node:test');\nconst assert = require('node:assert');\nconst cart = require('../cart');\ntest('total', () => assert.equal(cart.total(2, 3), 6));\n"
LOCK = {"name": "shop", "lockfileVersion": 3, "packages": {"": {}, "node_modules/twice": {"version": "1.0.0"}}}


class Js(Repo):
    CMD, PARSER = ["node", "--test"], "exit"

    def start(self, files, cmd=None, parser=None):
        f = paths.project_config("shop")
        f.write_text(f'[project]\nname = "shop"\n[repos.app]\npath = {json.dumps(str(self.app))}\nstack = "node"\n[kinds."be.unit"]\nrepo = "app"\n'
                     f'cmd = {json.dumps(cmd or self.CMD)}\nparser = "{parser or self.PARSER}"\nrequires = ["node_modules"]\n', encoding="utf-8")
        self.cfg = config.load(f)
        return self.commit("js", {".gitignore": "node_modules/\n.env\n", **files})


@unittest.skipUnless(shutil.which("node"), "node yo'q")
class NodeTest(Js):
    def setUp(self):
        super().setUp()
        self.install()
        self.start({"package.json": json.dumps({"name": "shop", "dependencies": {"twice": "1.0.0"}}), "package-lock.json": json.dumps(LOCK), "cart.js": CART, "test/cart.test.js": TEST})

    def install(self, at="node_modules", version="1.0.0"):
        m = self.app / at
        (m / "twice").mkdir(parents=True, exist_ok=True)
        (m / "twice/index.js").write_text("module.exports = (x) => x * 2;\n", encoding="utf-8")
        (m / ".package-lock.json").write_text(json.dumps({"packages": {"node_modules/twice": {"version": version}}}), encoding="utf-8")

    def test_ac1_ac2_verdicts(self):
        self.commit("teng", {"cart.js": CART.replace("/ 2 * n", "* n / 2")})
        e = self.check()
        self.assertEqual((e["verdict"], e["lines"]["ran"], e["lines"]["total"], e["packages"], e["missing"]), ("buzmadi", 1, 1, "", []))
        self.commit("tiyin", {"cart.js": CART.replace("/ 2 * n", "* n / 2").replace("return paid", "return paid * 100")})
        e = self.check()
        self.assertEqual((e["verdict"], e["why"]), ("tekshirilmagan", ["o'zgargan satr testda yurgani ko'rinmadi: cart.js:6"]))
        self.commit("buz", {"cart.js": CART.replace("/ 2 * n", "/ 2")})
        self.assertEqual(self.check()["verdict"], "buzdi")
        self.assertEqual(self.left(), [])

    def test_suite_failing_before_hides_a_new_failure(self):
        old = "require('node:test').test('eski', () => { throw new Error('eski'); });\n"
        self.commit("yiqilgan", {"test/old.test.js": old})
        self.commit("buz", {"cart.js": CART.replace("/ 2 * n", "/ 2")})
        e = self.check()
        self.assertEqual((e["verdict"], len(e["still"]), len(e["why"])), ("tekshirilmagan", 1, 1))
        self.assertIn("ota commit'da ham yiqilgan, testlari esa alohida ko'rinmaydi", e["why"][0])
        self.commit("tuzat", {"cart.js": CART, "test/old.test.js": ""})
        self.assertEqual(self.check()["verdict"], "buzmadi")

    def test_only_deleted_lines_in_a_file_that_ran(self):
        test = TEST.replace("require('../cart')", "require(['..', 'cart'].join('/'))")      # importdan ko'rinmaydi
        self.commit("yashirin", {"test/cart.test.js": test, "cart.js": "let x = 1;\n" + CART, "idle.js": "exports.a = 1;\nexports.b = 2;\n"})
        self.commit("ochir", {"cart.js": CART})
        e = self.check()
        self.assertEqual((e["verdict"], e["why"], e["lines"]["deleted"]), ("buzmadi", [], ["cart.js"]))
        self.commit("yurmagan", {"idle.js": "exports.a = 1;\n"})
        self.assertEqual(self.check()["why"], ["o'zgargan kodga bog'langan test importlardan topilmadi: idle.js"])

    def test_ac3_original_modules_are_not_written(self):
        dirty = TEST + "require('node:fs').writeFileSync(require('node:path').join(__dirname, '../node_modules/twice/index.js'), 'module.exports = 1');\n"
        self.commit("yoz", {"test/cart.test.js": dirty})
        self.assertEqual(self.check()["verdict"], "buzmadi")
        self.assertIn("x * 2", (self.app / "node_modules/twice/index.js").read_text(encoding="utf-8"))

    def test_ac4_other_packages(self):
        new = json.dumps({"name": "shop", "dependencies": {"twice": "2.0.0"}})
        self.commit("paket", {"package.json": new})
        self.git("checkout", "-q", "HEAD~1")
        e = self.check("main")
        self.assertEqual(e["verdict"], "tekshirilmagan")
        self.assertIn("bu commit'niki emas, farqi: package.json", e["why"][0])
        self.git("checkout", "-q", "main")
        self.assertEqual(self.check("main")["verdict"], "buzmadi")               # paketlar mos kelgach, eski hukm qayta ishlatilmaydi

    def test_ac4_script_change_is_not_a_package_change(self):
        self.commit("skript", {"package.json": json.dumps({"name": "shop", "version": "2", "scripts": {"a": "b"}, "dependencies": {"twice": "1.0.0"}})})
        self.git("checkout", "-q", "HEAD~1")
        self.assertEqual(self.check("main")["packages"], "")

    def test_ac4_npm_ci_was_not_run(self):
        self.install(version="0.9.0")
        self.commit("next", {"cart.js": CART + "\n"})
        self.assertIn("lock fayldan farq qiladi (twice)", self.check()["why"][0])

    def test_ac5_link_back_to_the_folder(self):
        (self.app / "node_modules/self").symlink_to(self.app / "test")
        self.commit("next", {"cart.js": CART + "\n"})
        self.assertIn("havola bor: node_modules/self", self.check()["why"][0])

    def test_ac5_relative_link_works(self):
        (self.app / "node_modules/self").symlink_to("../test")
        self.commit("next", {"cart.js": CART + "\n"})
        self.assertEqual(self.check()["packages"], "")

    def test_ac6_workspace(self):
        self.install("libs/a/node_modules")
        self.commit("ws", {"libs/a/a.js": "module.exports = require('twice');\n", "test/a.test.js": "const { test } = require('node:test');\nconst a = require('../libs/a/a');\ntest('a', () => { if (a(2) !== 4) throw 1; });\n"})
        self.assertEqual(self.check()["verdict"], "buzmadi")
        self.assertEqual(packages.folders(self.app, commits.git), ["libs/a/node_modules", "node_modules"])

    def test_ac7_no_copy_on_write(self):
        def plain(src, dst):
            with mock.patch.object(packages.sys, "platform", "boshqa"), mock.patch.object(packages.shutil, "which", return_value=None):
                return packages._copy(src, dst)
        (self.app / "node_modules/link").symlink_to("twice")
        self.assertEqual(plain(self.app / "node_modules", self.tmp / "a"), "")
        self.assertTrue((self.tmp / "a/link").is_symlink())
        self.assertTrue((self.tmp / "a/twice/index.js").is_file())
        with mock.patch.object(packages, "PLAIN_LIMIT", 10):
            self.assertIn("1 GB dan katta", plain(self.app / "node_modules", self.tmp / "b"))
        self.assertFalse((self.tmp / "b").exists())

    def test_ac7_copy_failure_is_told(self):
        self.commit("next", {"cart.js": CART + "\n"})
        with mock.patch.object(packages, "_copy", return_value="joy yetmadi"):
            self.assertIn("ko'chirilmadi: joy yetmadi", self.check()["why"][0])

    def test_note_when_tests_do_not_need_the_packages(self):
        f = paths.project_config("shop")
        f.write_text(f.read_text(encoding="utf-8").replace('requires = ["node_modules"]\n', ""), encoding="utf-8")
        self.cfg = config.load(f)
        self.install(version="0.9.0")
        self.commit("hujjat", {"README.md": "x\n", "cart.js": CART.replace("const twice = require('twice');", "const twice = (x) => x * 2;")})
        self.check()
        self.commit("yana", {"README.md": "y\n"})
        e = self.check()
        self.assertEqual(e["verdict"], "buzmadi")
        self.assertTrue(any("nusxaga ko'chirilmadi" in x for x in cli._verdict_lines(e)))

    def test_source_changed_while_loading_is_not_measured(self):
        hook = "const m = require('node:module');\nconst old = m._extensions['.js'];\nm._extensions['.js'] = (mod, f) => f.endsWith('cart.js') ? mod._compile('/* babel */' + require('node:fs').readFileSync(f, 'utf8'), f) : old(mod, f);\n"
        self.start({"hook.js": hook}, cmd=["node", "-r", "./hook.js", "--test"])
        self.commit("teng", {"cart.js": CART.replace("/ 2 * n", "* n / 2")})
        e = self.check()
        self.assertEqual((e["verdict"], e["lines"]["total"], e["lines"]["unmeasured"]), ("buzmadi", 0, ["cart.js: qamrov hisoboti yozilmadi yoki fayl yurishdan oldin o'zgartirilgan"]))

    def test_types_only_file(self):
        self.commit("tur", {"types.d.ts": "export interface A { a: number }\n"})
        self.assertEqual(self.check()["verdict"], "buzmadi")

    def test_env_file_is_still_left_out(self):
        (self.app / ".env").write_text("A=1\n", encoding="utf-8")
        self.commit("env", {"test/env.test.js": "const { test } = require('node:test');\ntest('env', () => { if (require('node:fs').existsSync('.env')) throw 1; });\n"})
        self.assertEqual(self.check()["verdict"], "buzmadi")


class V8Test(unittest.TestCase):
    def test_own_coverage_flags_are_left_alone(self):
        k = config.KindConf(id="be.unit", repo="app", cmd=["npx", "jest", "--coverage"])
        self.assertEqual(lines._js_plug(k, Path("/yoq"), Path("/yoq")), (None, "buyruqda o'z qamrov sozlamasi bor"))

    def test_used_needs_a_line_that_ran(self):
        for f, no, yes in (("a.ts", ("s", 1, 0, 1, 9, False), ("s", 2, 0, 2, 9, True)), ("a.go", (1, 1, False, "l"), (2, 2, True, "l"))):
            ext = f[1:] if f.endswith(".go") else ".js"
            self.assertEqual([lines.used(f, {ext: {f: m}}) for m in (set(), {no}, {no, yes})], [False, False, True])
        self.assertEqual([lines.used("a.py", x) for x in ({}, {".py": {"a.py": {(1, 1, "f")}}})], [False, True])

    def test_unfinished_record_is_skipped(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "v8").mkdir()
            (Path(d) / "v8/coverage-1.json").write_text('{"result": [', encoding="utf-8")
            self.assertEqual(lines._js_read(Path(d), Path(d)), {})

    def test_changed_source_is_not_trusted(self):
        with self.assertRaises(ValueError):
            lines._v8("abc\n", [{"functionName": "", "ranges": [{"startOffset": 0, "endOffset": 90, "count": 1}]}])

    def test_utf16_offsets(self):
        text = "// 😀 so'm\nlet a = 1;\n"
        n = len(text.encode("utf-16-le")) // 2
        self.assertEqual(lines.js(text, [1, 2], lines._v8(text, [{"functionName": "", "ranges": [{"startOffset": 0, "endOffset": n, "count": 1}]}])).ran, [2])


@unittest.skipUnless(shutil.which("node"), "node yo'q")
class V8NodeTest(unittest.TestCase):
    def look(self, code, use):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            d = Path(d).resolve()
            (d / "m.js").write_text(code, encoding="utf-8")
            subprocess.run(["node", "-e", f"const m = require('./m.js'); {use}"], cwd=d, check=True, env={**os.environ, "NODE_V8_COVERAGE": str(d / "out/v8")})
            r = lines.js(code, range(1, len(code.splitlines()) + 1), lines._js_read(d / "out", d)["m.js"])
            return r.ran, r.missed

    def test_forms(self):
        code = ("exports.f = (a) => {\n  if (a) {\n    return 1;\n  }\n  if (a === 0) return 2;\n  return [\n    3,\n  ];\n};\n// izoh\nexports.g = (x) => x;\n"
                "class A {\n  one() {\n    return 1;\n  }\n}\nexports.A = A;\n")
        self.assertEqual(self.look(code, "")[1], [1, 2, 3, 5, 6, 7, 11, 13, 14])
        self.assertEqual(self.look(code, "m.f(1); m.g(1); new m.A().one()")[1], [5, 6, 7])
        self.assertEqual(self.look(code, "m.f(); m.g(1); new m.A().one()")[1], [3, 5])          # sharti yurgan, `return 2` esa yo'q
        self.assertEqual(self.look(code, "m.f(1); m.f(0); m.f(); m.g(1); new m.A().one()")[1], [])


class Tool(Js):
    TS = "export interface Item {\n  price: number;\n}\n\nexport function total(p: number, n: number): number {\n  return p * n;\n}\n\nexport const refund = (paid: number): number => {\n  return paid;\n};\n"
    HEAD, NAME = "", ""

    def setUp(self):
        super().setUp()
        for x in ("package.json", "package-lock.json"):
            shutil.copyfile(SAMPLES / self.NAME / x, self.app / x)
        self.assertEqual(packages._copy(SAMPLES / self.NAME / "node_modules", self.app / "node_modules"), "")
        self.start({"src/cart.ts": self.TS, "test/cart.test.ts": self.HEAD + 'import { total } from "../src/cart";\ntest("total", () => { expect(total(2, 3)).toBe(6); });\n'})

    def verdicts(self):
        ts = self.TS.replace("p * n", "n * p")
        self.commit("teng", {"src/cart.ts": ts})
        e = self.check()
        self.assertEqual((e["verdict"], e["lines"]["ran"], e["lines"]["unmeasured"]), ("buzmadi", 1, []))
        ts = ts.replace("return paid", "return paid * 100")
        self.commit("tiyin", {"src/cart.ts": ts})
        self.assertEqual(self.check()["why"], ["o'zgargan satr testda yurgani ko'rinmadi: src/cart.ts:10"])
        ts = ts.replace("(paid: number)", "(paid: number, _x = 1)")
        self.commit("bosh", {"src/cart.ts": ts})
        self.assertEqual(self.check()["why"], ["o'zgargan satr testda yurgani ko'rinmadi: src/cart.ts:9"])
        ts = ts.replace("price: number", "price: bigint")
        self.commit("tur", {"src/cart.ts": ts})
        self.assertEqual(self.check()["verdict"], "buzmadi")
        self.commit("buz", {"src/cart.ts": ts.replace("n * p", "n")})
        e = self.check()
        self.assertEqual((e["verdict"], len(e["new"])), ("buzdi", 1))
        self.assertEqual(self.git("status", "--porcelain"), "")


    def own_list(self):
        self.commit("teng", {"src/cart.ts": self.TS.replace("p * n", "n * p"), "src/idle.ts": "export const a = 1;\n", "src/(id).ts": "export const id = 1;\n",
                             "test/id.test.ts": self.HEAD + 'import { id } from "../src/(id)";\ntest("id", () => { expect(id).toBe(1); });\n'})
        e = self.check()
        self.assertEqual((e["lines"]["ran"], e["lines"]["unmeasured"], e["why"]), (2, [], ["o'zgargan satr testda yurgani ko'rinmadi: src/idle.ts:1"]))


@unittest.skipUnless((SAMPLES / "jest/node_modules").is_dir(), "SINOVCHI_TEST_JS da jest yo'q")
class JestTest(Tool):
    CMD, PARSER, NAME = ["npx", "--no-install", "jest", "--json", "--ci"], "jest-json", "jest"

    def test_verdicts(self):
        self.verdicts()

    def test_own_file_list_does_not_hide_the_change(self):
        p = json.loads((self.app / "package.json").read_text(encoding="utf-8"))
        self.commit("royxat", {"package.json": json.dumps({**p, "jest": {"collectCoverageFrom": ["lib/**"]}})})
        self.own_list()

    def test_own_threshold_does_not_fail_the_run(self):
        p = json.loads((self.app / "package.json").read_text(encoding="utf-8"))
        self.commit("chegara", {"package.json": json.dumps({**p, "jest": {"coverageThreshold": {"global": {"lines": 100}}}})})
        self.commit("teng", {"src/cart.ts": self.TS.replace("p * n", "n * p")})
        self.assertEqual(self.check()["verdict"], "buzmadi")


@unittest.skipUnless((SAMPLES / "vitest/node_modules").is_dir(), "SINOVCHI_TEST_JS da vitest yo'q")
class VitestTest(Tool):
    CMD, PARSER, NAME, HEAD = ["npx", "--no-install", "vitest", "run", "--reporter=json"], "jest-json", "vitest", 'import { expect, test } from "vitest";\n'

    def test_verdicts(self):
        self.verdicts()

    def test_own_file_list_does_not_hide_the_change(self):
        self.commit("royxat", {"vitest.config.js": "export default { test: { coverage: { include: ['src/**/'] } } };\n"})
        self.own_list()

    def test_own_threshold_does_not_fail_the_run(self):
        self.commit("chegara", {"vitest.config.js": "export default { test: { coverage: { thresholds: { lines: 100, functions: 100 } } } };\n"})
        self.commit("teng", {"src/cart.ts": self.TS.replace("p * n", "n * p")})
        self.assertEqual(self.check()["verdict"], "buzmadi")

    def test_ac8_no_coverage_package(self):
        shutil.rmtree(self.app / "node_modules/@vitest/coverage-v8")
        self.commit("teng", {"src/cart.ts": self.TS.replace("p * n", "n * p")})
        with mock.patch.object(packages, "_stale", return_value=""):
            e = self.check()
        self.assertEqual((e["verdict"], e["lines"]["unmeasured"]), ("buzmadi", ["src/cart.ts: loyihada @vitest/coverage-v8 yo'q"]))


if __name__ == "__main__":
    unittest.main()
