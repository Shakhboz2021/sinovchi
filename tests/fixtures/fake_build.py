"""Soxta «build» buyrug'i: JUnit XML yozadi, kerak bo'lsa logga sintetik shaxsiy ma'lumot chiqaradi,
repo'da fayl qoldiradi yoki uxlaydi. Testlarda Gradle/Maven o'rnida ishlatiladi."""
import argparse
import sys
import time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--report")
ap.add_argument("--passed", type=int, default=0)
ap.add_argument("--failed", type=int, default=0)
ap.add_argument("--skipped", type=int, default=0)
ap.add_argument("--flaky", type=int, default=0)
ap.add_argument("--log-pii", action="store_true")
ap.add_argument("--touch")
ap.add_argument("--sleep", type=float, default=0)
ap.add_argument("--exit", type=int)
ap.add_argument("--fail-once", help="holat fayli: birinchi chaqiruvda 1 ta test yiqiladi, keyingisida o'tadi")
a = ap.parse_args()
recovered = False
if a.fail_once:
    state = Path(a.fail_once)
    if not state.exists():
        state.write_text("1")
        a.failed = max(a.failed, 1)
    else:
        recovered = True  # o'sha test (bad0) bu safar o'tadi

if a.sleep:
    time.sleep(a.sleep)
if a.log_pii:
    # sintetik qiymatlar: test karta raqami, ataylab soxta PINFL va telefon
    print("foydalanuvchi telefon +998 90 000 00 00, karta 4111 1111 1111 1111, pinfl 12345678901234")
    print("Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345")
print("BUILD ...")
cases = []
for i in range(a.passed):
    cases.append(f'<testcase classname="demo.CalcTest" name="ok{i}" time="0.01"/>')
if recovered:
    cases.append('<testcase classname="demo.CalcTest" name="bad0" time="0.02"/>')
for i in range(a.failed):
    cases.append(f'<testcase classname="demo.CalcTest" name="bad{i}" time="0.02">'
                 f'<failure message="expected 2 but was 3">trace +998 90 000 00 00</failure></testcase>')
for i in range(a.skipped):
    cases.append(f'<testcase classname="demo.CalcTest" name="skip{i}"><skipped/></testcase>')
for i in range(a.flaky):
    cases.append(f'<testcase classname="demo.CalcTest" name="flaky{i}" time="0.1">'
                 f'<flakyFailure message="first run failed"/></testcase>')
if a.report:
    p = Path(a.report)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f'<?xml version="1.0"?><testsuite name="demo" tests="{len(cases)}">{"".join(cases)}</testsuite>',
                 encoding="utf-8")
if a.touch:
    Path(a.touch).write_text("iz\n", encoding="utf-8")
code = a.exit if a.exit is not None else (1 if a.failed else 0)
sys.exit(code)
