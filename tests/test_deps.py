import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401
from sinovchi import config, http, standards
from sinovchi.drivers import deps
from sinovchi.results import Suite

NPM = "https://registry.npmjs.org/x/-/x.tgz"
LOCKS = {
    "package-lock.json": (json.dumps({"packages": {
        "": {"name": "app"}, "node_modules/a": {"version": "1.0.0", "resolved": NPM}, "node_modules/a/node_modules/@s/b": {"version": "2.0.0", "resolved": NPM, "dev": True},
        "node_modules/ichki": {"version": "1.0.0", "resolved": "https://nexus.invalid/ichki.tgz"}, "node_modules/w": {"link": True},
        "node_modules/g": {"version": "1.0.0", "resolved": "git+ssh://x.invalid/g.git#abc"}}}), [("npm", "a", "1.0.0"), ("npm", "@s/b", "2.0.0")], 2),
    "yarn.lock": ('# yarn lockfile v1\n\n\n"@s/b@^1", "@s/b@^1.1":\n  version "1.1.0"\n  resolved "https://registry.yarnpkg.com/@s/b.tgz#1"\n\na@^1:\n  version "1.2.0"\n'
                  '  resolved "https://registry.yarnpkg.com/a.tgz#1"\n\nq@^1:\n  version "1.0.0"\n  resolved "https://nexus.invalid/q.tgz"\n', [("npm", "@s/b", "1.1.0"), ("npm", "a", "1.2.0")], 1),
    "pnpm-lock.yaml": ("lockfileVersion: '9.0'\n\npackages:\n\n  '@s/b@1.0.0':\n    resolution: {integrity: x}\n\n  a@2.0.0(c@1.0.0):\n    resolution: {integrity: x}\n\n"
                       "  q@3.0.0:\n    resolution: {tarball: https://nexus.invalid/q.tgz}\n\nsnapshots:\n\n  z@1.0.0: {}\n", [("npm", "@s/b", "1.0.0"), ("npm", "a", "2.0.0")], 1),
    "pubspec.lock": ('packages:\n  http:\n    dependency: "direct main"\n    description:\n      name: http\n      url: "https://pub.dev"\n    source: hosted\n    version: "0.13.0"\n'
                     '  flutter:\n    dependency: "direct main"\n    description: flutter\n    source: sdk\n    version: "0.0.0"\n'
                     '  ui:\n    dependency: "direct main"\n    description:\n      path: ui\n    source: path\n    version: "0.0.1"\nsdks:\n  dart: ">=3.0.0"\n', [("Pub", "http", "0.13.0")], 1),
    "poetry.lock": ('[[package]]\nname = "a"\nversion = "1.0"\n\n[[package]]\nname = "q"\nversion = "2.0"\n[package.source]\ntype = "legacy"\nurl = "https://nexus.invalid/simple"\n',
                    [("PyPI", "a", "1.0")], 1),
    "uv.lock": ('[[package]]\nname = "app"\nversion = "0.1"\nsource = { virtual = "." }\n\n[[package]]\nname = "a"\nversion = "1.0"\nsource = { registry = "https://pypi.org/simple" }\n\n'
                '[[package]]\nname = "q"\nversion = "1.0"\nsource = { git = "https://x.invalid/q" }\n', [("PyPI", "a", "1.0")], 1),
    "requirements.txt": ("a==1.0  # izoh\nb[x]===2.0 ; python_version > '3'\nc>=1\n-r boshqa.txt\nq @ https://x.invalid/q.whl\n", [("PyPI", "a", "1.0"), ("PyPI", "b", "2.0")], 1),
    "Pipfile.lock": (json.dumps({"_meta": {"sources": [{"url": "https://pypi.org/simple"}]}, "default": {"a": {"version": "==1.0"}}, "develop": {"b": {"version": "==2.0"}}}),
                     [("PyPI", "a", "1.0"), ("PyPI", "b", "2.0")], 0),
    "Cargo.lock": ('[[package]]\nname = "app"\nversion = "0.1.0"\n\n[[package]]\nname = "a"\nversion = "1.0.0"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\n\n'
                   '[[package]]\nname = "q"\nversion = "1.0.0"\nsource = "git+https://x.invalid/q"\n', [("crates.io", "a", "1.0.0")], 1),
    "go.mod": ("module github.com/meniki/app\n\ngo 1.22\n\nrequire (\n\tgithub.com/x/a v1.2.3\n\tgithub.com/meniki/lib v0.1.0\n\tgit.invalid/y/q v1.0.0 // indirect\n\tgithub.com/x/l v1.0.0\n)\n\n"
               "require golang.org/x/net v0.1.0\n\nreplace github.com/x/l => ../l\n", [("Go", "github.com/x/a", "1.2.3"), ("Go", "golang.org/x/net", "0.1.0")], 3),
    "composer.lock": (json.dumps({"packages": [{"name": "v/a", "version": "v1.0", "notification-url": "https://packagist.org/downloads/"}, {"name": "v/q", "version": "1.0"}]}),
                      [("Packagist", "v/a", "1.0")], 1),
    "Gemfile.lock": ("GIT\n  remote: https://x.invalid/q\n  specs:\n    q (1.0)\n\nGEM\n  remote: https://rubygems.org/\n  specs:\n    a (1.0)\n      b (>= 1)\n    n (2.0-x86_64-linux)\n\nPLATFORMS\n  ruby\n",
                     [("RubyGems", "a", "1.0"), ("RubyGems", "n", "2.0")], 1),
    "packages.lock.json": (json.dumps({"dependencies": {"net8.0": {"A": {"type": "Direct", "resolved": "1.0.0"}, "P": {"type": "Project"}}}}), [("NuGet", "A", "1.0.0")], 0),
    "Package.resolved": (json.dumps({"version": 3, "pins": [
        {"identity": "a", "kind": "remoteSourceControl", "location": "https://github.com/x/a.git", "state": {"revision": "f", "version": "1.2.0"}},
        {"identity": "b", "kind": "remoteSourceControl", "location": "https://github.com/x/b", "state": {"branch": "main", "revision": "f"}},
        {"identity": "q", "kind": "remoteSourceControl", "location": "http://git.invalid/ichki/q.git", "state": {"version": "1.0.0"}},
        {"identity": "s", "kind": "remoteSourceControl", "location": "git" + "@github.com:x/s.git", "state": {"version": "1.0.0"}},
        {"identity": "l", "kind": "localSourceControl", "location": "/uy/l", "state": {"version": "1.0.0"}}]}), [("SwiftURL", "github.com/x/a", "1.2.0")], 3),
    "gradle.lockfile": ("# izoh\norg.a:b:1.0=runtimeClasspath\nempty=\n", [("Maven", "org.a:b", "1.0")], 0),
    "libs.versions.toml": ('[versions]\nk = "2.0"\n[libraries]\nx = { module = "org.a:x", version.ref = "k" }\ny = "org.a:y:1.0"\nz = { group = "org.a", name = "z" }\n',
                           [("Maven", "org.a:x", "2.0"), ("Maven", "org.a:y", "1.0")], 0),
    "build.gradle": ('group = "uz.misol.app"\ndependencies {\n  implementation "org.a:b:1.0"\n  // implementation "org.a:c:1.0"\n  implementation "uz.misol:ichki:1.0"\n  implementation "org.a:d:$v"\n}\n',
                     [("Maven", "org.a:b", "1.0")], 1),
    "pom.xml": ('<project xmlns="http://maven.apache.org/POM/4.0.0">\n<parent><groupId>org.s</groupId><artifactId>boot</artifactId><version>3.0.0</version></parent>\n<groupId>uz.misol</groupId>\n'
                '<properties><v>1.5</v></properties>\n<dependencies><dependency><groupId>org.a</groupId><artifactId>b</artifactId><version>${v}</version></dependency>'
                '<dependency><groupId>org.a</groupId><artifactId>c</artifactId></dependency><dependency><groupId>uz.misol</groupId><artifactId>i</artifactId><version>1</version></dependency></dependencies>\n</project>',
                [("Maven", "org.a:b", "1.5"), ("Maven", "org.s:boot", "3.0.0")], 1),
}


