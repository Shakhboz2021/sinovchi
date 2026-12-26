"""0001 A: detektorlar reyestri, monorepo, Node va Go, «tur:nom» kalitlari."""
import json
import sys
import tomllib
from pathlib import Path

from helpers import FIXTURES, TmpHome, git_repo

from sinovchi import cli, config, detect, results
from sinovchi import run as runner
from sinovchi.drivers import golang, node

TOOL = str(FIXTURES / "fake_tool.py")


def by_name(cases):
    return {(c.classname, c.name): c for c in cases}


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


class JestParserTest(TmpHome):
    def test_jest_json_in_noisy_log(self):
        cases = by_name(node.parse_jest_json((FIXTURES / "jest_json.txt").read_text(encoding="utf-8"),
                                             self.tmp / "nope"))
        st = {k: c.status for k, c in cases.items()}
        self.assertEqual(st, {
            ("/work/demo/src/sum.test.js", "sum › adds"): "passed",
            ("/work/demo/src/sum.test.js", "later"): "skipped",
            ("/work/demo/src/api.test.js", "api › accepts"): "passed",
            ("/work/demo/src/api.test.js", "api › rejects bad input"): "failed",
            ("/work/demo/src/broken.test.js", "yuklanish: broken.test.js"): "error"})
        bad = cases[("/work/demo/src/api.test.js", "api › rejects bad input")]
        self.assertIn("Expected: 400", bad.message)
        self.assertNotIn("\x1b", bad.message)  # ANSI ranglari olib tashlangan
        self.assertAlmostEqual(bad.duration, 0.007)
        self.assertIn("SyntaxError", cases[("/work/demo/src/broken.test.js", "yuklanish: broken.test.js")].message)

    def test_vitest_pretty_json_and_relative_paths(self):
        cases = by_name(node.parse_jest_json((FIXTURES / "vitest_json.txt").read_text(encoding="utf-8"),
                                             Path("/work/web")))
        self.assertEqual({k: c.status for k, c in cases.items()}, {
            ("src/App.test.tsx", "App › renders title"): "passed",
            ("src/App.test.tsx", "App › form › shows error"): "failed",
            ("src/App.test.tsx", "todo item"): "skipped"})

    def test_no_json(self):
        self.assertEqual(node.parse_jest_json("npm ERR! missing script: test\n{not json", self.tmp), [])


class EslintParserTest(TmpHome):
    def test_findings(self):
        f = node.parse_eslint((FIXTURES / "eslint_json.txt").read_text(encoding="utf-8"), Path("/work/web"))
        self.assertEqual(f, [
            ("error", "no-unused-vars", "src/App.tsx:3", "'x' is defined but never used."),
            ("warning", "eqeqeq", "src/App.tsx:10", "Expected '===' and instead saw '=='."),
            ("error", "parse", "src/bad.ts:1", "Parsing error: Unexpected token")])

    def test_clean_and_unreadable(self):
        self.assertEqual(node.parse_eslint("[]\n", self.tmp), [])
        self.assertIsNone(node.parse_eslint("Oops! Something went wrong!\n", self.tmp))


class GoParserTest(TmpHome):
    def test_go_test_json(self):
        cases = by_name(golang.parse_go_test((FIXTURES / "go_test.jsonl").read_text(encoding="utf-8")))
        st = {k: c.status for k, c in cases.items()}
        self.assertEqual(st, {
            ("example.invalid/shop/calc", "TestAdd"): "passed",
            ("example.invalid/shop/calc", "TestDiv"): "failed",
            ("example.invalid/shop/calc", "TestDiv/zero"): "skipped",
            ("example.invalid/shop/calc", "TestPanic"): "error",
            ("example.invalid/shop/api", "kompilyatsiya"): "error"})
        self.assertIn("got 2, want 3", cases[("example.invalid/shop/calc", "TestDiv")].message)
        self.assertNotIn("=== RUN", cases[("example.invalid/shop/calc", "TestDiv")].message)
        self.assertIn("panic", cases[("example.invalid/shop/calc", "TestPanic")].message)
        build = cases[("example.invalid/shop/api", "kompilyatsiya")].message
        self.assertTrue(build.startswith("api/handler.go:7:2: undefined: Foo"), build)
        self.assertAlmostEqual(cases[("example.invalid/shop/calc", "TestDiv")].duration, 0.02)


