"""Elixir: `mix test --trace` matn chiqishi (JUnit uchun loyihaga paket qo'shish kerak bo'lardi)."""
import re

from ..redact import redact
from ..results import MSG_LIMIT, Case

_MODULE = re.compile(r"^([A-Z][\w.]*) \[(\S+)\]$")
_TEST = re.compile(r"^\s+\* (.+?) \((?:(\d+(?:\.\d+)?)ms|skipped|excluded)\) \[L#(\d+)\]$")
_FAIL = re.compile(r"^\s+\d+\) (.+) \(([A-Z][\w.]*)\)$")
_BUILD = re.compile(r"^(?:== Compilation error in file (\S+) ==|\*\* \((?:\w*Error|Mix)\) .*)")


def parse_mix_test(text: str, repo=None) -> list:
    cases, module, seen = {}, "", False
    lines = [ln.rsplit("\r", 1)[-1] for ln in text.replace("\r\n", "\n").split("\n")]      # --trace satrni `\r` bilan qayta yozadi
    for i, line in enumerate(lines):
        if m := _MODULE.match(line):
            module, seen = m[1], True
        elif m := _TEST.match(line):
            cases[module, m[1]] = Case(name=m[1], classname=module, status="passed" if m[2] else "skipped", duration=float(m[2] or 0) / 1000)
        elif (m := _FAIL.match(line)) and (c := cases.get((m[2], m[1]))):
            body = []
            for x in lines[i + 1:]:
                if _FAIL.match(x) or x.startswith("  * ") or _MODULE.match(x) or x.startswith("Finished in "):
                    break
                body.append(x.strip())
            if len(body) > 1 and re.match(r"\S+:\d+$", body[0]):       # joyi emas, sababi oldinda tursin
                body.append(body.pop(0))
            c.status, c.message = "failed", redact("\n".join(body).strip())[:MSG_LIMIT]
        elif not seen and (m := _BUILD.match(line)):
            return [Case(name="kompilyatsiya", classname=m[1] or "mix", status="error", message=redact("\n".join([line, *lines[i + 1:i + 6], *lines[max(0, i - 25):i]]).strip())[:MSG_LIMIT])]
    return list(cases.values())
