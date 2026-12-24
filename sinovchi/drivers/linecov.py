"""Python kod qamrovi: `python linecov.py <natija.json> <repo> <modul> [argumentlar…]` — `python -m modul` o'rnida yuradi.

Tashqi paketsiz: Python 3.12+ dagi `sys.monitoring`. Har qator bir marta belgilanadi, shuning uchun testlar deyarli sekinlashmaydi.
Alohida jarayonda yurgan kod o'lchanmaydi. Bu fayl tekshirilayotgan loyihaning Python'ida ishlaydi: sinovchi import qilinmasin.
"""
import json
import os
import runpy
import sys


def main():
    out, root, module = sys.argv[1], os.path.realpath(sys.argv[2]) + os.sep, sys.argv[3]
    sys.argv = [module, *sys.argv[4:]]
    sys.path[0] = os.getcwd()                    # `python -m` kabi
    mon, seen, names = sys.monitoring, {}, {}
    tool = next(i for i in (mon.COVERAGE_ID, 3, 4) if mon.get_tool(i) is None)
    mon.use_tool_id(tool, "sinovchi")

    def line(code, n):
        f = names.get(code.co_filename)
        if f is None:
            p = os.path.realpath(code.co_filename)
            f = names[code.co_filename] = p if p.startswith(root) else ""
        if f:
            seen.setdefault(f, set()).add(n)
        return mon.DISABLE

    mon.register_callback(tool, mon.events.LINE, line)
    mon.set_events(tool, mon.events.LINE)
    try:
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    finally:
        with open(out, "w", encoding="utf-8") as fh:
            json.dump({k: sorted(v) for k, v in list(seen.items())}, fh)


if __name__ == "__main__":
    main()