class NodeGoDetectTest(TmpHome):
    def node_repo(self, path, deps=None, dev=None, scripts=None, lock=None):
        path.mkdir(parents=True, exist_ok=True)
        write_json(path / "package.json", {"name": "x", "dependencies": deps or {}, "devDependencies": dev or {},
                                           "scripts": scripts or {}})
        if lock:
            (path / lock).write_text("")
        return path

    def test_vitest_web_with_eslint_pnpm(self):
        r = self.node_repo(self.tmp / "web", deps={"react": "^18"}, dev={"vitest": "^2", "eslint": "^9"},
                           lock="pnpm-lock.yaml")
        d = detect.detect(r)
        self.assertEqual((d["stack"], d["stacks"]), ("node", ["node"]))
        u = d["kinds"]["web.unit"]
        self.assertEqual(u["cmd"], ["pnpm", "exec", "vitest", "run", "--reporter=json"])
        self.assertEqual((u["parser"], u["requires"]), ("jest-json", ["node_modules"]))
        self.assertEqual(u["env"]["CI"], "1")
        s = d["kinds"]["web.static"]
        self.assertEqual((s["cmd"], s["parser"]), (["pnpm", "exec", "eslint", "-f", "json", "."], "eslint"))

    def test_jest_backend_npm_and_plain_script(self):
        d = detect.detect(self.node_repo(self.tmp / "api", deps={"express": "^4"}, dev={"jest": "^29"}))
        self.assertEqual(d["kinds"]["be.unit"]["cmd"], ["npx", "--no-install", "jest", "--json", "--ci"])
        self.assertNotIn("be.static", d["kinds"])
        d = detect.detect(self.node_repo(self.tmp / "m", scripts={"test": "mocha"}, lock="yarn.lock"))
        self.assertEqual((d["kinds"]["be.unit"]["cmd"], d["kinds"]["be.unit"]["parser"]), (["yarn", "test"], "exit"))
        d = detect.detect(self.node_repo(self.tmp / "e",
                                         scripts={"test": 'echo "Error: no test specified" && exit 1'}))
        self.assertEqual(d["kinds"], {})
        self.assertTrue(any("test" in n for n in d["notes"]))

    def test_go(self):
        r = self.tmp / "svc"
        r.mkdir()
        (r / "go.mod").write_text("module example.invalid/svc\n\ngo 1.23\n")
        d = detect.detect(r)
        self.assertEqual(d["stack"], "go")
        self.assertEqual(d["kinds"]["be.unit"], {"cmd": ["go", "test", "-json", "./..."], "parser": "go-test"})
        self.assertEqual(d["kinds"]["be.static"]["cmd"], ["go", "vet", "./..."])

    def test_ac1_two_stacks_in_one_repo(self):
        r = self.tmp / "mix"
        r.mkdir()
        (r / "build.gradle").write_text("plugins { id 'java' }\n")
        (r / "go.mod").write_text("module example.invalid/mix\n")
        self.node_repo(r, deps={"vue": "^3"}, dev={"vitest": "^2"})
        d = detect.detect(r)
        self.assertEqual(d["stacks"], ["gradle", "node", "go"])
        self.assertEqual(d["stack"], "gradle")
        self.assertEqual(d["kinds"]["be.unit"]["cmd"], ["gradle", "test"])
        self.assertEqual(d["kinds"]["be.unit:go"]["parser"], "go-test")   # birinchisi ikkinchisini yashirmaydi
        self.assertIn("web.unit", d["kinds"])

    def test_playwright_keeps_web_stack(self):
        r = self.node_repo(self.tmp / "e2e", dev={"@playwright/test": "^1"})
        (r / "playwright.config.ts").write_text("export default {}\n")
        d = detect.detect(r)
        self.assertEqual(d["stack"], "web")
        self.assertIs(d["kinds"]["web.e2e"]["enabled"], False)


