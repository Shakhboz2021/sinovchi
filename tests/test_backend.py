import json
import os
import unittest
from pathlib import Path
from unittest import mock

from helpers import FIXTURES, TmpHome, git_repo

import fake_api  # noqa: E402  (tests/fixtures sys.path'da — pastda)
from sinovchi import config, openapi
from sinovchi import run as runner
from sinovchi.drivers import static
from sinovchi.jsonschema_lite import validate

# sintetik tokenlar (fake_api.TOKENS)
TOKENS = {"QA_TOKEN_ALICE": "tok-alice", "QA_TOKEN_BOB": "tok-bob", "QA_TOKEN_ADMIN": "tok-admin"}


def api_config(repo: Path, base: str, allow_writes=False, **sec_extra) -> dict:
    sec = {
        "users": {"alice": {"role": "user", "token_env": "QA_TOKEN_ALICE"},
                  "bob": {"role": "user", "token_env": "QA_TOKEN_BOB"},
                  "admin": {"role": "admin", "token_env": "QA_TOKEN_ADMIN"}},
        "matrix": {"* /api/admin/**": ["admin"]},
        "ownership": [{"op": "GET /api/applications/{appId}", "owner": "alice", "params": {"appId": "a-1"}},
                      {"op": "GET /api/secure-applications/{appId}", "owner": "alice", "params": {"appId": "a-1"}}],
        "rate_limit": [{"op": "POST /auth/login", "limit": 5, "body": '{"username": "probe", "password": "x"}'},
                       {"op": "POST /auth/login2", "limit": 3}],
    }
    sec.update(sec_extra)
    return {
        "project": {"name": "demo"},
        "repos": {"backend": {"path": str(repo), "stack": "gradle"}},
        "kinds": {"be.api": {"repo": "backend", "driver": "api"},
                  "be.security": {"repo": "backend", "driver": "security"}},
        "api": {"spec": f"{base}/v3/api-docs", "base_url": base, "user": "alice", "allow_writes": allow_writes,
                "params": {"appId": "a-1", "orderId": "1"}},
        "security": sec,
    }


def by_name(suite: dict) -> dict:
    return {c["name"]: c for c in suite["cases"]}


class BackendBase(TmpHome):
    def setUp(self):
        super().setUp()
        self.srv, self.base = fake_api.start()
        self.repo = git_repo(self.tmp / "backend")
        self._tok = {k: os.environ.get(k) for k in TOKENS}
        os.environ.update(TOKENS)

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        for k, v in self._tok.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def run_data(self, data):
        _, _, res = runner.run(config.parse(data))
        return {s["kind"]: s for s in res["suites"]}, res


