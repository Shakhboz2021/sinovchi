import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import TmpHome, git_repo

from sinovchi import baseline, cli, config, dismiss, handoff, report, results
from sinovchi import run as runner


def data(names, status="failed", kind="sec.sast", suite="failed"):
    return {"suites": [{"kind": kind, "repo": "_all", "status": suite,
                        "cases": [{"name": n, "status": status, "message": "m"} for n in names]}]}


class CompareTest(unittest.TestCase):
    def test_fixed_finding_disappears(self):
        old = data(["tls @ a.py:3", "tls @ a.py:9", "sql @ b.py:1"])
        d = baseline.compare(data(["tls @ a.py:12", "xss @ c.js:1"]), old)
        self.assertEqual([len(d[k]) for k in ("fixed", "still_failing", "new_failures")], [2, 1, 1])
        self.assertEqual((d["new_tests"], d["removed_tests"]), (0, 0))

    def test_not_fixed_when_check_did_not_run(self):
        old = data(["tls @ a.py:3"])
        self.assertEqual(baseline.compare(data([], suite="error"), old)["fixed"], [])

    def test_removed_test_is_not_fixed(self):
        d = baseline.compare(data(["ok"], "passed", "be.unit", "passed"), data(["ok", "yiqilgan"], kind="be.unit"))
        self.assertEqual((len(d["fixed"]), d["removed_tests"]), (1, 1))     # ok tuzaldi, yiqilgan o'chirildi


    def test_test_that_stopped_running(self):
        for before in ("passed", "failed"):
            d = baseline.compare(data(["brauzer"], "skipped", "be.unit", "passed"), data(["brauzer"], before, "be.unit"))
            self.assertEqual((d["fixed"], d["stopped"]), ([], ["be.unit · _all · brauzer"]), before)
        same = data(["brauzer"], "skipped", "be.unit", "passed")
        self.assertEqual(baseline.compare(same, same)["stopped"], [])
        # xatodan ogohlantirishga tushgan topilma — yurmagan test emas
        self.assertEqual(baseline.compare(data(["tls @ a.py:1"], "skipped"), data(["tls @ a.py:1"]))["stopped"], [])
        self.assertEqual(baseline.compare(data(["RFC 8996 eski TLS"], "skipped", "api.rfc"), data(["RFC 8996 eski TLS"], "passed", "api.rfc"))["stopped"], [])

    def test_stopped_test_changes_verdict(self):
        d = {**data(["brauzer"], "skipped", "be.unit", "passed"), "regression": {"stopped": ["be.unit · _all · brauzer"]}}
        level, _, why = report.verdict(d)
        self.assertEqual(level, "conditional")
        self.assertIn("brauzer", why[0])
        d["regression"].update(baseline="r1", fixed=[], new_failures=[], still_failing=[])
        for lang, word in (("uz", "bu safar run bo&#x27;lmagan"), ("ru", "в этот раз нет"), ("en", "did not run this time")):
            page = "".join(handoff._since(d, lang))
            self.assertIn(word, page)
            self.assertIn("brauzer", page)