class MonorepoTest(TmpHome):
    def make(self):
        root = git_repo(self.tmp / "mono", ignore=("node_modules/",))
        (root / "services" / "a").mkdir(parents=True)
        (root / "services" / "a" / "go.mod").write_text("module example.invalid/a\n")
        (root / "services" / "b").mkdir(parents=True)
        (root / "services" / "b" / "go.mod").write_text("module example.invalid/b\n")
        write_json(root / "apps" / "web" / "package.json", {"dependencies": {"react": "18"},
                                                            "devDependencies": {"jest": "29"}})
        write_json(root / "apps" / "web" / "node_modules" / "jest" / "package.json", {"name": "jest"})
        (root / "docs").mkdir()
        return root

    def test_projects(self):
        found = {rel: d["stack"] for rel, d in detect.projects(self.make())}
        self.assertEqual(found, {"apps/web": "node", "services/a": "go", "services/b": "go"})

    def test_root_build_hides_its_own_modules(self):
        r = self.tmp / "gr"
        (r / "core").mkdir(parents=True)
        (r / "settings.gradle").write_text("include 'core'\n")
        (r / "core" / "build.gradle").write_text("plugins { id 'java' }\n")
        write_json(r / "ui" / "package.json", {"devDependencies": {"vitest": "2"}})
        self.assertEqual([(rel, d["stacks"]) for rel, d in detect.projects(r)],
                         [("", ["gradle"]), ("ui", ["node"])])

    def test_ac2_init_and_check(self):
        root = self.make().resolve()
        out = self.tmp / "cfg.toml"
        self.assertEqual(cli.main(["init", str(root), "--name", "mono", "--output", str(out)]), 0)
        data = tomllib.loads(out.read_text(encoding="utf-8"))
        self.assertEqual({k: (v["path"], v["stack"]) for k, v in data["repos"].items()}, {
            "mono": (str(root), "other"),                # ichki loyihalardan tashqaridagi kod ham qamrovda
            "mono-apps-web": (str(root / "apps" / "web"), "node"),
            "mono-services-a": (str(root / "services" / "a"), "go"),
            "mono-services-b": (str(root / "services" / "b"), "go")})
        self.assertEqual(data["kinds"]["be.unit"]["repo"], "mono-services-a")
        self.assertEqual(data["kinds"]["be.unit:mono-services-b"]["repo"], "mono-services-b")
        self.assertEqual(data["kinds"]["web.unit"]["repo"], "mono-apps-web")
        cfg = config.load(out)
        self.assertEqual(cfg.kinds["be.unit:mono-services-b"].kind, "be.unit")
        self.assertEqual(cli.main(["check", "-c", str(out)]), 0)


class KindLabelTest(TmpHome):
    def cfg(self, kinds, repos=None):
        return config.parse({"project": {"name": "demo"},
                             "repos": repos or {"a": {"path": str(self.tmp)}, "b": {"path": str(self.tmp)}},
                             "kinds": kinds})

    def test_labels(self):
        c = self.cfg({"be.unit": {"repo": "a", "cmd": ["x"]}, "be.unit:b": {"repo": "b", "cmd": ["x"]}})
        self.assertEqual([(k.id, k.kind, k.repo) for k in c.kinds.values()],
                         [("be.unit", "be.unit", "a"), ("be.unit:b", "be.unit", "b")])
        self.assertEqual([k.id for k in runner.select(c, ["be.unit"])], ["be.unit", "be.unit:b"])
        self.assertEqual([k.id for k in runner.select(c, ["be.unit:b"])], ["be.unit:b"])
        for bad in ("nope:b", "be.unit:", "be.unit:-x", "be.unit:a.b"):
            with self.assertRaises(config.ConfigError, msg=bad):
                self.cfg({bad: {"repo": "a", "cmd": ["x"]}})

    def test_roundtrip(self):
        text = config.dumps({"project": {"name": "demo"}, "repos": {"a": {"path": "/x"}},
                             "kinds": {"be.unit:a": {"repo": "a", "cmd": ["x"]}}})
        self.assertIn('[kinds."be.unit:a"]', text)
        self.assertIn("be.unit:a", config.parse(tomllib.loads(text)).kinds)


