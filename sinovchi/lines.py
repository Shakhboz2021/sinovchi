"""Commit'da o'zgargan satrlar testda yurganmi (0023).

`plan` test buyruqlariga o'lchovni ulaydi, `seen` natijani o'qiydi, `look` bitta faylning o'zgargan satrlarini solishtiradi. Hech narsa
o'rnatilmaydi. O'lchab bo'lmasa sababi qaytadi, hukm import qoidasiga tayanadi. Satr yurgani natijasi tekshirilganini bildirmaydi.
"""
import ast
import io
import json
import os
import re
import shutil
import subprocess
import tokenize
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlparse

HOOKS = Path(__file__).with_name("hooks")
LOOSE = ("<listcomp>", "<dictcomp>", "<setcomp>", "__annotate__", "__conditional_annotations__")     # Python versiyasiga qarab alohida blok emas yoki chaqirilmaydi


@dataclass
class Look:
    ran: list = field(default_factory=list)
    missed: list = field(default_factory=list)


def added(patch: str) -> tuple:
    """`git diff -U0` dan: (yangi satr raqamlari, faqat o'chirilgan joylar soni)."""
    new, gone = [], 0
    for m in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", patch, re.M):
        n = int(m[2]) if m[2] is not None else 1
        new += range(int(m[1]), int(m[1]) + n)
        gone += not n
    return new, gone


def spans(nums: list) -> str:
    """[6, 9, 10, 11] → «6, 9-11»."""
    out = []
    for n in sorted(nums):
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in out[:6]) + (" …" if len(out) > 6 else "")


# --- Python ---

def _blocks(code) -> dict:
    """{satr: {(blok boshi, nomi)}} — kompilyator bergani."""
    out, todo = {}, [code]
    while todo:
        c = todo.pop()
        if c.co_name not in LOOSE and not c.co_name.startswith("<generic"):
            for _, _, n in c.co_lines():
                if n:
                    out.setdefault(n, set()).add((c.co_firstlineno, c.co_name))
        todo += [x for x in c.co_consts if hasattr(x, "co_lines")]
    return out


def _first(node) -> int:
    return min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", ()))])


def _idle(node) -> bool:
    """Yuradigan narsasi yo'q: izoh satri, `pass`, `...`, `global`."""
    return isinstance(node, (ast.Pass, ast.Global, ast.Nonlocal)) or isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)


def _owners(tree) -> tuple:
    """({satr: shu satr tegishli bo'lgan eng ichki buyruq}, faqat tur tekshiruvchi o'qiydigan satrlar)."""
    own, typing = {}, set()

    def go(node):
        for x in ast.iter_child_nodes(node):
            if isinstance(x, ast.stmt):
                body = getattr(x, "body", None) or (x.cases if isinstance(x, ast.Match) else None)
                end = (max(x.lineno, _first(body[0]) - 1) if isinstance(body[0], ast.stmt) else x.lineno) if body else x.end_lineno
                for n in range(_first(x), end + 1):
                    own[n] = x
                if isinstance(x, ast.If) and getattr(x.test, "id", getattr(x.test, "attr", "")) == "TYPE_CHECKING":
                    typing.update(range(x.body[0].lineno, x.body[-1].end_lineno + 1))
            go(x)
    go(tree)
    return own, typing


def python(text: str, nums: list, hits: set) -> Look:
    """`hits` — {(satr, blok boshi, blok nomi)}. SyntaxError chaqiruvchiga o'tadi."""
    tree, out = ast.parse(text), Look()
    blocks, (own, typing) = _blocks(compile(text, "x", "exec", dont_inherit=True)), _owners(tree)
    real, ran, at = set(), {h[1:] for h in hits}, {h[0] for h in hits}
    for t in tokenize.generate_tokens(io.StringIO(text).readline):
        if t.type not in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER):
            real.update(range(t.start[0], t.end[0] + 1))
    for n in nums:
        x = own.get(n)
        if n not in real or n in typing or x is not None and _idle(x):
            continue
        if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if all(_idle(b) for b in x.body):
                continue
            ok = (_first(x), x.name) in ran                # e'loni emas, o'zi chaqirilgan bo'lsin
            ok = ok and all((n, *b) in hits or b in ran for b in blocks.get(n, ()) if b[1] != "<module>")
        elif isinstance(x, ast.Assert):                  # xabari faqat yiqilganda yuradi
            ok = any(m in at for m in range(x.lineno, x.end_lineno + 1))
        elif n in blocks:
            ok = all((n, *b) in hits or n == b[0] and b in ran for b in blocks[n])
        elif x is not None:                              # ko'p satrli buyruqning davomi
            ok = any(m in at for m in range(_first(x), (x.lineno if getattr(x, "body", None) else x.end_lineno) + 1))
        else:                                            # `else:`, `finally:`
            continue
        (out.ran if ok else out.missed).append(n)
    return out


