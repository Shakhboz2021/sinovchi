"""Python testlari: `python -m unittest -v` va `pytest -v` chiqishidan Case'lar.

Hisobot fayli yozdirilmaydi (repo'da iz qolmasin) — natija logdan o'qiladi.
"""
import re
from pathlib import Path

from ..redact import redact
from ..results import MSG_LIMIT, Case

# --- unittest ---

_UT_HEAD = re.compile(r"^(\w+) \(([\w.]+)\)")
_UT_STATUS = re.compile(r"(?:^|\.\.\. )(ok|FAIL|ERROR|skipped(?: (['\"])(.*)\2)?|expected failure|unexpected success)\s*$")
_UT_BLOCK = re.compile(r"^(FAIL|ERROR|UNEXPECTED SUCCESS): (\w+) \(([\w.]+)\)")
_SEP_EQ = "=" * 70
_SEP_DASH = "-" * 70
_UT_MAP = {"ok": "passed", "FAIL": "failed", "ERROR": "error", "expected failure": "passed",
           "unexpected success": "failed"}


def _ut_ids(name: str, ident: str) -> tuple:
    """(classname, name). Python 3.11+ qavsda to'liq id beradi (mod.Class.test), eskisi — mod.Class."""
    cls = ident[: -len(name) - 1] if ident.endswith("." + name) else ident
    if cls.startswith("unittest.loader._FailedTest") or cls.startswith("unittest.loader.ModuleImportFailure"):
        return "", f"yuklanish: {name}"
    return cls, name


def parse_unittest(text: str, repo=None) -> list:
    cases, order, pending = {}, [], None
    lines = text.splitlines()
    for line in lines:
        if line.startswith((_SEP_EQ, _SEP_DASH)) or line.startswith("Ran "):
            pending = None
            if line.startswith(_SEP_EQ):
                break  # xatolar bloki boshlandi
            continue
        h = _UT_HEAD.match(line)
        if h and not _UT_BLOCK.match(line):
            pending = _ut_ids(h.group(1), h.group(2))
            rest = line[h.end():]
        elif pending is not None:
            rest = line
        else:
            continue
        m = _UT_STATUS.search(rest)
        if m and pending is not None:
            word = m.group(1)
            st = "skipped" if word.startswith("skipped") else _UT_MAP[word]
            if pending not in cases:
                order.append(pending)
            cases[pending] = Case(name=pending[1], classname=pending[0], status=st,
                                  message=redact(m.group(3) or "") if st == "skipped" else "")
            pending = None
    # FAIL/ERROR bloklari: xabar va ro'yxatda bo'lmagan (masalan, yuklanishda yiqilgan) testlar
    i = 0
    while i < len(lines):
        b = _UT_BLOCK.match(lines[i]) if i and lines[i - 1].startswith(_SEP_EQ) else None
        if not b:
            i += 1
            continue
        key = _ut_ids(b.group(2), b.group(3))
        body = []
        i += 1
        if i < len(lines) and lines[i].startswith(_SEP_DASH):
            i += 1
        while i < len(lines) and not lines[i].startswith(_SEP_EQ) and not (
                lines[i].startswith(_SEP_DASH) and i + 1 < len(lines) and lines[i + 1].startswith("Ran ")):
            body.append(lines[i])
            i += 1
        cut = next((n for n, x in enumerate(body[:5]) if x.startswith(_SEP_DASH)), -1)      # test izohi (docstring) sabab emas
        msg = redact("\n".join(body[cut + 1:]).strip())[:MSG_LIMIT]
        st = {"FAIL": "failed", "ERROR": "error", "UNEXPECTED SUCCESS": "failed"}[b.group(1)]
        c = cases.get(key)
        if c is None:
            order.append(key)
            cases[key] = Case(name=key[1], classname=key[0], status=st, message=msg)
        else:
            if c.status == "passed":  # subTest: test «ok» emas
                c.status = st
            c.message = (c.message + "\n\n" + msg).strip()[:MSG_LIMIT] if c.message else msg
    return [cases[k] for k in order]


# --- pytest ---

_PT_LINE = re.compile(r"^(\S+?::\S.*?) (PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)(?: \((.*?)\))?(?:\s+\[\s*\d+%\])?\s*$")
_PT_SUMMARY = re.compile(r"^(FAILED|ERROR) (\S+)(?: - (.*))?$")
_PT_MAP = {"PASSED": "passed", "FAILED": "failed", "ERROR": "error", "SKIPPED": "skipped", "XFAIL": "passed",
           "XPASS": "failed"}


def _pt_ids(node: str) -> tuple:
    path, _, name = node.partition("::")
    if "::" in name:
        cls, _, name = name.rpartition("::")
        path = f"{path}::{cls}"
    return path, name


def parse_pytest(text: str, repo=None) -> list:
    cases, order = {}, []
    for line in text.splitlines():
        m = _PT_LINE.match(line)
        if m:
            node, word = m.group(1), m.group(2)
            st = _PT_MAP[word]
            prev = cases.get(node)
            if prev is None:
                order.append(node)
                cls, name = _pt_ids(node)
                cases[node] = Case(name=name, classname=cls, status=st,
                                   message=redact(m.group(3) or "") if st == "skipped" else "")
            elif st in ("failed", "error") and prev.status not in ("failed", "error"):
                prev.status = "error"  # test o'tdi, lekin teardown yiqildi
    for line in text.splitlines():
        m = _PT_SUMMARY.match(line.strip())
        if not m:
            continue
        node, msg = m.group(2), redact(m.group(3) or "")[:MSG_LIMIT]
        c = cases.get(node)
        if c is None:  # yig'ishda (collection) yiqilgan fayl
            order.append(node)
            cls, name = _pt_ids(node) if "::" in node else ("", f"yuklanish: {node}")
            cases[node] = Case(name=name, classname=cls, status="error", message=msg)
        elif msg and not c.message:
            c.message = msg
    return [cases[k] for k in order]