class RunTest(TmpHome):
    def project(self, kinds):
        repo = git_repo(self.tmp / "r", ignore=("node_modules/",))
        return repo, config.parse({"project": {"name": "demo"}, "repos": {"r": {"path": str(repo)}}, "kinds": kinds})

    def test_ac3_node_go_eslint_run(self):
        py = sys.executable
        repo, cfg = self.project({
            "web.unit": {"repo": "r", "cmd": [py, TOOL, "--print", str(FIXTURES / "vitest_json.txt"), "--exit", "1"],
                         "parser": "jest-json"},
            "web.static": {"repo": "r", "cmd": [py, TOOL, "--print", str(FIXTURES / "eslint_json.txt"), "--exit", "1"],
                           "parser": "eslint"},
            "be.unit:go": {"repo": "r", "cmd": [py, TOOL, "--print", str(FIXTURES / "go_test.jsonl"), "--exit", "1"],
                           "parser": "go-test"}})
        _, run_dir, data = runner.run(cfg)
        su = {s["kind"]: s for s in data["suites"]}
        self.assertEqual(su["web.unit"]["status"], "failed")
        self.assertEqual(len(su["web.unit"]["cases"]), 3)
        self.assertEqual(su["web.static"]["status"], "failed")
        self.assertIn("xato 2, ogohlantirish 1", su["web.static"]["message"])
        self.assertEqual(su["be.unit"]["repo"], "r")
        self.assertEqual(len(su["be.unit"]["cases"]), 5)
        self.assertTrue((run_dir / "logs" / "be.unit-go.r.log").is_file())
        self.assertEqual(data["summary"]["cases"], 3 + 2 + 5)

    def test_vitest_5_writes_the_result_to_a_file(self):
        tool = self.tmp / "vitest"                       # 5-versiya kabi: `--outputFile` bo'lmasa repo ichiga yozadi
        tool.write_text("import pathlib, sys\nout = next((a.split('=', 1)[1] for a in sys.argv if a.startswith('--outputFile=')), '.vitest.json')\n"
                        f"pathlib.Path(out).write_text(pathlib.Path({str(FIXTURES / 'vitest_json.txt')!r}).read_text(encoding='utf-8'), encoding='utf-8')\n"
                        "print('JSON report written to ' + out)\nsys.exit(1)\n", encoding="utf-8")
        repo, cfg = self.project({"web.unit": {"repo": "r", "cmd": [sys.executable, str(tool), "run", "--reporter=json"], "parser": "jest-json"}})
        _, run_dir, data = runner.run(cfg)
        s = next(x for x in data["suites"] if x["kind"] == "web.unit")
        self.assertEqual((s["status"], len(s["cases"]), s["repo_changes"]), ("failed", 3, []))
        self.assertFalse((repo / ".vitest.json").exists())
        self.assertIn("--outputFile=/tmp/sinovchi-out/vitest.json", s["cmd"])

    def test_timestamp_that_looks_like_a_card(self):
        from sinovchi.redact import luhn_ok, redact
        at = next(str(n) for n in range(1798284900000, 1798284900099) if luhn_ok(str(n)))
        self.assertNotEqual(redact(at), at)
        mail = "ali" + "@example.invalid"
        data = {"testResults": [{"name": f"{mail}/a.test.js", "startTime": int(at), "assertionResults": [
            {"title": f"yozadi {mail}", "status": "failed", "failureMessages": [f"kutilgan {mail}"], "duration": 1.5}]}]}
        (self.tmp / "log.txt").write_text(json.dumps(data), encoding="utf-8")
        _, cfg = self.project({"web.unit": {"repo": "r", "cmd": [sys.executable, TOOL, "--print", str(self.tmp / "log.txt"), "--exit", "1"], "parser": "jest-json"}})
        _, run_dir, got = runner.run(cfg)
        s = next(x for x in got["suites"] if x["kind"] == "web.unit")
        self.assertEqual((s["status"], len(s["cases"])), ("failed", 1))
        for f in run_dir.rglob("*"):                     # yashirish avvalgidek hamma joyda ishlaydi
            if f.is_file():
                self.assertNotIn(mail.encode(), f.read_bytes(), f.name)

    def test_ac4_missing_tool(self):
        _, cfg = self.project({"be.unit": {"repo": "r", "cmd": ["cargo-yoq-xyz", "test"], "parser": "go-test"},
                               "be.static": {"repo": "r", "cmd": [sys.executable, TOOL], "parser": "exit"}})
        _, _, data = runner.run(cfg)
        su = {s["kind"]: s for s in data["suites"]}
        self.assertEqual(su["be.unit"]["status"], "error")
        self.assertIn("buyruq topilmadi: cargo-yoq-xyz", su["be.unit"]["message"])
        self.assertEqual(su["be.static"]["status"], "passed")

    def test_ac5_no_node_modules(self):
        repo, cfg = self.project({"web.unit": {"repo": "r", "cmd": [sys.executable, TOOL, "--print",
                                                                     str(FIXTURES / "jest_json.txt")],
                                               "parser": "jest-json", "requires": ["node_modules"]}})
        _, _, data = runner.run(cfg)
        s = data["suites"][0]
        self.assertEqual(s["status"], "error")
        self.assertIn("bog'liqliklar o'rnatilmagan", s["message"])
        self.assertEqual(s["cases"], [])
        self.assertFalse((repo / "node_modules").exists())
        (repo / "node_modules").mkdir()
        _, _, data = runner.run(cfg)
        self.assertEqual(data["suites"][0]["status"], "failed")  # endi yuritildi (fixture'da yiqilgan test bor)


class MonorepoSourceTest(TmpHome):
    def test_root_origin_refetched_for_sub_project(self):
        from unittest import mock
        root = self.tmp / "src" / "mono"
        cfg = config.parse({"project": {"name": "demo"}, "repos": {
            "mono": {"path": str(root), "origin": "https://example.invalid/mono.git", "origin_kind": "git"},
            "mono-svc": {"path": str(root / "svc")}},
            "kinds": {"be.unit": {"repo": "mono-svc", "cmd": ["x"]}}})
        calls = []
        with mock.patch("sinovchi.targets.ensure", side_effect=lambda r, p: calls.append(r.name) or ""), \
                mock.patch.object(runner, "run_kind", return_value=results.Suite(
                    kind="be.unit", repo="mono-svc", cmd="x", status="passed")):
            runner.run(cfg)
        self.assertEqual(sorted(calls), ["mono", "mono-svc"])