def _python_env(k, repo: Path, out: Path):
    old = k.env.get("PYTHONPATH", os.environ.get("PYTHONPATH", ""))
    return replace(k, env={**k.env, "PYTHONPATH": os.pathsep.join(filter(None, [str(HOOKS), old])), "SINOVCHI_LINES": str(out), "SINOVCHI_LINES_ROOT": str(repo)}), ""


def _python_seen(out: Path, repo: Path) -> dict:
    got = {}
    for f in out.glob("*.py.txt"):
        for x in f.read_text(encoding="utf-8", errors="surrogateescape").splitlines():
            p = x.split("\t")
            if len(p) == 4 and p[1].isdigit() and p[2].isdigit():
                got.setdefault(p[0], set()).add((int(p[1]), int(p[2]), p[3]))
    return got


# --- Go, Ruby, Rust: vosita hisobotidagi satrlar ---

# e'lon satri hisobotda bo'lmasa, uning tanasi (keyingi satr) hal qiladi, boshqa satr esa oldingisiga tegishli
HEAD = {".go": re.compile(r"\s*(?:func\b|case\b|default\s*:)"), ".rb": re.compile(r"\s*(?:def|when|in|rescue|else)\b"),
        ".rs": re.compile(r"\s*(?:pub(?:\([^)]*\))?\s+)?(?:const\s+|async\s+|unsafe\s+)*fn\b")}
# tanadan tashqaridagi e'lonlar: yuradigan satri yo'q, faylning o'zi yurgan bo'lsa yetarli
DECL = {".go": re.compile(r"(?:type|const|var|\)|\t\w)"), ".rb": re.compile(r"(?!)"), ".rs": re.compile(r"\s*(?:pub\b.*)?(?:struct|enum|const|static|type|trait|impl|mod)\b|\s+(?:pub\s+)?\w+\s*:|#!?\[")}
MUTE = {".go": re.compile(r"\s*(?://.*|/\*.*|\*.*|[\]})\s,;]*|package\b.*|import\b.*|(?:[\w.]+\s+)?\"[^\"]*\")$"),
        ".rb": re.compile(r"\s*(?:#.*|(?:end|else|ensure|begin)\b[\s)\]},.]*|[\]})\s,]*)$"),
        ".rs": re.compile(r"\s*(?://.*|/\*.*|\*.*|[\]})\s,;]*|(?:pub\s+)?(?:use|mod)\b.*;)$")}


def report(ext: str, text: str, nums: list, marks: set) -> Look:
    """`marks` — {(boshi, oxiri, yurganmi, turi)}; turi "m" — metod: `def` satri yuklanganda ham «yuradi», shuning uchun chaqirilgani alohida."""
    src, out, line, calls = text.splitlines(), Look(), {}, {}
    for a, b, hit, kind in marks:
        if kind == "m":
            calls[a] = calls.get(a, False) or hit
        else:
            for n in range(a, b + 1):
                line[n] = line.get(n, False) or hit
    known = sorted(line)
    for n in nums:
        if n > len(src) or MUTE[ext].match(src[n - 1]):
            continue
        if n in calls:
            ok = calls[n]
        elif n in line:
            ok = line[n]
        elif not known:
            ok = False
        elif HEAD[ext].match(src[n - 1]):
            ok = line[next((m for m in known if m > n), known[-1])]
        elif DECL[ext].match(src[n - 1]):
            ok = any(line.values())
        else:
            ok = line[next((m for m in reversed(known) if m < n), known[0])]
        (out.ran if ok else out.missed).append(n)
    return out


def _go_plug(k, repo: Path, out: Path):
    if [Path(x).name for x in k.cmd[:1]] + k.cmd[1:2] != ["go", "test"]:
        return None, "buyruq `go test` emas"
    if any(re.match(r"--?(?:test\.)?cover(?:profile|pkg)\b", x) for x in k.cmd):
        return None, "buyruqda o'z qamrov sozlamasi bor"
    return replace(k, cmd=[*k.cmd[:2], f"-coverprofile={out / 'go.out'}", "-coverpkg=./...", *k.cmd[2:]]), ""


