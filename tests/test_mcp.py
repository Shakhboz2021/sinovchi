import io
import json
import os
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from helpers import TmpHome, git_repo

from sinovchi import cli, connect, handoff, mcp, paths
from sinovchi import run as runner

V = mcp.META + "protocolVersion"
MODERN = {V: "2026-07-28", mcp.META + "clientCapabilities": {}}


def ask(method, params=None, id_=1):
    return mcp.handle(json.dumps({"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}))


def result(n, message="xato", kind="be.unit", status="failed"):
    cases = [{"name": f"t{i}", "status": status, "message": message, "classname": "K"} for i in range(n)]
    return {"project": "demo", "run_id": "r", "started": "2026-01-01T00:00:00", "status": "failed", "gaps": [],
            "summary": {"cases": n, "passed": 0, "failed": n, "error": 0, "skipped": 0},
            "suites": [{"kind": kind, "repo": "app", "status": "failed", "cases": cases, "cmd": "pytest"}]}


class ProtocolTest(unittest.TestCase):
    def test_old_handshake(self):
        for v in mcp.LEGACY:
            self.assertEqual(ask("initialize", {"protocolVersion": v})["result"]["protocolVersion"], v)
        r = ask("initialize", {"protocolVersion": "1999-01-01"})["result"]
        self.assertEqual((r["protocolVersion"], r["serverInfo"]["name"]), ("2025-11-25", "sinovchi"))
        self.assertEqual(ask("ping")["result"], {})
        tools = ask("tools/list")["result"]
        self.assertEqual(set(tools), {"tools"})

    def test_new_requests(self):
        r = ask("server/discover", {"_meta": MODERN})["result"]
        self.assertEqual((r["resultType"], r["supportedVersions"], r["cacheScope"]), ("complete", ["2026-07-28"], "public"))
        self.assertIn(mcp.META + "serverInfo", r["_meta"])
        r = ask("tools/list", {"_meta": MODERN})["result"]
        self.assertEqual((r["resultType"], r["ttlMs"] > 0), ("complete", True))
        e = ask("tools/list", {"_meta": {**MODERN, V: "2030-01-01"}})["error"]
        self.assertEqual((e["code"], e["data"]), (-32022, {"supported": ["2026-07-28"], "requested": "2030-01-01"}))
        self.assertEqual(ask("tools/list", {"_meta": {V: "2026-07-28"}})["error"]["code"], -32602)

    def test_old_client_probe_falls_back(self):                 # `_meta` siz discover — eski server kabi rad etiladi
        self.assertEqual(ask("server/discover")["error"]["code"], -32601)

    def test_bad_messages(self):
        for line, code in (("{", -32700), ("[]", -32600), ('{"id":1,"method":"ping"}', -32600), ('{"jsonrpc":"2.0","id":null,"method":"ping"}', -32600),
                           ('{"jsonrpc":"2.0","id":1,"method":"ping","params":[]}', -32602), ('{"jsonrpc":"2.0","id":1,"method":"yoq"}', -32601)):
            self.assertEqual(mcp.handle(line)["error"]["code"], code, line)
        self.assertIsNone(mcp.handle('{"jsonrpc":"2.0","method":"notifications/initialized"}'))
        self.assertEqual(ask("tools/call", {"name": "fix_code"})["error"]["code"], -32602)

    def test_no_tool_changes_the_project(self):
        self.assertEqual(set(mcp.TOOLS), {"get_problems", "get_context", "get_impact", "run_checks", "run_status", "list_projects"})
        self.assertEqual([n for n, (_, t) in mcp.TOOLS.items() if not t["annotations"]["readOnlyHint"]], ["run_checks"])


class BriefTest(unittest.TestCase):
    def test_nothing_is_lost_and_limit_holds(self):
        d, skip, seen = result(60, "uzun matn " * 80), 0, []
        while True:
            t = handoff.brief(d, 2000, skip)
            self.assertLessEqual(len(t), 2000)
            got = [x.split(" ")[3] for x in t.splitlines() if x[:1].isdigit()]
            self.assertTrue(got)
            seen += got
            if "use skip=" not in t:
                break
            skip = int(t.rsplit("skip=", 1)[1].rstrip("."))
        self.assertEqual(seen, [f"t{i}" for i in range(60)])

    def test_longest_single_problem_fits(self):
        d = result(1, ("x" * 400 + "\n") * 30)
        d["suites"][0]["cases"][0]["name"] = "n" * 900
        self.assertLessEqual(len(handoff.brief(d, mcp.MIN_LIMIT)), mcp.MIN_LIMIT)

    def test_same_note_once(self):
        d = result(0)
        d["suites"] = [{"kind": "sec.sast", "repo": "_all", "status": "failed", "cases": [
            {"name": f"tls @ a.py:{i}", "status": "failed", "message": f"Bir xil izoh. Qatorlar: {i}, 9."} for i in (1, 2)]}]
        t = handoff.brief(d)
        self.assertEqual(t.count("Bir xil izoh"), 1)
        self.assertIn("lines 2, 9", t)

    def test_check_that_did_not_run_is_listed(self):
        d = result(0)
        d["suites"] = [{"kind": "be.unit", "repo": "app", "status": "error", "cases": [], "message": "gradle topilmadi"}]
        self.assertIn("gradle topilmadi", handoff.brief(d))
        d["suites"] = []
        self.assertIn("No problems found", handoff.brief(d))


class ServerTest(TmpHome):
    def setUp(self):
        super().setUp()
        self.repo = git_repo(self.tmp / "app")
        (self.repo / "tests").mkdir()
        (self.repo / "pyproject.toml").write_text("[project]\nname = 'calc'\nversion = '1'\n")
        (self.repo / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        (self.repo / "tests" / "test_calc.py").write_text(
            "import unittest\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(1, 2), 4)\n")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["init", str(self.repo), "--name", "app"]), 0)

    def call(self, name, **args):
        r = ask("tools/call", {"name": name, "arguments": args})["result"]
        return r["isError"], r["content"][0]["text"]

    def test_run_then_problems(self):
        self.assertEqual(self.call("get_problems"), (True, "'app' was not checked yet. Call run_checks."))
        t = time.time()
        bad, text = self.call("run_checks", kinds=["be.unit"])
        self.assertEqual((bad, time.time() - t < 5), (False, True), text)
        bad, text = self.call("run_checks")
        self.assertTrue(bad and "already going" in text, text)
        mcp._CHILD["app"].wait(60)
        text = self.call("run_status")[1]
        self.assertIn("Finished", text)
        self.assertIn("failed 1", text)
        text = self.call("get_problems")[1]
        self.assertIn("test_add", text)
        self.assertNotIn(str(Path.home()), text)

    def test_run_that_dies_is_not_finished(self):
        old, mcp.command = mcp.command, lambda: [sys.executable, "-c", "print('buzildi')"]
        try:
            self.call("run_checks")
            mcp._CHILD["app"].wait(20)
        finally:
            mcp.command = old
        text = self.call("run_status")[1]
        self.assertIn("without a result", text)
        self.assertIn("buzildi", text)

    def test_other_process_with_same_number_is_not_our_run(self):
        f = mcp._job("app")
        f.parent.mkdir(parents=True, exist_ok=True)
        mcp._CHILD.pop("app", None)
        f.write_text(json.dumps({"pid": os.getpid(), "started": 0, "before": ""}))
        self.assertNotIn("Running", self.call("run_status")[1])

    def test_wrong_arguments(self):
        for name, args, want in (("get_problems", {"project": "../app"}, "No project"), ("run_checks", {"kinds": ["yoq"]}, "Unknown checks"),
                                 ("run_checks", {"kinds": "be.unit"}, "must be array"), ("get_impact", {}, "Missing argument: file"),
                                 ("get_problems", {"proyekt": "app"}, "Unknown argument"), ("get_problems", {"skip": True}, "must be integer"),
                                 ("get_impact", {"file": "../../etc/passwd"}, "has no file"), ("get_problems", {"run": "../x"}, "No such run")):
            bad, text = self.call(name, **args)
            self.assertTrue(bad and want in text, (name, args, text))
        self.assertEqual(runner.list_runs("app"), [])

    def test_context_and_impact(self):
        self.assertFalse(self.call("get_context")[0])            # hali o'rganilmagan bo'lsa — o'zi o'rganadi
        full = self.call("get_context", max_chars=60000)[1]
        self.assertIn("newer changes are not here", full)
        self.assertNotIn(str(Path.home()) + "/", full)
        title = next(x[3:] for x in full.splitlines() if x.startswith("## "))
        self.assertTrue(self.call("get_context", section=title)[1].startswith(f"## {title}"))
        bad, text = self.call("get_context", section="yoq")
        self.assertTrue(bad and title in text)
        text = self.call("get_impact", file="calc.py")[1]
        self.assertIn("tests/test_calc.py", text)

    def test_print_inside_a_tool_stays_out_of_the_protocol(self):
        fn, tool = mcp.TOOLS["list_projects"]
        mcp.TOOLS["list_projects"] = (lambda a: print("shovqin") or "javob", tool)
        out, err = io.StringIO(), io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(self.call("list_projects"), (False, "javob"))
        finally:
            mcp.TOOLS["list_projects"] = (fn, tool)
        self.assertEqual((out.getvalue(), err.getvalue()), ("", "shovqin\n"))

    def test_project_by_folder(self):
        other = git_repo(self.tmp / "other")
        with redirect_stdout(io.StringIO()):
            cli.main(["init", str(other), "--name", "other"])
        bad, text = self.call("get_problems")
        self.assertTrue(bad and "Say which project" in text, text)
        old = os.getcwd()
        os.chdir(self.repo / "tests")
        try:
            self.assertIn("'app' was not checked", self.call("get_problems")[1])
        finally:
            os.chdir(old)

    def test_real_process(self):
        """`connect` bergan buyruqning o'zi: stdout'da faqat protokol, kirish yopilsa chiqadi."""
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                 {"jsonrpc": "2.0", "method": "notifications/initialized"},
                 {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_projects", "arguments": {}}}]
        p = subprocess.run(connect.server(), input="\n".join(json.dumps(x) for x in lines) + "\n", capture_output=True, text=True, timeout=60)
        out = [json.loads(x) for x in p.stdout.splitlines()]
        self.assertEqual(([x["id"] for x in out], p.returncode), ([1, 2], 0))
        self.assertIn("- app: not checked yet", out[1]["result"]["content"][0]["text"])


class ConnectTest(TmpHome):
    def go(self, *a):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(a))
        return code, out.getvalue() + err.getvalue()

    def test_every_assistant_gets_the_server(self):
        rows = connect.table()
        self.assertGreaterEqual(len([x for x in rows if not x["local"]]), 4)
        self.assertGreaterEqual(len([x for x in rows if x["local"]]), 2)
        ids = {x["id"] for x in rows}
        for x in rows:
            self.assertTrue(x["doc"].startswith("https://"))
            if "command" in x:
                self.assertTrue(x["command"].endswith(" mcp"), x)
            elif "config" in x:
                s = json.loads(x["config"])["mcpServers"]["sinovchi"]
                self.assertEqual([s["command"], *s["args"]], connect.server())
            else:
                self.assertLessEqual(set(x["via"]), ids)
            self.assertIn(x["name"], connect.text(x))

    def test_command_writes_nothing(self):
        before = sorted(self.tmp.rglob("*"))
        self.assertEqual(self.go("connect")[0], 0)
        self.assertEqual(sorted(self.tmp.rglob("*")), before)
        self.assertEqual(self.go("connect", "yoq")[0], 2)
        self.assertEqual(len(json.loads(self.go("connect", "--json")[1])), len(connect.table()))

    def test_brief_command(self):
        repo = git_repo(self.tmp / "app")
        self.go("init", str(repo), "--name", "app")
        self.go("run", "-p", "app", "-q")
        code, out = self.go("brief", "-p", "app")
        self.assertEqual(code, 0)
        self.assertIn("Project app, run", out)
        self.assertEqual(self.go("brief", "-p", "app", "--chars", "10")[0], 2)
        self.assertTrue(paths.runs_dir("app").is_dir())


if __name__ == "__main__":
    unittest.main()
