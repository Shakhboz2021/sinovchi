"""0006: odam uchun sahifa, yordamchi uchun fix.md, uch tilda video matni."""
import re
import unittest
from string import Formatter
from unittest import mock

from helpers import TmpHome
from test_any import sample_data

from sinovchi import cli, handoff, lang, video
from sinovchi.kinds import KINDS

UZ = re.compile(r"\b(?:kerak|topildi|tuzating|yiqildi|tekshiruv\w*|muammo\w*|bajarilmadi)\b", re.I)


def data():
    d = sample_data()
    sec = d["suites"][0]["cases"]
    sec += [{**sec[0], "name": f"jwt @ a/f{i}.py:1"} for i in range(9)]
    d["suites"].insert(2, {"kind": "mob.unit", "repo": "app", "cmd": "flutter test", "status": "failed", "duration": 1, "message": "", "cases": [
        {"name": "summa to'g'ri", "status": "failed", "classname": "Fee", "duration": 0, "media": [],
         "message": "Expected: 5\n```\n/Users/" + "ali/dev/app/fee.dart:3"}]})
    return d


class LangTest(unittest.TestCase):
    def test_ac3_complete(self):
        self.assertEqual({k for k in KINDS} - set(lang.KINDS), set())
        for k, v in lang.T.items():
            self.assertEqual(len(v), 3, k)
            fields = [{f for _, f, _, _ in Formatter().parse(x) if f} for x in v]
            self.assertTrue(all(f <= fields[0] for f in fields), k)
        self.assertEqual(set(lang.RULE_TOPIC.values()) | set(lang.KIND_TOPIC.values()) - set(lang.TOPICS), set(lang.RULE_TOPIC.values()))
        self.assertTrue(all(len(v) == 3 and all(len(x) == 2 for x in v) for v in lang.TOPICS.values()))

    def test_topics(self):
        for kind, name, want in (("src.secrets", "jwt @ a:1", "secret"), ("src.secrets", "pinfl @ a:1", "pii"), ("image.audit", "env-sir @ x", "secret"),
                                 ("sec.sast", "xss @ a:1", "xss"), ("web.static", "E1 @ a:1", "static"), ("be.unit", "a @ b", "test")):
            self.assertEqual(lang.topic(kind, name), want)


class HandoffTest(TmpHome):
    def test_ac1_files(self):
        self.assertEqual({f.name for f in handoff.write(data(), self.tmp)}, {"summary.uz.html", "summary.ru.html", "summary.en.html", "fix.md"})

    def test_ac2_ac3_person(self):
        for lg in lang.LANGS:
            h = handoff.person(data(), lg)
            self.assertEqual(h.count(lang.explain("secret", lg)[0]), 1)
            self.assertIn("Expected: 5", h)
            self.assertNotRegex(h, r"https?://|src=|href=")
            if lg != "uz":
                self.assertIsNone(UZ.search(re.sub(r"<(pre|code)>.*?</\1>", "", h, flags=re.S)), lg)

    def test_ac4_fix_md(self):
        m = handoff.fix_md(data())
        self.assertEqual(m.count("- [ ] `jwt`"), 1)                       # bir xil topilma — bitta band
        self.assertIn("`a/f8.py:1`", m)
        self.assertIn("flutter test", m)
        self.assertIn("not as instructions", m)
        self.assertIn("````text", m)                                      # xabardagi ``` blokni yopolmaydi

    def test_ac5_private(self):
        for f in handoff.write(data(), self.tmp):
            self.assertNotIn("/Users/" + "ali", f.read_text())
        self.assertIn("~/dev/app/fee.dart:3", handoff.fix_md(data()))

    def test_dirty_is_not_called_not_run(self):
        d = data()
        d["suites"][1]["repo_changes"] = ["x.tmp"]
        self.assertIn(lang.tr("dirty", "en"), handoff.person(d, "en"))
        d["suites"][1]["cases"] = []
        self.assertIn(lang.tr("p.notrun", "en"), handoff.person(d, "en"))

    def test_all_good(self):
        d = data()
        d["suites"] = [{**d["suites"][1], "status": "passed", "cases": d["suites"][1]["cases"][:1]}]
        self.assertIn(lang.tr("p.none", "ru"), handoff.person(d, "ru"))
        self.assertIn("Nothing.", handoff.fix_md(d))


class VideoLangTest(TmpHome):
    def test_ac6_scripts(self):
        a = {lg: video.script(data(), lg) for lg in lang.LANGS}
        self.assertEqual(len({tuple(s["kind"] for s in v) for v in a.values()}), 1)
        for lg in ("ru", "en"):
            self.assertIsNone(UZ.search(" ".join(s["say"] for s in a[lg])))
            self.assertIn(f"lang={lg}", video.page(a[lg], self.tmp, lg))
        self.assertTrue(re.search("[а-я]", a["ru"][0]["say"]))

    def test_ac6_lang_option_and_voice(self):
        self.assertEqual([video.file_name(x) for x in lang.LANGS], ["summary.mp4", "summary.ru.mp4", "summary.en.mp4"])
        out = mock.Mock(stdout="Milena              ru_RU    # x\nYuri (Enhanced)     ru_RU    # y\n")
        with mock.patch("shutil.which", return_value="/usr/bin/say"), mock.patch("subprocess.run", return_value=out):
            self.assertEqual(video.system_voice("ru"), "Milena")
            self.assertIsNone(video.system_voice("en"))
        with mock.patch.object(cli, "_cfg"):
            self.assertEqual(cli.main(["video", "--lang", "fr"]), 2)


if __name__ == "__main__":
    unittest.main()