def _go_read(out: Path, repo: Path) -> dict:
    f, got, mods = out / "go.out", {}, []
    if not f.is_file():
        return got
    for m in [p for p in repo.rglob("go.mod") if "vendor" not in p.parts]:
        name = re.search(r'^module\s+"?([^\s"]+)', m.read_text(encoding="utf-8", errors="replace"), re.M)
        if name:
            mods.append((name[1] + "/", m.parent.relative_to(repo)))
    for x in re.finditer(r"^(\S.*\.go):(\d+)\.\d+,(\d+)\.\d+ \d+ (\d+)$", f.read_text(encoding="utf-8", errors="replace"), re.M):
        mod = max((q for q in mods if x[1].startswith(q[0])), key=lambda q: len(q[0]), default=None)
        if mod:
            got.setdefault((mod[1] / x[1][len(mod[0]):]).as_posix(), set()).add((int(x[2]), int(x[3]), x[4] != "0", "l"))
    return got


def _ruby_plug(k, repo: Path, out: Path):
    lock = repo / "Gemfile.lock"
    if lock.is_file() and re.search(r"^\s+simplecov \(", lock.read_text(encoding="utf-8", errors="replace"), re.M):
        return None, "loyihada simplecov bor, ikkita o'lchov birga ishlamaydi"
    old = k.env.get("RUBYOPT", os.environ.get("RUBYOPT", ""))
    if " " in str(HOOKS):
        return None, "Sinovçi yo'lida bo'sh joy bor"      # RUBYOPT bo'sh joyni ajratuvchi deb oladi
    return replace(k, env={**k.env, "RUBYOPT": f"-r{HOOKS / 'lines.rb'} {old}".strip(), "SINOVCHI_LINES": str(out), "SINOVCHI_LINES_ROOT": str(repo)}), ""


def _ruby_read(out: Path, repo: Path) -> dict:
    got, marks = {}, set()
    for f in out.glob("*.rb.txt"):
        for x in f.read_text(encoding="utf-8", errors="surrogateescape").splitlines():
            p = x.split("\t")
            if p[0] == "F":
                marks = got.setdefault(p[1], set())
            elif p[0] == "L":
                marks.add((int(p[1]), int(p[1]), p[2] != "0", "l"))
            elif p[0] == "M":
                marks.add((int(p[1]), int(p[2]), p[3] != "0", "m"))
    return got


def _say(*cmd) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _llvm() -> Path | None:
    """`rustc` bilan bir xil LLVM vositalari: boshqa versiyasi profilni o'qiy olmaydi."""
    v = _say("rustc", "-vV")
    host, major = re.search(r"^host: (\S+)", v, re.M), re.search(r"^LLVM version: (\d+)", v, re.M)
    if not (host and major):
        return None
    places = [Path(_say("rustc", "--print", "sysroot").strip()) / "lib/rustlib" / host[1] / "bin"]
    places += [Path(p).parent for p in (shutil.which("llvm-cov"), shutil.which(f"llvm-cov-{major[1]}")) if p]
    places += [Path(p) for p in ("/opt/homebrew/opt/llvm/bin", "/usr/local/opt/llvm/bin", f"/usr/lib/llvm-{major[1]}/bin")]
    return next((p for p in places if (p / "llvm-profdata").is_file() and re.search(rf"LLVM version {major[1]}\.", _say(str(p / "llvm-cov"), "--version"))), None)