class DismissTest(TmpHome):
    def setUp(self):
        super().setUp()
        self.repo = git_repo(self.tmp / "be")
        self.write(["tls", "tls"])
        self.toml = self.tmp / "demo.toml"
        self.toml.write_text(config.dumps({"project": {"name": "demo"}, "repos": {"be": {"path": str(self.repo), "stack": "other"}},
                                           "kinds": {"sec.sast": {"repo": "", "driver": "sast"}}}))

    def write(self, what):
        bad = {"tls": "requests.get(u, verify=" + "False)\n"}
        (self.repo / "a.py").write_text("import requests\n" + "".join(bad[w] for w in what))

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main([argv[0], "-c", str(self.toml), *argv[1:]])
        return code, out.getvalue() + err.getvalue()

    def last(self):
        d = runner.find_run("demo", None)
        return d, results.read(d / "results.json")

    def bad(self, status=report.BAD):
        return [c for s in self.last()[1]["suites"] if s["kind"] != "regression" for c in s["cases"] if c["status"] in status]

    def test_whole_flow(self):
        self.cli("run")
        found = self.bad()
        self.assertEqual(len(found), 2, self.last()[1])
        first, second = (c["name"] for c in found)
        original = self.last()[1]

        # sababsiz, noma'lum va oddiy test nomi rad etiladi
        for argv in ((second,), (second, "--reason", "  "), ("yoq @ x.py:1", "--reason", "r"), ("test_x", "--reason", "r")):
            self.assertNotEqual(self.cli("dismiss", *argv)[0], 0, argv)
        self.assertEqual(dismiss.load("demo"), [])

        # aynan tanlangan qatordagisi yopiladi, ikkinchisi qoladi
        self.assertEqual(self.cli("dismiss", second, "--reason", "ichki sinov stendi <b>")[0], 0)
        self.assertEqual([c["name"] for c in self.bad()], [first])
        self.assertEqual(report.verdict(self.last()[1])[0], "no")
        self.assertEqual(self.cli("dismiss", first, "--reason", "shu ham")[0], 0)
        d, now = self.last()
        self.assertNotEqual(report.verdict(now)[0], "no")
        s = now["summary"]
        self.assertEqual((s["failed"], s["dismissed"]), (0, 2))
        self.assertEqual(s["cases"], sum(s[k] for k in ("passed", "failed", "skipped", "error", "flaky", "dismissed")))
        self.assertEqual(results.check(now), [])
        self.assertTrue(now["suites"][0]["message"].endswith("xato emas deb yopilgan: 2, ochiq qolgan xato: 0"), now["suites"][0]["message"])
        for lang, word in (("uz", "Xato emas"), ("ru", "не ошибка"), ("en", "not a problem")):
            page = (d / f"summary.{lang}.html").read_text(encoding="utf-8")
            self.assertIn(word, page)
            self.assertIn("ichki sinov stendi &lt;b&gt;", page)
        self.assertIn("Marked as not a problem (2)", (d / "fix.md").read_text(encoding="utf-8"))
        self.assertIn("ichki sinov stendi", self.cli("dismiss")[1])

        log = self.cli("run")[1]
        self.assertIn("sec.sast (hammasi): passed", log)     # jurnal ham yopilganini biladi
        self.assertIn("xato emas: 2", log)

        # keyingi run'da, qatorlar siljiganda ham amal qiladi va «tuzaldi» emas
        (self.repo / "a.py").write_text("\n\n" + (self.repo / "a.py").read_text())
        self.cli("run")
        self.assertEqual(self.bad(), [])
        self.assertEqual(self.last()[1]["regression"]["fixed"], [])

        # ortiqcha topilma yana ko'rinadi
        self.write(["tls", "tls", "tls"])
        self.cli("run")
        self.assertEqual(len(self.bad()), 1)
        self.assertEqual(len(self.last()[1]["regression"]["new_failures"]), 1)

        # qaytarish: birinchi run avvalgi holiga keladi
        rid = original["run_id"]
        for n in (first, second):
            self.assertEqual(self.cli("dismiss", n, "--undo", "--run", rid)[0], 0)
        back = results.read(runner.find_run("demo", rid) / "results.json")
        self.assertEqual(back, original)
        self.assertNotEqual(self.cli("dismiss", first, "--undo", "--run", rid)[0], 0)

    def test_changed_message_reopens(self):
        self.cli("run")
        name = self.bad()[0]["name"]
        self.cli("dismiss", name, "--reason", "r")
        f = dismiss.path("demo")
        j = json.loads(f.read_text())
        j["items"][0]["message"] = "boshqa"
        f.write_text(json.dumps(j))
        self.cli("run")
        self.assertEqual(len(self.bad()), 2)

    def test_error_suite_stays_error(self):
        s = results.Suite(kind="be.static", repo="be", cmd="x", status="error", cases=[results.Case(name="q @ a:1", status="failed", message="m")])
        dismiss.save("demo", [{"kind": "be.static", "repo": "be", "classname": "", "name": "q @ a", "at": "q @ a:1", "message": "m", "reason": "r", "when": ""}])
        self.assertEqual(dismiss.apply("demo", [s]), 1)
        self.assertEqual(s.status, "error")

    def test_person_page_shows_what_changed(self):
        self.cli("run")
        self.assertNotIn("Oldingi tekshiruvga", handoff.person(self.last()[1], "uz"))
        self.write(["tls"])
        self.cli("run")
        for lang, text in (("uz", "Tuzaldi: 1, yangi muammo: 0, hali turibdi: 1"), ("ru", "Исправлено: 1"), ("en", "Fixed: 1")):
            self.assertIn(text, handoff.person(self.last()[1], lang))


if __name__ == "__main__":
    unittest.main()