class SecurityTest(BackendBase):
    def test_finds_planted_holes(self):
        suites, res = self.run_data(api_config(self.repo, self.base))
        sec = by_name(suites["be.security"])
        st = {n: c["status"] for n, c in sec.items()}

        # 401
        self.assertEqual(st["401 · GET /api/noauth-leak"], "failed")
        self.assertEqual(st["401 · GET /api/me"], "passed")
        self.assertNotIn("401 · GET /api/health", st)          # security: [] — ochiq
        self.assertEqual(st["401 · POST /api/notes"], "skipped")  # yozuvchi, allow_writes yo'q
        # 403 matritsa
        self.assertEqual(st["403 · GET /api/admin/stats · alice (user)"], "passed")
        self.assertEqual(st["ruxsat · GET /api/admin/stats · admin (admin)"], "passed")
        self.assertEqual(st["403 · GET /api/admin/leak · bob (user)"], "failed")
        # IDOR
        self.assertEqual(st["IDOR · GET /api/applications/{appId} · bob → alice obyekti"], "failed")
        self.assertEqual(st["IDOR · GET /api/secure-applications/{appId} · bob → alice obyekti"], "passed")
        self.assertNotIn("IDOR · GET /api/applications/{appId} · admin → alice obyekti", st)  # boshqa rol
        # 400
        self.assertEqual(st["400 · GET /api/items · limit=sinovchi-xato"], "failed")
        self.assertIn("server xatosi 500", sec["400 · GET /api/items · limit=sinovchi-xato"]["message"])
        self.assertEqual(st["400 · GET /api/orders/{orderId} · orderId=sinovchi-xato"], "passed")
        # rate limit
        self.assertEqual(st["rate limit · POST /auth/login · 5+1"], "failed")
        self.assertEqual(st["rate limit · POST /auth/login2 · 3+1"], "passed")

        self.assertEqual(suites["be.security"]["status"], "failed")
        # tokenlar natijaga tushmaydi
        dump = json.dumps(res)
        for t in TOKENS.values():
            self.assertNotIn(t, dump)

    def test_writes_probed_only_when_allowed(self):
        suites, _ = self.run_data(api_config(self.repo, self.base, allow_writes=True))
        st = {n: c["status"] for n, c in by_name(suites["be.security"]).items()}
        self.assertEqual(st["401 · POST /api/notes"], "passed")
        self.assertEqual(st["400 · POST /api/notes · bo'sh JSON {}"], "passed")
        self.assertEqual(st["400 · POST /api/notes · buzuq JSON"], "passed")

    def test_missing_token_is_error_not_pass(self):
        os.environ.pop("QA_TOKEN_BOB")
        suites, _ = self.run_data(api_config(self.repo, self.base))
        c = by_name(suites["be.security"])["IDOR · GET /api/applications/{appId} · bob → alice obyekti"]
        self.assertEqual(c["status"], "error")
        self.assertIn("QA_TOKEN_BOB", c["message"])

    def test_owner_cannot_open_is_error(self):
        data = api_config(self.repo, self.base,
                          ownership=[{"op": "GET /api/secure-applications/{appId}", "owner": "alice",
                                      "params": {"appId": "a-2"}}])
        suites, _ = self.run_data(data)
        names = [n for n in by_name(suites["be.security"]) if n.startswith("IDOR")]
        self.assertEqual(len(names), 1)
        self.assertEqual(by_name(suites["be.security"])[names[0]]["status"], "error")

    def test_host_not_allowed(self):
        data = api_config(self.repo, self.base)
        data["safety"] = {"allowed_hosts": ["staging.example.test"]}
        suites, _ = self.run_data(data)
        self.assertEqual(suites["be.security"]["status"], "error")
        self.assertIn("ruxsat ro'yxatida yo'q", suites["be.security"]["message"])

    def test_undeclared_security_assumes_protected(self):
        doc = json.loads(json.dumps(fake_api.OPENAPI))
        doc.pop("security")
        for item in doc["paths"].values():
            for op in item.values():
                op.pop("security", None)
        spec = self.tmp / "openapi.json"
        spec.write_text(json.dumps(doc))
        data = api_config(self.repo, self.base, public=["GET /api/health", "POST /auth/login", "POST /auth/login2"])
        data["api"]["spec"] = str(spec)
        suites, _ = self.run_data(data)
        st = {n: c["status"] for n, c in by_name(suites["be.security"]).items()}
        self.assertEqual(st["401 · GET /api/noauth-leak"], "failed")
        self.assertNotIn("401 · GET /api/health", st)
        self.assertIn("e'lon qilinmagan", suites["be.security"]["message"])