def _rust_plug(k, repo: Path, out: Path):
    if Path(k.cmd[0]).name != "cargo" or "test" not in k.cmd:
        return None, "buyruq `cargo test` emas"
    env = {**os.environ, **k.env}
    home = Path(env.get("CARGO_HOME") or Path.home() / ".cargo")
    conf = [d / n for d in (home, *(p / ".cargo" for p in (repo, *repo.parents))) for n in ("config.toml", "config")]
    if any(env.get(x) for x in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS")) or any(f.is_file() and "rustflags" in f.read_text(encoding="utf-8", errors="replace") for f in conf):
        return None, "loyihada o'z rustflags sozlamasi bor"
    if not _llvm():
        return None, "rustc bilan bir xil versiyali llvm-cov topilmadi"
    return replace(k, env={**k.env, "RUSTFLAGS": "-Cinstrument-coverage", "LLVM_PROFILE_FILE": str(out / "%p-%m.profraw"), "CARGO_TARGET_DIR": str(out / "target")}), ""


def _rust_read(out: Path, repo: Path) -> dict:
    raw, tools, got, root = sorted(str(p) for p in out.glob("*.profraw")), _llvm(), {}, repo.resolve()
    if not (raw and tools):
        return got
    (out / "raw.txt").write_text("\n".join(raw), encoding="utf-8")
    _say(str(tools / "llvm-profdata"), "merge", "-sparse", "-f", str(out / "raw.txt"), "-o", str(out / "all.profdata"))
    done = set()
    for p in sorted((out / "target").rglob("*")):        # joyi cargo versiyasiga qarab har xil
        if p.suffix not in ("", ".exe") or p.name.startswith("build-script") or not p.is_file() or not os.access(p, os.X_OK) or p.stat().st_ino in done:
            continue
        done.add(p.stat().st_ino)                        # cargo bitta faylni ikki joyga bog'laydi
        name = None
        for x in _say(str(tools / "llvm-cov"), "export", "-format=lcov", "-instr-profile", str(out / "all.profdata"), str(p)).splitlines():
            if x.startswith("SF:"):
                f = Path(x[3:]).resolve()
                name = f.relative_to(root).as_posix() if f.is_relative_to(root) else None
            elif name and x.startswith("DA:"):
                n, c = x[3:].split(",")[:2]
                got.setdefault(name, set()).add((int(n), int(n), c != "0", "l"))
    return got


# --- JavaScript, TypeScript ---

JS = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts")
JS_MUTE = re.compile(r"\s*(?://.*|/\*.*|\*.*|[\]})\s,;]*|(?:}\s*)?(?:else|finally|try)\s*\{?|['\"]use \w+['\"];?)$")
ALTERED = ("?", 0, 0, 0, 0, False)                         # belgi: fayl yurishdan oldin o'zgartirilgan, joylari mos emas
RAW = "\0v8"                                             # belgi: faqat o'zgartirilmasdan yurgan JS o'lchangan


def _js_plug(k, repo: Path, out: Path):
    names = {Path(x).name for x in k.cmd}
    if any(x.startswith("--coverage") or x == "--collectCoverage" for x in k.cmd):
        return None, "buyruqda o'z qamrov sozlamasi bor"
    if "vitest" in names:
        has = [n for n in ("v8", "istanbul") if any((d / "node_modules/@vitest" / f"coverage-{n}").exists() for d in (repo, *repo.parents))]
        if not has:
            return None, "loyihada @vitest/coverage-v8 yo'q"
        add = ["--coverage.enabled", f"--coverage.provider={has[0]}", "--coverage.reporter=json", f"--coverage.reportsDirectory={out / 'js'}", "--coverage.reportOnFailure=true",
               *(f"--coverage.thresholds.{x}=0" for x in ("lines", "functions", "branches", "statements"))]
    elif "jest" in names:                                # loyihaning o'z chegarasi buyruqni yiqitmasin
        add = ["--coverage", "--coverageReporters=json", f"--coverageDirectory={out / 'js'}", "--coverageThreshold={}"]
    else:
        return replace(k, env={**k.env, "NODE_V8_COVERAGE": str(out / "v8")}), ""
    return replace(k, cmd=[*k.cmd, *add]), ""


def _js_only(k, files):
    """O'zgargan fayllar loyihaning o'z qamrov ro'yxatidan tashqarida qolsa ham o'lchansin. Nomi bo'yicha: ildiz har paketda boshqa."""
    flag = "--coverage.include=" if "--coverage.enabled" in k.cmd else "--collectCoverageFrom=" if "--coverageReporters=json" in k.cmd else ""
    names = sorted({re.sub(r"[^\w.-]", "?", PurePosixPath(f).name) for f in files if PurePosixPath(f).suffix in JS})
    return replace(k, cmd=[*k.cmd, *(f"{flag}**/{n}" for n in names)]) if flag else k


def _js_read(out: Path, repo: Path) -> dict:
    """Jest/Vitest: {("s"|"f", boshi, ustuni, oxiri, ustuni, yurganmi)}; V8: ("L", satr, blok boshi, …, yurganmi)."""
    got, root = {}, repo.resolve()

    def rel(p):
        p = Path(p).resolve()
        return p.relative_to(root).as_posix() if p.is_relative_to(root) else None
    f = out / "js/coverage-final.json"
    if f.is_file():
        for name, v in json.loads(f.read_text(encoding="utf-8")).items():
            r = rel(name)
            if r is None:
                continue
            marks = got.setdefault(r, set())
            for i, x in v["statementMap"].items():
                marks.add(("s", x["start"]["line"], x["start"]["column"] or 0, x["end"]["line"], _end(x["end"]["column"]), v["s"][i] > 0))
            for i, x in v["fnMap"].items():
                marks.add(("f", x["decl"]["start"]["line"], x["decl"]["start"]["column"] or 0, x["loc"]["start"]["line"], 0, v["f"][i] > 0))
        return got
    for f in (out / "v8").glob("coverage-*.json"):
        try:
            scripts = json.loads(f.read_text(encoding="utf-8"))["result"]
        except (OSError, ValueError, KeyError):
            continue                                     # jarayon yozib tugatmasdan o'chirilgan
        for s in scripts:
            u = urlparse(s["url"])
            r = rel(unquote(u.path)) if u.scheme == "file" else None
            if r and PurePosixPath(r).suffix in (".js", ".mjs", ".cjs") and "node_modules" not in PurePosixPath(r).parts:
                try:
                    got.setdefault(r, set()).update(_v8((root / r).read_text(encoding="utf-8"), s["functions"]))
                except (OSError, ValueError):
                    got.setdefault(r, set()).add(ALTERED)
    if got:
        got[RAW] = set()
    return got


def _end(column) -> int:
    return column if isinstance(column, int) else 10 ** 6


def _v8(text: str, functions: list) -> set:
    """V8 oraliqlari → satr belgilari. Fayl yurgizishdan oldin o'zgartirilgan bo'lsa (Babel, tsx) joylar mos kelmaydi: ValueError."""
    if not text.isascii():
        text = "".join(c if ord(c) < 0x10000 else "xx" for c in text)       # V8 UTF-16 bo'yicha sanaydi
    whole = next((x["ranges"][0] for x in functions if x["ranges"][0]["startOffset"] == 0 and not x["functionName"]), None)
    if whole is None or whole["endOffset"] != len(text):
        raise ValueError("fayl o'zgartirilib yurgan")
    ranges = sorted(((r["startOffset"], r["endOffset"], r["count"]) for x in functions for r in x["ranges"]), key=lambda r: r[1] - r[0])
    starts, out, at = [(x["ranges"][0]["startOffset"], x["ranges"][0]["count"]) for x in functions if x["ranges"][0] is not whole], set(), 0
    for n, row in enumerate(text.split("\n"), 1):
        body = row.rstrip().rstrip("{").rstrip()
        if body.strip():
            first, last = at + len(row) - len(row.lstrip()), at + len(body) - 1
            for p in (first, last):
                hit = next(r for r in ranges if r[0] <= p < r[1])[2] > 0
                out.add(("L", n, p - at, n, 0, hit))
            out |= {("L", n, 10 ** 6 + p - at, n, 0, c > 0) for p, c in starts if at <= p <= at + len(row)}
        at += len(row) + 1
    return out


def js(text: str, nums: list, marks: set) -> Look:
    src, out, hits = text.splitlines(), Look(), {}
    for *key, hit in marks:                              # bir nechta jarayon yoki test turi: birida yurgani yetarli
        hits[tuple(key)] = hits.get(tuple(key), False) or hit
    lines_, heads, begin, spans_ = {}, {}, {}, []
    for (kind, a, ca, b, cb), hit in hits.items():
        if kind == "L":
            lines_.setdefault(a, []).append(hit)
        elif kind == "f":
            for n in range(a, b + 1):
                heads.setdefault(n, []).append(hit)
        else:
            begin.setdefault(a, []).append(hit)
            spans_.append((b - a, cb - ca, a, b, hit))
    spans_.sort()
    for n in nums:
        if n > len(src) or JS_MUTE.match(src[n - 1]):
            continue
        own = lines_.get(n, []) + heads.get(n, []) + begin.get(n, [])
        if not own:                                      # ko'p satrli buyruqning davomi: eng ichkisi hal qiladi
            own = [next((hit for _, _, a, b, hit in spans_ if a <= n <= b), None)]
            if own == [None]:                            # import, tur, interfeys: fayl yurgan bo'lsa yetarli
                if marks and not hits.values():
                    continue
                own = [any(hits.values())]
        (out.ran if all(own) else out.missed).append(n)
    return out


# --- umumiy ---

# kengaytma → (ulash, o'qish, solishtirish, yozuv chiqmasa sababi)
TOOLS = {".py": (_python_env, _python_seen, python, "o'lchov yozilmadi (Python 3.12+ va PYTHONPATH kerak)"),
         ".go": (_go_plug, _go_read, partial(report, ".go"), "go test hisobot yozmadi"),
         ".rb": (_ruby_plug, _ruby_read, partial(report, ".rb"), "Ruby o'lchovi yozilmadi"),
         ".rs": (_rust_plug, _rust_read, partial(report, ".rs"), "llvm-cov hisobot bermadi"),
         ".js": (_js_plug, _js_read, js, "qamrov hisoboti yozilmadi yoki fayl yurishdan oldin o'zgartirilgan")}


def family(ext: str) -> str:
    """Bitta vosita o'lchaydigan kengaytmalar bitta nom ostida: buyruqqa o'lchov bir marta ulanadi."""
    return ".js" if ext in JS else ext


def reason(ext: str) -> str:
    """O'lchov umuman ishlagan, lekin shu fayl o'lchanmagan bo'lsa."""
    return TOOLS[family(ext)][3] if family(ext) in TOOLS else "bu tilda satrlar o'lchanmaydi"


def plan(kinds: dict, repos: dict, suffixes: set, out: Path, files=()) -> tuple:
    """`files` — o'zgargan kod fayllari. Javobi: (o'lchov ulangan turlar, [(kengaytma, repo papkasi, yozuv papkasi)], {kengaytma: nega o'lchanmaydi})."""
    kinds, jobs, why = dict(kinds), [], {}
    for i, k in kinds.items():
        if k.driver != "command" or "static" in k.kind:
            continue
        where = out / str(len(jobs))                     # bitta buyruqqa bitta papka: tillar uni bitta o'zgaruvchidan o'qiydi
        for ext in sorted({family(x) for x in suffixes} & set(TOOLS)):
            new, reason = TOOLS[ext][0](kinds[i], repos[k.repo].path, where)
            if new is None:
                why.setdefault(ext, reason)
            else:
                kinds[i] = _js_only(new, files) if ext == ".js" else new
                jobs.append((ext, repos[k.repo].path, where))
    return kinds, jobs, why


def reset(jobs: list) -> None:
    for _, _, where in jobs:
        shutil.rmtree(where, ignore_errors=True)
        where.mkdir(parents=True)


def seen(jobs: list, root: Path) -> tuple:
    """({kengaytma: {fayl (git ildizidan): belgilar}}, {kengaytma: nega o'lchanmadi})."""
    got, why = {}, {}
    for ext, repo, where in jobs:
        part = TOOLS[ext][1](where, repo)
        if not part:
            why[ext] = TOOLS[ext][3]
            continue
        pre = repo.resolve().relative_to(root.resolve())
        for f, marks in part.items():
            got.setdefault(ext, {}).setdefault(f if f == RAW else (pre / f).as_posix(), set()).update(marks)
    return got, {e: w for e, w in why.items() if e not in got}


def used(f: str, got: dict) -> bool:
    """Faylning birorta satri testda yurganmi."""
    ext = family(PurePosixPath(f).suffix)
    marks = got.get(ext, {}).get(f, ())
    return bool(marks) if ext == ".py" else any(m[-1] if ext == ".js" else m[2] for m in marks)


def look(root: Path, f: str, nums: list, got: dict) -> Look | None:
    """Bitta faylning o'zgargan satrlari. None — o'lchab bo'lmadi."""
    if f.endswith((".d.ts", ".d.mts", ".d.cts")):
        return Look()                                    # faqat turlar, yuradigan narsasi yo'q
    ext = family(PurePosixPath(f).suffix)
    if ext not in got or RAW in got[ext] and f not in got[ext] and not f.endswith((".js", ".mjs", ".cjs")) or ALTERED in got[ext].get(f, ()):
        return None
    try:
        return TOOLS[ext][2]((root / f).read_text(encoding="utf-8"), nums, got[ext].get(f, set()))
    except (OSError, SyntaxError, ValueError, tokenize.TokenError):
        return None
