"""Qaysi satr yurganini yozib boradi: Python har ochilganda `PYTHONPATH` orqali o'zi yuklaydi, test ochgan alohida jarayonda ham.

Har satr birinchi marta yurganda darhol yoziladi: jarayon majburan o'chirilsa ham yo'qolmaydi. Ko'rinishi: fayl, satr, kod bloki (qayerdan
boshlangani va nomi) — `def` satri yurgani funksiya chaqirilgani emas. Bu fayl tekshirilayotgan loyihaning Python'ida ishlaydi: sinovchi import qilinmasin.
"""
import os
import sys


def _start(mon=getattr(sys, "monitoring", None), out=os.environ.get("SINOVCHI_LINES"), root=os.environ.get("SINOVCHI_LINES_ROOT"),
           open_=os.open, write=os.write, close=os.close, pid=os.getpid, real=os.path.realpath, flags=os.O_WRONLY | os.O_APPEND | os.O_CREAT):
    if not (mon and out and root):                       # Python 3.12 dan eski: yozuv bo'lmaydi, o'lchanmagani aytiladi
        return
    tool = next((i for i in (4, 3) if mon.get_tool(i) is None), None)
    if tool is None:
        return
    root, names = os.path.join(real(root), ""), {}

    def line(code, n):
        f = names.get(code.co_filename)
        if f is None:
            p = real(code.co_filename)
            f = names[code.co_filename] = p[len(root):] if p.startswith(root) and "\n" not in p and "\t" not in p else ""
        if f:
            try:
                fd = open_(f"{out}/{pid()}.py.txt", flags, 0o600)
                try:
                    write(fd, f"{f}\t{n}\t{code.co_firstlineno}\t{code.co_name}\n".encode("utf-8", "surrogateescape"))
                finally:
                    close(fd)
            except OSError:
                pass
        return mon.DISABLE

    mon.use_tool_id(tool, "sinovchi-lines")
    mon.register_callback(tool, mon.events.LINE, line)
    mon.register_callback(tool, mon.events.PY_START, lambda code, _: line(code, code.co_firstlineno))      # tanasi `def` satrida bo'lsa LINE kelmaydi
    mon.set_events(tool, mon.events.LINE | mon.events.PY_START)


def _next():
    """Muhitning o'z `sitecustomize` i bo'lsa, u ham yuklanadi; bu papka import yo'lidan chiqadi."""
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != here]
    me = sys.modules.pop("sitecustomize", None)
    try:
        import sitecustomize  # noqa: F401
    except ModuleNotFoundError as e:
        if e.name != "sitecustomize":
            raise
        if me is not None:
            sys.modules["sitecustomize"] = me


_next()
_start()