class ContractTest(BackendBase):
    def test_contract(self):
        suites, _ = self.run_data(api_config(self.repo, self.base))
        c = by_name(suites["be.api"])
        self.assertEqual(c["contract · GET /api/health"]["status"], "passed")
        self.assertEqual(c["contract · GET /api/me"]["status"], "failed")
        self.assertIn("$.id", c["contract · GET /api/me"]["message"])
        self.assertEqual(c["contract · GET /api/applications/{appId}"]["status"], "passed")
        self.assertEqual(c["contract · GET /api/admin/stats"]["status"], "passed")  # 403 hujjatlangan
        self.assertEqual(c["contract · POST /api/notes"]["status"], "skipped")
        self.assertEqual(suites["be.api"]["status"], "failed")

    def test_missing_path_param_skipped(self):
        data = api_config(self.repo, self.base)
        data["api"]["params"] = {}
        suites, _ = self.run_data(data)
        c = by_name(suites["be.api"])["contract · GET /api/orders/{orderId}"]
        self.assertEqual(c["status"], "skipped")
        self.assertIn("orderId", c["message"])

    def test_server_down(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.srv, _ = fake_api.start()  # tearDown uchun
        data = api_config(self.repo, "http://127.0.0.1:9")
        suites, _ = self.run_data(data)
        self.assertEqual(suites["be.api"]["status"], "error")
        self.assertIn("OpenAPI olinmadi", suites["be.api"]["message"])


class SecurityConfigTest(unittest.TestCase):
    def base(self):
        return api_config(Path("/tmp/x"), "http://127.0.0.1:1")

    def test_valid(self):
        c = config.parse(self.base())
        self.assertEqual(c.security.users["alice"].token_env, "QA_TOKEN_ALICE")
        self.assertEqual(c.api.user, "alice")

    def test_errors(self):
        muts = [
            lambda d: d["security"]["users"]["alice"].update(token_env="tok-alice"),   # qiymat emas, nom
            lambda d: d["security"]["ownership"][0].update(owner="nobody"),
            lambda d: d["security"].update(matrix={"/api/x": ["admin"]}),
            lambda d: d["security"]["rate_limit"][0].update(limit=5000),
            lambda d: d["api"].update(base_url="ftp://x"),
            lambda d: d["api"].update(user="nobody"),
            lambda d: d.pop("api"),
            lambda d: d["kinds"]["be.api"].update(cmd=["x"]),
            lambda d: d["security"].update(unauth_status=[99]),
        ]
        for m in muts:
            d = self.base()
            m(d)
            with self.assertRaises(config.ConfigError):
                config.parse(d)


class OpenApiTest(unittest.TestCase):
    def test_operations_and_match(self):
        ops = openapi.operations(fake_api.OPENAPI)
        keys = {o.key for o in ops}
        self.assertIn("GET /api/applications/{appId}", keys)
        health = openapi.find(ops, "GET /api/health")
        self.assertFalse(health.requires_auth)
        self.assertTrue(openapi.find(ops, "GET /api/me").requires_auth)
        self.assertTrue(openapi.matches("* /api/admin/**", openapi.find(ops, "GET /api/admin/leak")))
        self.assertFalse(openapi.matches("POST /api/admin/**", openapi.find(ops, "GET /api/admin/leak")))
        self.assertTrue(openapi.matches("GET /api/*/{appId}", openapi.find(ops, "GET /api/applications/{appId}")))
        self.assertFalse(openapi.matches("GET /api/*", openapi.find(ops, "GET /api/applications/{appId}")))

    def test_sample(self):
        doc = fake_api.OPENAPI
        self.assertEqual(openapi.sample(doc, {"$ref": "#/components/schemas/Note"}), {"text": "sinov"})
        self.assertEqual(openapi.sample(doc, {"type": "integer", "minimum": 5}), 5)
        self.assertEqual(openapi.sample(doc, {"type": "string", "enum": ["A", "B"]}), "A")

    def test_validator_openapi_features(self):
        s = {"type": "object", "properties": {"n": {"type": "string", "nullable": True},
                                              "v": {"oneOf": [{"type": "integer"}, {"type": "string"}]},
                                              "a": {"type": "array", "maxItems": 1}}}
        self.assertEqual(validate({"n": None, "v": 1, "a": [1]}, s), [])
        self.assertTrue(validate({"v": 1.5}, s))
        self.assertTrue(validate({"a": [1, 2]}, s))

    def test_yaml_rejected(self):
        with self.assertRaises(openapi.OpenApiError):
            openapi.load(str(FIXTURES / "x.yaml"), ["localhost"])


class StaticTest(TmpHome):
    CHECKSTYLE = """<checkstyle><file name="{repo}/src/A.java">
      <error line="3" severity="error" message="Missing javadoc" source="com.puppycrawl.JavadocCheck"/>
      <error line="9" severity="warning" message="Line too long" source="com.puppycrawl.LineLengthCheck"/>
    </file></checkstyle>"""
    SPOTBUGS = """<BugCollection><BugInstance type="NP_NULL" priority="1"><ShortMessage>Null</ShortMessage>
      <SourceLine sourcepath="demo/A.java" start="7"/></BugInstance>
      <BugInstance type="DM_STR" priority="3"/></BugCollection>"""
    PMD = """<pmd xmlns="http://pmd.sourceforge.net/report/2.0.0"><file name="/x/B.java">
      <violation beginline="4" rule="UnusedVariable" priority="3">unused</violation></file></pmd>"""
    SARIF = json.dumps({"runs": [{"results": [
        {"ruleId": "java/sql-injection", "level": "error", "message": {"text": "SQL injection"},
         "locations": [{"physicalLocation": {"artifactLocation": {"uri": "src/C.java"}, "region": {"startLine": 12}}}]},
        {"ruleId": "note", "level": "note", "message": {"text": "n"}}]}]})

    def test_parsers(self):
        repo = self.tmp
        files = {"checkstyle": self.CHECKSTYLE.format(repo=repo), "spotbugs": self.SPOTBUGS, "pmd": self.PMD,
                 "sarif": self.SARIF}
        got = {}
        for name, text in files.items():
            p = self.tmp / f"{name}.out"
            p.write_text(text)
            got[name] = static.PARSERS[name](p, repo)
        self.assertEqual(got["checkstyle"][0][:3], ("error", "JavadocCheck", "src/A.java:3"))
        self.assertEqual([f[0] for f in got["spotbugs"]], ["error", "info"])
        self.assertEqual(got["pmd"][0][:2], ("warning", "UnusedVariable"))
        self.assertEqual(got["sarif"][0][:3], ("error", "java/sql-injection", "src/C.java:12"))

        cases, msg = static.to_cases(got["checkstyle"], "error")
        self.assertEqual([c.status for c in cases], ["failed"])
        self.assertIn("ogohlantirish 1", msg)
        cases, _ = static.to_cases(got["checkstyle"], "warning")
        self.assertEqual(len(cases), 2)
        cases, _ = static.to_cases(got["pmd"], "error")
        self.assertEqual([c.status for c in cases], ["passed"])

    def test_static_kind_end_to_end(self):
        repo = git_repo(self.tmp / "be")
        script = self.tmp / "lint.py"
        script.write_text("import pathlib,sys\n"
                          "p=pathlib.Path('build/reports/checkstyle'); p.mkdir(parents=True, exist_ok=True)\n"
                          f"(p/'main.xml').write_text({self.CHECKSTYLE.format(repo=repo)!r})\n"
                          "sys.exit(1)\n")
        data = {"project": {"name": "demo"}, "repos": {"be": {"path": str(repo)}},
                "kinds": {"be.static": {"repo": "be", "cmd": [os.sys.executable, str(script)],
                                        "reports": ["build/reports/checkstyle/*.xml"], "parser": "checkstyle"}}}
        _, _, res = runner.run(config.parse(data))
        su = res["suites"][0]
        self.assertEqual(su["status"], "failed")
        self.assertEqual(len(su["cases"]), 1)
        self.assertIn("xato 1", su["message"])


class DockerTest(TmpHome):
    def test_integration_requires_docker(self):
        repo = git_repo(self.tmp / "be")
        data = {"project": {"name": "demo"}, "repos": {"be": {"path": str(repo)}},
                "kinds": {"be.integration": {"repo": "be", "cmd": ["true"], "requires": ["docker"]}}}
        with mock.patch.object(runner, "docker_ok", return_value=(False, "Docker ishlamayapti")):
            _, _, res = runner.run(config.parse(data))
        su = res["suites"][0]
        self.assertEqual(su["status"], "error")
        self.assertIn("Docker", su["message"])


if __name__ == "__main__":
    unittest.main()