def vuln(vid, sev="HIGH", fix="2.0.0", aliases=(), name="a", eco="npm", **k):
    return {"id": vid, "summary": f"{vid} tavsifi", "aliases": list(aliases), "database_specific": {"severity": sev},
            "affected": [{"package": {"name": name, "ecosystem": eco}, "ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}, *([{"fixed": fix}] if fix else [])]}]}], **k}


class DepsTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve() / "maxfiy-loyiha"
        self.root.mkdir()
        self.sent = []

    def put(self, name, text):
        (self.root / name).parent.mkdir(parents=True, exist_ok=True)
        (self.root / name).write_text(text)

    def run_check(self, vulns=(), hit=("a",), down=False, options=None):
        db = {v["id"]: v for v in vulns}

        def request(method, url, allowed, headers=None, body=None, timeout=10):
            self.sent.append((method, url, headers, body))
            if down:
                return http.Response(0, {}, b"", error="tarmoq yo'q")
            if url.endswith("/querybatch"):
                res = [{"vulns": [{"id": i} for i in db]} if q["package"]["name"] in hit else {} for q in json.loads(body)["queries"]]
                return http.Response(200, {}, json.dumps({"results": res}).encode())
            return http.Response(200, {}, json.dumps(db[url.rsplit("/", 1)[1]]).encode())
        ctx = mock.Mock(repo="", repos={"r": self.root}, targets={}, options=options or {}, fail_on="error", covers=[])
        with mock.patch.dict("os.environ"), mock.patch.object(http, "request", request):
            deps.os.environ.pop("SINOVCHI_OFFLINE", None)
            return deps.check(ctx), ctx.covers

    def lock(self, version="1.0.0", **k):
        self.put("package-lock.json", json.dumps({"packages": {"node_modules/a": {"version": version, "resolved": NPM, **k}}}, indent=1))

    def test_no_packages_needs_no_lock(self):
        """0014: tashqi paketi yo'q loyihaga «qulf fayli yo'q» deyilmaydi; bilib bo'lmasa — aytiladi."""
        cases = {"pyproject.toml": (['[project]\nname = "a"\ndependencies = []\n', '[project]\nname = "a"\ndynamic = ["version"]\n[tool.setuptools]\npackages = ["a"]\n'],
                                    ['[project]\ndependencies = ["x"]\n', '[project]\ndynamic = ["dependencies"]\n', "[tool.poetry.dependencies]\nx = '1'\n",
                                     '[project]\nname = "a"\n[tool.uv]\ndev-dependencies = ["x"]\n', '[project]\nname = "a"\n[tool.poetry.group.dev.dependencies]\nx = "1"\n', "buzuq ["]),
                 "package.json": (['{"name": "a"}'], ['{"devDependencies": {"x": "1"}}', "{buzuq", "[]"]),
                 "Package.swift": (["let package = Package(name: \"A\")"], ["dependencies: [.package(url: \"u\", from: \"1.0.0\")]"])}
        for name, (free, need) in cases.items():
            for text, want in [(t, []) for t in free] + [(t, [name]) for t in need]:
                with self.subTest(name=name, text=text), tempfile.TemporaryDirectory() as d:
                    (Path(d) / name).write_text(text)
                    self.assertEqual(deps.collect(Path(d))[2], want)

    def test_ac1_ac2_every_format(self):
        self.assertEqual(set(LOCKS) | {"npm-shrinkwrap.json", "pdm.lock", "build.gradle.kts", "requirements.txt"}, set(deps.FILES) | {"requirements.txt"})
        for name, (text, want, private) in LOCKS.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as t:
                (Path(t) / name).write_text(text)
                bag, _, _, broken = deps.collect(Path(t))
                self.assertEqual((sorted((p.eco, p.name, p.version) for p in bag.pkgs), bag.private, broken), (sorted(want), private, []))

    def test_ac2_private_scopes(self):
        self.put(".npmrc", "@ichki:registry=https://nexus.invalid/\n")
        self.put("package.json", '{"name": "@meniki/app"}')
        self.put("pnpm-lock.yaml", "packages:\n\n  '@ichki/a@1.0.0':\n    resolution: {integrity: x}\n\n  '@meniki/b@1.0.0':\n    resolution: {integrity: x}\n\n  c@1.0.0:\n    resolution: {integrity: x}\n")
        bag = deps.collect(self.root)[0]
        self.assertEqual(([p.name for p in bag.pkgs], bag.private), (["c"], 2))
        self.assertEqual([p.name for p in deps.collect(self.root, {"private": ["c*"]})[0].pkgs], [])

    def test_options_are_accepted(self):
        k = {"repo": "", "driver": "deps", "options": {"private": ["uz.misol.*"], "mirrors": ["nexus.invalid"]}}
        cfg = config.parse({"project": {"name": "p"}, "repos": {"r": {"path": str(self.root)}}, "kinds": {"sec.deps": k}})
        self.assertEqual(cfg.kinds["sec.deps"].options["private"], ["uz.misol.*"])
        self.put("package-lock.json", LOCKS["package-lock.json"][0])
        self.assertIn("ichki", [p.name for p in deps.collect(self.root, k["options"])[0].pkgs])

    def test_ac3_only_names_are_sent(self):
        self.lock()
        self.run_check([vuln("GHSA-1")])
        self.assertEqual(json.loads(self.sent[0][3]), {"queries": [{"package": {"ecosystem": "npm", "name": "a"}, "version": "1.0.0"}]})
        self.assertNotIn("maxfiy", str(self.sent))
        self.assertNotIn("sinovchi", str(self.sent).lower())
        self.assertTrue(all(u.startswith("https://api.osv.dev/") for _, u, _, _ in self.sent))

    def test_ac4_ac5(self):
        self.lock()
        (out, covers) = self.run_check([vuln("GHSA-1", aliases=["CVE-2020-1"]), vuln("PYSEC-1", "", aliases=["CVE-2020-1"]), vuln("GHSA-2", "LOW", "1.5.0"),
                                        vuln("GHSA-3", withdrawn="2020-01-01")])
        c = out["cases"][0]
        self.assertEqual((c.name, c.status, covers), ("a 1.0.0 @ package-lock.json:3", "failed", ["CWE-1395"]))
        self.assertEqual(c.message.splitlines(), ["npm: tuzatilgan versiya: 2.0.0", "CVE-2020-1 (HIGH): GHSA-1 tavsifi", "GHSA-2 (LOW): GHSA-2 tavsifi"])
        self.assertEqual(self.run_check([vuln("GHSA-1", "MODERATE")])[0]["cases"][0].status, "skipped")
        self.lock(dev=True)
        self.assertEqual(self.run_check([vuln("GHSA-1")])[0]["cases"][0].status, "skipped")
        bad = self.run_check([vuln("MAL-2025-1", "", None)])[0]["cases"][0]
        self.assertEqual((bad.status, "olib tashlang" in bad.message), ("failed", True))

    def test_ac5_nearest_fix(self):
        v = vuln("X", fix="1.4.0")
        v["affected"][0]["ranges"][0]["events"] += [{"introduced": "2.0.0"}, {"fixed": "2.10.0"}]
        self.assertEqual([deps.fixed(v, ("npm", "a", x)) for x in ("1.0.0", "2.9.0", "3.0.0")], ["1.4.0", "2.10.0", ""])

    def test_ac6_no_network_is_not_a_pass(self):
        self.lock()
        out, covers = self.run_check(down=True)
        self.assertEqual((out["status"], covers), ("error", []))
        self.assertIn("tekshirilmadi", out["message"])

    def test_ac6_no_lock(self):
        self.put("package.json", '{"dependencies": {"a": "1"}}')
        out, covers = self.run_check()
        self.assertEqual((out["status"], covers, self.sent), ("not_applicable", [], []))
        self.assertIn("package.json", out["message"])
        self.put("package-lock.json", "{buzuq")
        self.assertEqual(self.run_check()[0]["status"], "error")

    def test_unknown_versions_are_a_warning(self):
        self.put("requirements.txt", "a==1.0\nb>=2\n")
        c = self.run_check()[0]["cases"][0]
        self.assertEqual((c.name, c.status), ("versiyasi-noma'lum @ requirements.txt", "skipped"))
        self.assertEqual(standards.case_refs("sec.deps", c.name), [])

    def test_ac7_standards(self):
        self.lock()
        out, covers = self.run_check([vuln("GHSA-1")])
        s = Suite("sec.deps", "_all", "", status="failed", cases=out["cases"], covers=covers)
        standards.annotate([s, Suite("mob.unit", "r", "")])
        self.assertEqual(s.cases[0].refs, ["CWE-1395", "A03:2025", "MASVS-CODE-3"])


if __name__ == "__main__":
    unittest.main()