# --- aniqlash ---

PY_MARKERS = ("pyproject.toml", "setup.py", "setup.cfg", "tox.ini", "pytest.ini")


def _text(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")[:200_000]
    except OSError:
        return ""


def uses_pytest(repo: Path) -> bool:
    if (repo / "pytest.ini").is_file() or (repo / "conftest.py").is_file() or (repo / "tests" / "conftest.py").is_file():
        return True
    if "[tool.pytest" in _text(repo / "pyproject.toml") or "[pytest]" in _text(repo / "tox.ini") \
            or "[tool:pytest]" in _text(repo / "setup.cfg"):
        return True
    deps = "\n".join(_text(p) for p in repo.glob("requirements*.txt")) + _text(repo / "pyproject.toml")
    return re.search(r"(?mi)^\s*[\"']?pytest\b", deps) is not None


def test_dir(repo: Path) -> str | None:
    for d in ("tests", "test"):
        if (repo / d).is_dir() and any((repo / d).rglob("test*.py")):
            return d
    if any(repo.glob("test_*.py")):
        return "."
    return None


def django_tests(repo: Path) -> bool:
    """`manage.py test` topadigan fayllar: ilova papkalaridagi test*.py (virtual muhitlar hisobga olinmaydi)."""
    if "django" not in _text(repo / "manage.py").lower():
        return False
    apps = [d for d in repo.iterdir() if d.is_dir() and not d.name.startswith(".") and not (d / "pyvenv.cfg").is_file() and d.name != "node_modules"]
    return any(any(d.glob(pat)) for d in [repo, *apps] for pat in ("test*.py", "tests/**/test*.py", "*/test*.py", "*/tests/**/test*.py"))


def is_python(repo: Path) -> bool:
    return any((repo / m).is_file() for m in PY_MARKERS) or any(repo.glob("requirements*.txt")) \
        or test_dir(repo) is not None or django_tests(repo)


def interpreter(repo: Path) -> str:
    for v in (".venv", "venv"):
        p = repo / v / "bin" / "python"
        if p.is_file():
            return str(p)
    return "python3"


# --- ruff (statik tahlil) ---

def uses_ruff(repo: Path) -> bool:
    if (repo / "ruff.toml").is_file() or (repo / ".ruff.toml").is_file() or "[tool.ruff" in _text(repo / "pyproject.toml"):
        return True
    deps = "\n".join(_text(p) for p in repo.glob("requirements*.txt")) + _text(repo / "pyproject.toml")
    return bool(re.search(r"(?im)^\s*[\"']?ruff\b", deps))


def ruff_bin(repo: Path) -> str:
    for v in (".venv", "venv"):
        p = repo / v / "bin" / "ruff"
        if p.is_file():
            return str(p)
    return "ruff"


def parse_ruff(text: str, repo: Path) -> list | None:
    """`ruff check --output-format=json` → [(daraja, qoida, joy, xabar)]; JSON topilmasa None (ruff ishlamadi)."""
    import json
    dec = json.JSONDecoder()
    for m in re.finditer(r"(?m)^[ \t]*\[", text):
        try:
            data, _ = dec.raw_decode(text, m.end() - 1)
        except ValueError:
            continue
        if isinstance(data, list) and all(isinstance(x, dict) and "filename" in x for x in data):
            out = []
            for x in data:
                where = str(x["filename"])
                for a, b in ((Path(where), repo), (Path(where).resolve(), repo.resolve())):
                    try:
                        where = str(a.relative_to(b))
                        break
                    except ValueError:
                        continue
                row = (x.get("location") or {}).get("row", 0)
                out.append(("error", x.get("code") or "syntax", f"{where}:{row}", str(x.get("message", ""))))
            return out
    return None


# --- aniqlash ---

def detect(repo: Path):
    if not is_python(repo):
        return None
    res = {"kinds": {}, "notes": []}
    tdir = test_dir(repo)
    py = interpreter(repo)
    env = {"PYTHONDONTWRITEBYTECODE": "1"}  # __pycache__ qoldirmaslik
    if uses_pytest(repo):
        res["kinds"]["be.unit"] = {"cmd": [py, "-m", "pytest", "-v", "-rfE", "-p", "no:cacheprovider"],
                                   "parser": "pytest", "env": env}
    elif django_tests(repo):
        res["kinds"]["be.unit"] = {"cmd": [py, "manage.py", "test", "-v", "2"], "parser": "unittest", "env": env}
        res["notes"].append("Django: testlar uchun baza kerak bo'lishi mumkin (DATABASES sozlamasi), test bazasi run'dan keyin o'chadi")
    elif tdir:
        res["kinds"]["be.unit"] = {"cmd": [py, "-m", "unittest", "discover", "-s", tdir, "-v"],
                                   "parser": "unittest", "env": env}
    else:
        res["notes"].append("Python: test papkasi (tests/, test/) topilmadi")
    if py != "python3":
        res["notes"].append(f"Python: virtual muhit ishlatiladi — {py}")
    if uses_ruff(repo):
        res["kinds"]["be.static"] = {"cmd": [ruff_bin(repo), "check", "--output-format=json", "--no-cache", "."],
                                     "parser": "ruff"}
    else:
        res["notes"].append("Python: ruff sozlanmagan — statik tahlil qo'shilmadi (mypy hali qo'llanmaydi)")
    return res
