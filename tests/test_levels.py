"""0019: raqamlar nimani bildiradi — test darajasi, qoida va standart, oqibat."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import TmpHome

from sinovchi import handoff, lang, levels, video, why


def suite(kind, *st, status="passed", names=None, covers=(), msg=""):
    return {"kind": kind, "repo": "r", "cmd": "", "status": status, "duration": 0, "message": msg, "covers": list(covers),
            "cases": [{"name": (names or {}).get(i, f"t{i}"), "status": x, "message": "m", "classname": "K", "refs": list(covers), "media": []} for i, x in enumerate(st)]}


def data(*suites):
    cases = [c for s in suites for c in s["cases"]]
    n = {k: sum(c["status"] == k for c in cases) for k in ("passed", "failed", "error", "skipped")}
    return {"project": "demo", "run_id": "r1", "started": "2026-01-01T00:00:00", "status": "failed", "gaps": [], "summary": {"cases": len(cases), **n}, "suites": list(suites)}


FULL = data(suite("be.unit", "passed", "failed", "skipped"), suite("web.unit", "passed"), suite("mob.widget", "failed"),
            suite("mob.unit:Ios", "failed", names={0: "yig'ilmadi: A.swift:3"}), suite("mob.unit", status="error", msg="vosita topilmadi"),
            suite("sec.sast", "skipped", "skipped", names={0: "tls-tekshiruvsiz @ a.py:1", 1: "tls-tekshiruvsiz @ b.py:1"}, covers=("CWE-295", "MASVS-NETWORK-1")),
            suite("src.formats", "passed"), suite("sec.infra", status="not_applicable"), suite("regression", "passed"))


class LevelsTest(TmpHome):
    def test_tests_by_level(self):
        r = {x["id"]: x for x in levels.tests(FULL)}
        self.assertEqual({k: r["unit"][k] for k in ("all", "passed", "failed", "skipped", "broken")}, {"all": 4, "passed": 2, "failed": 1, "skipped": 1, "broken": ["r", "r"]})
        self.assertEqual((r["ui"]["all"], r["ui"]["failed"]), (1, 1))
        self.assertEqual([k for k, v in r.items() if not v["ran"]], ["joint", "e2e"])

    def test_rule_checks_are_not_tests(self):
        r = levels.checks(FULL)
        self.assertEqual([(x["kind"], x["bad"], x["warn"]) for x in r], [("sec.sast", 0, 2), ("src.formats", 0, 0)])
        self.assertEqual(r[0]["by"], ["CWE", "OWASP MASVS"])

    def test_every_check_kind_is_counted_once(self):
        own = [k for _, v in levels.TESTS for k in v]
        self.assertEqual(len(own), len(set(own)))
        self.assertTrue(set(own) <= set(lang.KINDS))

    def test_standards_only_when_linked(self):
        std = {x["name"]: x for x in levels.used(FULL)}
        self.assertEqual(std["OWASP MASVS"]["found"], 1)
        self.assertNotIn("ISO/IEC 25010", std)
        say = " ".join(x["say"] for x in video.script(FULL))
        self.assertIn("OWASP MASVS", say)
        self.assertIn("sertifikat emas", say)
        old = data(suite("src.formats", "passed"))
        self.assertIn(lang.tr("say.std.none", "uz"), " ".join(x["say"] for x in video.script(old)))

    def test_video_says_what_the_numbers_are(self):
        for lg in lang.LANGS:
            sl = {x["kind"]: x for x in video.script(FULL, lg)}
            self.assertIn(lang.tr("lw.unit", lg), sl["tests"]["say"])
            self.assertEqual(sl["off"]["rows"], ["joint", "e2e"])
            for x in ("joint", "e2e"):
                self.assertIn(lang.tr(f"off.{x}", lg), sl["off"]["say"])
            h = video.page(video.script(FULL, lg), self.tmp, lg)
            self.assertIn("CWE-295", h)
            self.assertIn(lang.risk("tls", lg).split("'")[0], h)

    def test_problem_names_its_standard(self):
        d = data(suite("sec.sast", "failed", names={0: "tls-tekshiruvsiz @ a.py:1"}, covers=("CWE-295",)))
        x = next(x for x in video.script(d) if x["kind"] == "problem")
        self.assertIn("CWE-295", x["tag"])
        self.assertIn(lang.risk("tls", "uz"), x["say"])

    def test_no_tests_at_all(self):
        self.assertNotIn("tests", [x["kind"] for x in video.script(data(suite("bin.audit", "passed")))])

    def test_page_for_a_person(self):
        for lg in lang.LANGS:
            h = handoff.person(FULL, lg).replace("&#x27;", "'")
            for x in (lang.tr("lv.e2e", lg), lang.tr("lv.off", lg), lang.tr("lv.ok", lg, ok=2, all=4), lang.risk("test", lg, "ui")):
                self.assertIn(x, h)


class SpecificTest(unittest.TestCase):
    """Muammo umumiy gap bilan emas: modul, fayl, qator, sabab."""

    def test_build_failure_says_module_file_and_reason(self):
        s = suite("mob.unit", "failed", names={0: "yig'ilmadi: Tests/Home/CardTests.swift:10"})
        s["repo"], s["cases"][0]["message"] = "App-Features", "extra argument 'columns' in call"
        for lg, words in (("uz", ("App-Features", "CardTests.swift", "10-qator", "columns", "ortiqcha")), ("ru", ("App-Features", "строка 10", "лишний")),
                          ("en", ("App-Features", "line 10", "extra argument"))):
            sl = {x["kind"]: x for x in video.script(data(s), lg)}
            for w in words:
                self.assertIn(w, sl["problem"]["say"])
            self.assertIn("App-Features", sl["tests"]["say"])
            self.assertIn("extra argument 'columns' in call", sl["problem"]["msg"])          # asl xabar ham turadi
            self.assertIn(why.cause("extra argument 'columns' in call", lg).split("«")[0], handoff.person(data(s), lg))

    def test_known_reasons(self):
        for msg, want in (("cannot find 'Foo' in scope", "Foo"), ("error: Unresolved reference: bar", "bar"), ("No module named 'numpy'", "numpy"),
                          ("cannot convert value of type 'Int' to expected argument type 'String'", "«Int» berilgan, «String» kerak"),
                          ("There's no constant named 'x' in 'AppPath'.", "«x»"), ("Traceback\nAssertionError: 1 != 3", "«1» va «3»"),
                          ("Expected: <5>\n  Actual: <4>", "kutilgani: 5, chiqqani: 4"), ("A.swift:13: Expectation failed: a.count == 7", "a.count == 7"),
                          ('XCTAssertEqual failed: ("nil") is not equal to ("beta")', "«nil» va «beta»"), ("hisobot topilmadi (x); chiqish kodi 0", "xatosiz tugadi"),
                          ("hisobot topilmadi (x); chiqish kodi 1", "xato bilan to'xtadi"), ("missing argument for parameter 'id' in call", "majburiy «id»")):
            self.assertIn(want, why.cause(msg, "uz"), msg)
            self.assertTrue(why.cause(msg, "ru") and why.cause(msg, "en"))
        self.assertEqual(why.cause("segmentation fault", "uz"), "")                         # taxmin qilinmaydi

    def test_unknown_reason_points_to_the_screen(self):
        s = suite("be.unit", "failed")
        s["cases"][0]["message"] = "segmentation fault"
        x = next(x for x in video.script(data(s)) if x["kind"] == "problem")
        self.assertIn(lang.tr("d.raw", "uz"), x["say"])
        self.assertIn("segmentation fault", x["msg"])

    def test_failed_test_place(self):
        i = {"rule": "", "repo": "app", "name": "pul to'g'ri", "where": "pul to'g'ri", "message": "lib/fee.dart 12:5\nExpected: 5\nActual: 4"}
        d = why.detail(i, "test", "uz")
        self.assertEqual((d["module"], d["test"], d["file"], d["line"]), ("app", "pul to'g'ri", "fee.dart", "12"))


class LinkTest(TmpHome):
    """Gapiring ulashda tokenizers: bor-yo'qligi va Tokenizer.encode (1.x da yo'q)."""

    def link(self, tokenizers):
        m, lib = self.tmp / "gapiring", self.tmp / "lib"
        (m / "runtime").mkdir(parents=True)
        (m / "large").mkdir()
        (m / "runtime" / "pocket_onnx.py").write_text("")
        lib.mkdir()
        for x in ("numpy", "soundfile", "onnxruntime"):
            (lib / f"{x}.py").write_text("")
        (lib / "tokenizers.py").write_text(tokenizers)
        with mock.patch.dict(os.environ, {"PYTHONPATH": str(lib), "PYTHONDONTWRITEBYTECODE": "1"}):
            return video.link(str(m))

    def test_good_library_is_linked(self):
        self.assertTrue(self.link("class Tokenizer:\n    def encode(self): pass\n").is_file())

    def test_library_without_encode_is_refused(self):
        with self.assertRaisesRegex(video.VideoError, r"no attribute 'encode'.*pip install \"tokenizers<0\.23\""):
            self.link("class Tokenizer: pass\n")
        self.assertFalse(video.tts_file().exists())

    def test_missing_library_is_refused(self):
        with self.assertRaisesRegex(video.VideoError, r"No module named 'tokenizers'.*pip install \"tokenizers<0\.23\""):
            self.link("raise ModuleNotFoundError(\"No module named 'tokenizers'\")\n")


class VoiceTest(unittest.TestCase):
    def test_terms_keep_their_form(self):
        self.assertEqual([video.brand(x) for x in ("bts-ios", "mening-ilovam", "crm_api", "app")], ["BTS iOS", "mening ilovam", "CRM API", "app"])
        with mock.patch.object(video.paths, "config_dir", return_value=Path("/yoq")):
            for say, want in (("OWASP Top 10, CWE Top 25", "ouvasp top ten, si-dabalyu-ii top tventi fayv"), ("Oldingi run'ga", "Oldingi ran'ga"), ("Build bo'lmadi", "bild bo'lmadi"),
                              ("«root», BigIPadTests.swift, 10-qator", "rut, Big iPad Tests svift, 10-qator"),
                              ("BTS iOS, UI va API", "bi-ti-es iOS, yu-ay va ey-pi-ay"), ("Ui, qurunish, runet", "Ui, qurunish, runet")):     # so'z ichidagi «run» tegilmaydi
                self.assertEqual(video.voiced(say), want)
        self.assertEqual(video.voiced("OWASP Top 10, run", "en"), "OWASP Top 10, run")

    def test_standards_are_read_one_by_one(self):
        two = [{"name": "OWASP MASVS (x)", "about": ""}, {"name": "IETF RFC", "about": ""}]
        rows = next(x for x in video.script(FULL) if x["kind"] == "standards")["rows"]
        self.assertTrue(rows)
        with mock.patch.object(video.levels, "used", return_value=[{**rows[0], **t} for t in two]):
            x = next(x for x in video.script(FULL) if x["kind"] == "standards")
        self.assertIn("OWASP MASVS. IETF RFC. ", x["voice"])
        self.assertIn("OWASP MASVS va IETF RFC", x["say"])

    def test_voice_gets_the_readable_text(self):
        d = {**data(suite("be.unit", "passed")), "project": "bts-ios"}
        self.assertIn("BTS iOS", video.script(d)[0]["say"])
        with mock.patch.object(video, "_run") as run, mock.patch.object(video.wave, "open"):
            try:
                video._voice([{"say": "ekrandagi matn", "voice": "OWASP Top 10"}], Path("/yoq"), {"python": "py", "model": "m"}, "m1")
            except TypeError:                                    # soxta wav uzunligi bo'linmaydi — bu yerda kerak emas
                pass
        self.assertEqual(json.loads(run.call_args.kwargs["input"])[0]["text"], "ouvasp top ten")

    def test_own_spelling_wins(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(video.paths, "config_dir", return_value=Path(t)):
            (Path(t) / "say.uz.tsv").write_text("# izoh\nOWASP\tovosp\nPayme\tpeymi\n", encoding="utf-8")
            self.assertEqual(video.voiced("OWASP, Payme, run"), "ovosp, peymi, ran")

    def test_run_is_not_translated(self):
        root = Path(video.__file__).parent
        word = "yugur" + "ish"
        self.assertEqual([f.name for f in root.rglob("*") if f.suffix in (".py", ".toml", ".json") and word in f.read_text(encoding="utf-8").lower()], [])


class RiskTest(unittest.TestCase):
    def test_every_topic_has_a_consequence(self):
        self.assertEqual(set(lang.TOPICS) - set(lang.RISK), set())
        self.assertTrue(all(len(v) == 3 and all(v) for v in lang.RISK.values()))
        self.assertEqual({f"test.{k}" for k, _ in levels.TESTS} - set(lang.RISK), set())

    def test_failed_test_by_level(self):
        self.assertEqual(levels.of(["be.unit", "web.e2e"]), "e2e")
        g = {"topic": "test", "kinds": ["mob.widget"], "items": []}
        self.assertEqual(handoff.danger(g, "uz"), lang.RISK["test.ui"][0])
        self.assertEqual(handoff.danger({**g, "kinds": ["plagin.tur"]}, "uz"), lang.RISK["test"][0])
        self.assertIn("What could happen: ", handoff.fix_md(FULL))


if __name__ == "__main__":
    unittest.main()
