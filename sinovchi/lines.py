"""Commit'da o'zgargan satrlar testda yurganmi (0023).

`plan` test buyruqlariga o'lchovni ulaydi, `seen` natijani o'qiydi, `look` bitta faylning o'zgargan satrlarini solishtiradi. Hech narsa
o'rnatilmaydi. O'lchab bo'lmasa sababi qaytadi, hukm import qoidasiga tayanadi. Satr yurgani natijasi tekshirilganini bildirmaydi.
"""
import ast
import io
import os
import re
import shutil
import subprocess
import tokenize
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path, PurePosixPath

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


# --- umumiy ---

# kengaytma → (ulash, o'qish, solishtirish, yozuv chiqmasa sababi)
TOOLS = {".py": (_python_env, _python_seen, python, "o'lchov yozilmadi (Python 3.12+ va PYTHONPATH kerak)"),
         ".go": (_go_plug, _go_read, partial(report, ".go"), "go test hisobot yozmadi"),
         ".rb": (_ruby_plug, _ruby_read, partial(report, ".rb"), "Ruby o'lchovi yozilmadi"),
         ".rs": (_rust_plug, _rust_read, partial(report, ".rs"), "llvm-cov hisobot bermadi")}


def plan(kinds: dict, repos: dict, suffixes: set, out: Path) -> tuple:
    """(o'lchov ulangan turlar, [(kengaytma, repo papkasi, yozuv papkasi)], {kengaytma: nega o'lchanmaydi})."""
    kinds, jobs, why = dict(kinds), [], {}
    for i, k in kinds.items():
        if k.driver != "command" or "static" in k.kind:
            continue
        where = out / str(len(jobs))                     # bitta buyruqqa bitta papka: tillar uni bitta o'zgaruvchidan o'qiydi
        for ext in sorted(suffixes & set(TOOLS)):
            new, reason = TOOLS[ext][0](kinds[i], repos[k.repo].path, where)
            if new is None:
                why.setdefault(ext, reason)
            else:
                kinds[i] = new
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
            got.setdefault(ext, {}).setdefault((pre / f).as_posix(), set()).update(marks)
    return got, {e: w for e, w in why.items() if e not in got}


def look(root: Path, f: str, nums: list, got: dict) -> Look | None:
    """Bitta faylning o'zgargan satrlari. None — o'lchab bo'lmadi."""
    ext = PurePosixPath(f).suffix
    if ext not in got:
        return None
    try:
        return TOOLS[ext][2]((root / f).read_text(encoding="utf-8"), nums, got[ext].get(f, set()))
    except (OSError, SyntaxError, ValueError, tokenize.TokenError):
        return None
