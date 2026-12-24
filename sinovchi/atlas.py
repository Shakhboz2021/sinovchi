"""`.sinovchi` — loyiha xaritasi: fayllar holati, har fayldan o'rganilgani, bog'lanishlar.

Papka uchun `<ildiz>/.sinovchi/` (o'zini git'dan yashiradi), boshqa obyekt uchun bitta `<nom>.sinovchi` fayli. Git ko'radigan fayllar
va git ko'rmaydigan, lekin yig'ma papkada bo'lmagan fayllar mazmuni bo'yicha kuzatiladi; o'zgargani qayta o'qiladi, qolgani — xaritadan.
`.env` ochilmaydi: faqat hajmi va vaqti. Papkadagi xaritaga faqat uni shu kompyuterdagi Sinovçi yozgan bo'lsa ishoniladi.
Bog'lanish importlardan olinadi: DI, refleksiya, API va native chaqiruv ko'rinmaydi.
"""
import functools
import hashlib
import json
import os
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath

from . import paths
from .drivers.anyinput import SKIP_DIRS, TEXT_LIMIT, _decode, is_env, list_files, rel

SCHEMA = 1
NAME = ".sinovchi"
CODE = ("atlas.py", "study.py", "drivers/deps.py", "drivers/infra.py", "drivers/anyinput.py", "drivers/sectest.py")
HASH_LIMIT = 50 * 1024 ** 2                              # bundan katta fayl: hajmi va vaqti
IGNORED_LIMIT = 2000                                     # git ko'rmaydigan bitta papkadan ko'pi bilan
BUILD_DIRS = SKIP_DIRS | {".symlinks", "ephemeral", ".kotlin", ".cxx", ".cache", "coverage", "bin", "obj", "out", ".terraform", ".pytest_cache",
                          ".nuxt", ".turbo", ".parcel-cache", ".angular", ".expo", ".swiftpm", "xcuserdata", ".fvm", ".pub-cache", "vendor"}
NOISE = re.compile(r"(^|/)(?:\.DS_Store|Thumbs\.db|\.flutter-plugins(?:-dependencies)?|[^/]+\.(?:log|iml|pyc|swp|tmp))$")
JUNK = re.compile(r"(^|/)(?:\.DS_Store|Thumbs\.db)$")
DOC = re.compile(r"\.(?:md|markdown|rst|adoc)$|(^|/)(?:LICENSE|CHANGELOG|AUTHORS|NOTICE)[^/]*$|(^|/)\.sinovchi(?:/|$)", re.I)

DART, PY = {".dart"}, {".py"}
JS = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte"}
JVM = {".java", ".kt"}
SWIFT = {".swift"}
LINKED = DART | PY | JS | JVM | SWIFT
# bir faylga emas, hamma testga ta'sir qiladigan kod
SHARED = re.compile(r"(^|/)(?:conftest\.py|setup\.py|flutter_test_config\.dart|[^/]*\.config\.[cm]?[jt]s|[^/]*(?:setup|globals?)[^/]*\.[cm]?[jt]sx?)$", re.I)
RUNNABLE = re.compile(r"(^|/)test_[^/]*\.py$|_test\.(?:py|dart)$|\.(?:test|spec)\.\w+$")
NODE_CORE = set("assert async_hooks buffer child_process cluster console constants crypto dgram diagnostics_channel dns domain events fs http http2 https "
                "inspector module net os path perf_hooks process punycode querystring readline repl stream string_decoder test timers tls tty url util "
                "v8 vm wasi worker_threads zlib".split())


@functools.cache
def code_key() -> str:
    h = hashlib.sha256()
    for f in CODE:
        h.update((Path(__file__).parent / f).read_bytes())
    return h.hexdigest()[:16]


# --- importlar ---

_DART = re.compile(r"^\s*(?:import|export|part)\s+(?!of\b)([^;]+);", re.M)
_QUOTED = re.compile(r"['\"]([^'\"\n]+)['\"]")
_JS = re.compile(r"(?:\bfrom\s*|\bimport\s*\(\s*|\brequire\s*\(\s*|\brequire\.resolve\s*\(\s*|\bmock\s*\(\s*|^\s*import\s*)(['\"`])([^'\"`\n$]+)\1", re.M)
_JS_DYNAMIC = re.compile(r"\b(?:require|import)\s*\(\s*(?!['\"]|`[^`$]*`)[^)\s]|\brequire\.context\b|\bimport\.meta\.glob\b")
_PY = re.compile(r"^[ \t]*(?:from[ \t]+(\.*[\w.]*)[ \t]+import[ \t]+(\([^)]*\)|[^\n#;]+)|import[ \t]+([^\n#;]+))", re.M)
_PY_DYNAMIC = re.compile(r"\bimport_module\s*\(|\b__import__\s*\(|\bpytest_plugins\b|\brunpy\.")
_JVM = re.compile(r"^\s*import\s+(?:static\s+)?([\w.]+(?:\.\*)?)", re.M)
# Swift'da fayllar bir-birini import qilmaydi: modul ichida bog'lanish tur nomi orqali. Faqat yuqori darajadagi, private bo'lmagan e'lonlar
_SWIFT_DECL = re.compile(r"^(?:@\w+(?:\([^)\n]*\))?[ \t]+)*(?:(?:public|open|internal|package|final|indirect|nonisolated|distributed)[ \t]+)*"
                         r"(class|struct|enum|protocol|actor|typealias|extension)[ \t]+([A-Z]\w*)", re.M)
_SWIFT_IMPORT = re.compile(r"^[ \t]*((?:@\w+[ \t]+|public[ \t]+)*)import[ \t]+(?:(?:class|struct|enum|protocol|func|var|typealias)[ \t]+)?(\w+)", re.M)
_SWIFT_SKIP = re.compile(r"/\*.*?\*/|//[^\n]*|#?\"\"\".*?\"\"\"#?", re.S)


def links(ext: str, text: str) -> dict:
    """{"d": importlar, "x": 1 — dinamik import bor, "p" — JVM paketi, "u" — ishlatilgan tur nomlari, "t"/"e" — Swift'da e'lon qilingan
    va kengaytirilgan turlar, "o" — qayta eksport qilingan modullar}."""
    out = {}
    if ext in DART:
        d = [q for stmt in _DART.findall(text) for q in _QUOTED.findall(stmt)]
        d = [q for q in d if not q.startswith("dart:")]
    elif ext in JS:
        d = [m[1] for m in _JS.findall(text)]
        if _JS_DYNAMIC.search(text):
            out["x"] = 1
    elif ext in PY:
        d = []
        for frm, names, plain in _PY.findall(text):
            if frm:
                d.append(frm)
                sep = "" if frm.endswith(".") else "."
                d += [frm + sep + n for n in re.findall(r"(\w+)(?:\s+as\s+\w+)?", names) if n != "as"]
            else:
                d += [x.split()[0] for x in plain.split(",") if x.split()]
        if _PY_DYNAMIC.search(text):
            out["x"] = 1
    elif ext in JVM:
        d = _JVM.findall(text)
        m = re.search(r"^\s*package\s+([\w.]+)", text, re.M)
        out["p"] = m.group(1) if m else ""
        out["u"] = sorted(set(re.findall(r"\b[A-Z]\w*", text)))[:400]
    elif ext in SWIFT:
        text = _SWIFT_SKIP.sub(" ", text)
        found = _SWIFT_IMPORT.findall(text)
        d = [name for _, name in found]
        for k, v in (("o", {n for how, n in found if "@_exported" in how or "public" in how}),
                     ("t", {n for w, n in _SWIFT_DECL.findall(text) if w != "extension"}), ("e", {n for w, n in _SWIFT_DECL.findall(text) if w == "extension"}),
                     ("u", set(re.findall(r"\b[A-Z]\w*", text)))):
            if v:
                out[k] = sorted(v)
    else:
        return {}
    if d:
        out["d"] = sorted(set(d))
    return out


# --- holat ---

def _git(root: Path, *args) -> str | None:
    try:
        p = subprocess.run(["git", "-C", str(root), *args], capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout.decode("utf-8", "surrogateescape") if p.returncode == 0 else None


def ignored(root: Path) -> list:
    """Git ko'rmaydigan, lekin yig'ma papkada bo'lmagan fayllar (local.properties, generatsiya qilingan kod)."""
    if not (root / ".git").exists():
        return []
    out = []
    for x in (_git(root, "ls-files", "-oi", "--exclude-standard", "--directory", "-z") or "").split("\0"):
        if not x or set(PurePosixPath(x).parts) & (BUILD_DIRS | {NAME}):
            continue
        if not x.endswith("/"):
            out.append(root / x)
            continue
        got = []
        for d, dirs, names in os.walk(root / x):
            dirs[:] = [n for n in dirs if n not in BUILD_DIRS and n != NAME and not (Path(d) / n / ".git").exists()]
            got += [Path(d) / n for n in names]
            if len(got) > IGNORED_LIMIT:
                break
        if len(got) <= IGNORED_LIMIT:                    # katta papka — kesh yoki yuklab olingan narsa
            out += got
    return out


def _hash(f: Path, st) -> str:
    if is_env(f) or st.st_size > HASH_LIMIT:
        return f"~{st.st_size}:{st.st_mtime_ns}"
    if f.is_symlink():
        return "@" + hashlib.sha256(os.fsencode(os.readlink(f))).hexdigest()[:20]
    if not f.is_file():
        return "-"                                       # submodule, soket
    h = hashlib.sha256()
    with open(f, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:24]


def look(root: Path, old: dict | None = None) -> dict:
    """Papkaning hozirgi xaritasi. `old` dagi o'zgarmagan fayllar qayta o'qilmaydi. Hech narsa yozilmaydi."""
    from . import study
    known = (old or {}).get("files", {})
    reuse = (old or {}).get("code") == code_key()
    seen, full = list_files(root)
    files, read = {}, 0
    top = root.resolve()
    for f, hidden in [(f, 0) for f in seen] + [(f, 1) for f in ignored(root)]:
        r = rel(f, root).encode("utf-8", "replace").decode("utf-8")
        if (NOISE if hidden else JUNK).search(r) or r.split("/")[0] == NAME or r in files:
            continue
        try:
            st = os.lstat(f)
            was = known.get(r)
            stamp = [st.st_size, st.st_mtime_ns, st.st_ctime_ns]
            if was and was["s"] == stamp and reuse and was.get("i", 0) == hidden:
                files[r] = was
                continue
            e = {"s": stamp, "h": _hash(f, st)}
            if hidden:
                e["i"] = 1
            if not f.is_file():
                e["n"] = 1                               # papkaga symlink, submodule
            if was and was["h"] == e["h"] and reuse and was.get("i", 0) == hidden:
                files[r] = {**was, "s": stamp}
                continue
            read += 1
            if not is_env(f) and f.is_file() and f.resolve().is_relative_to(top):
                fact = study.facts(r, None if st.st_size > TEXT_LIMIT else (lambda f=f: _decode(f.read_bytes())))
                if fact:
                    e["f"] = fact
        except OSError:
            continue                                     # shu orada o'chirilgan yoki o'qib bo'lmaydi
        files[r] = e
    return {"schema": SCHEMA, "tool": "sinovchi", "code": code_key(), "complete": full, "read": read, "files": files}


def hashes(m: dict) -> dict:
    return {r: e["h"] for r, e in m["files"].items()}


def digest(m: dict) -> str:
    return hashlib.sha256(json.dumps(sorted(hashes(m).items())).encode()).hexdigest()[:24]


def changes(old: dict, new: dict) -> list:
    """Ikki `hashes` orasidagi farq: o'zgargan, qo'shilgan va o'chirilgan fayllar."""
    return sorted(r for r in set(old) | set(new) if old.get(r) != new.get(r))


# --- saqlash ---

def _write(f: Path, text: str) -> None:
    tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, f)


def _seal(root: Path) -> Path:
    return paths.data_dir() / "atlas" / hashlib.sha256(os.fsencode(root)).hexdigest()[:24]


def _hidden(d: Path) -> bool:
    try:
        return (d / ".gitignore").read_text(encoding="utf-8") == "*\n"
    except OSError:
        return False


def place(root: Path) -> Path:
    """`.sinovchi` joyi: loyiha ildizi. U symlink, git'da kuzatiladigan yoki yozib bo'lmaydigan bo'lsa — Sinovçi'ning o'z papkasi."""
    d = root / NAME
    if _seal(root).is_file() and not d.is_symlink() and (d / "index.json").is_file() and _hidden(d) and os.access(d, os.W_OK):
        return d                                         # o'zimizniki: git'dan qayta so'ramaymiz
    if not d.is_symlink() and (d.is_dir() or not d.exists()) and os.access(d if d.is_dir() else root, os.W_OK) \
            and not ((root / ".git").exists() and _git(root, "ls-files", "-z", "--", NAME)):
        return d
    return _seal(root).with_suffix(".d")


def load(root: Path) -> dict | None:
    """Oldingi xarita. Begona, buzilgan yoki eski ko'rinishdagisi — None (hammasi qayta o'rganiladi)."""
    try:
        raw = (place(root) / "index.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != _seal(root).read_text(encoding="utf-8").strip():
            return None
        d = json.loads(raw)
        return d if d.get("schema") == SCHEMA else None
    except (OSError, ValueError):
        return None


def save(root: Path, m: dict) -> Path:
    d = place(root)
    d.mkdir(parents=True, exist_ok=True)
    _write(d / ".gitignore", "*\n")                      # birinchi: papka git'da bir lahza ham ko'rinmasin
    raw = json.dumps({k: v for k, v in m.items() if k != "read"}, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    seal = _seal(root)
    seal.parent.mkdir(parents=True, exist_ok=True)
    _write(d / "index.json", raw)
    _write(seal, hashlib.sha256(raw.encode("utf-8")).hexdigest())
    return d


# --- bog'lanish ---

def module(r: str) -> str:
    """Swift moduli yo'ldan: Sources/X/…, Tests/X/… — X; Xcode ilovasida — birinchi papka."""
    parts = r.split("/")
    for i, x in enumerate(parts[:-2]):
        if x in ("Sources", "Tests"):
            return parts[i + 1]
    return parts[0] if len(parts) > 1 else ""


class Graph:
    """Kim kimga bog'liq. `new` — hozirgi fayllar, `old` — oldingi (o'chirilgan va o'zgargan fayllarning eski importlari ham hisobda)."""

    def __init__(self, new: dict, old: dict | None = None, strict: bool = False):
        """strict — testni tushirib qoldirmaslik uchun: qaysi faylni yuklashi noma'lum kod o'z tilidagi hamma faylga bog'liq hisoblanadi."""
        self.files = {**(old or {}), **new}
        self.rev, self.unclear = defaultdict(set), defaultdict(list)
        self.tails, self.pubs, self.deps, self.own, self.packs = defaultdict(set), {}, set(), set(), defaultdict(set)
        for r, e in self.files.items():
            p, f = PurePosixPath(r), e.get("f") or {}
            if p.suffix in PY:
                parts = p.with_suffix("").parts
                parts = parts[:-1] if parts[-1] == "__init__" else parts
                for i in range(len(parts)):
                    self.tails[".".join(parts[i:])].add(r)
            elif p.suffix in JVM:
                self.packs[(f.get("l") or {}).get("p", "")].add(r)
            if f.get("pub"):
                self.pubs[f["pub"]] = p.parent
            self.deps |= set(f.get("npm", []))
            if f.get("pkg"):
                self.own.add(f["pkg"])
        self.stems = defaultdict(set)
        for pack, rs in self.packs.items():
            for r in rs:
                self.stems[(pack, PurePosixPath(r).stem)].add(r)
        self.types, self.exports, self.foreign = defaultdict(set), defaultdict(set), set()
        for src in (new, old or {}):                     # nomi o'zgargan turning eski nomini ishlatganlar ham ko'rinsin
            for r, e in src.items():
                if PurePosixPath(r).suffix in SWIFT:
                    l = (e.get("f") or {}).get("l") or {}
                    for t in l.get("t", []):
                        self.types[t].add(r)
                    self.exports[module(r)] |= set(l.get("o", []))
        for r, e in self.files.items():
            if PurePosixPath(r).suffix in SWIFT:
                ext = set(((e.get("f") or {}).get("l") or {}).get("e", []))
                for t in ext & set(self.types):          # o'z turimiz kengaytmasi — o'sha turning bir qismi
                    self.types[t].add(r)
                if ext - set(self.types):                # String, View kengaytmasi: kim ishlatishi nomidan ko'rinmaydi
                    self.foreign.add(r)
        for src in (new, old or {}):
            for r, e in src.items():
                if src is new or new.get(r) is not e:
                    self._link(r, (e.get("f") or {}).get("l") or {})

        self._shared()
        if strict:
            for r in self.unclear:
                lang = next(x for x in (DART, PY, JS, JVM, SWIFT) if PurePosixPath(r).suffix in x)
                for q in self.files:
                    if PurePosixPath(q).suffix in lang and not RUNNABLE.search(q):      # test faylini hech kim yuklamaydi, yordamchisini — mumkin
                        self._edge(r, q)

    def _shared(self) -> None:
        """Testlar import qilmasa ham, test vositasi o'zi yuklaydigan fayllar: conftest.py, flutter_test_config.dart, jest/vitest sozlamasi."""
        for s in [r for r in self.files if SHARED.search(r)]:
            p = PurePosixPath(s)
            lang = PY if p.suffix in PY else DART if p.suffix in DART else JS
            top = "" if lang is JS or str(p.parent) == "." else f"{p.parent}/"
            for r in self.files:
                if r.startswith(top) and PurePosixPath(r).suffix in lang and self.is_test(r):
                    self._edge(r, s)

    def _link(self, r: str, l: dict) -> None:
        p = PurePosixPath(r)
        ext = p.suffix
        if l.get("x"):
            self.unclear[r].append("dinamik import")
        if ext in JVM:
            pack = l.get("p", "")
            for u in l.get("u", []):
                for q in self.stems.get((pack, u), ()):
                    self._edge(r, q)
        if ext in SWIFT:
            seen, todo = {module(r)}, list(l.get("d", []))
            for x in todo:                               # import qilingan modul va u qayta eksport qilganlari
                if x not in seen:
                    seen.add(x)
                    todo += self.exports.get(x, ())
            own = set(l.get("t", []))
            for u in l.get("u", []):
                if u not in own:
                    for q in self.types.get(u, ()):
                        if module(q) in seen:
                            self._edge(r, q)
            return
        for d in l.get("d", []):
            got = self._dart(p, d) if ext in DART else self._py(p, d) if ext in PY else self._js(r, p, d) if ext in JS else self._jvm(d)
            for q in got:
                self._edge(r, q)

    def _edge(self, src: str, dst: str) -> None:
        if src != dst:
            self.rev[dst].add(src)

    def _have(self, path) -> list:
        q = os.path.normpath(str(path)).replace(os.sep, "/")
        return [q] if q in self.files else []

    def _dart(self, p, d) -> list:
        if d.startswith("package:"):
            name, _, rest = d[8:].partition("/")
            return self._have(self.pubs[name] / "lib" / rest) if name in self.pubs else []
        return self._have(p.parent / d)

    def _py(self, p, d) -> set:
        if d.startswith("."):
            up = len(d) - len(d.lstrip("."))
            base = p.parent
            for _ in range(up - 1):
                base = base.parent
            q = base.joinpath(*[x for x in d.lstrip(".").split(".") if x])
            return set(self._have(f"{q}.py") + self._have(q / "__init__.py"))
        parts, out = d.split("."), set()
        for i in range(1, len(parts) + 1):               # a.b.c — a va a.b paketlarining __init__ i ham bajariladi
            out |= self.tails.get(".".join(parts[:i]), set())
        return out

    def _js(self, r, p, d) -> list:
        def files_at(base):
            for c in [str(base)] + [f"{base}{e}" for e in sorted(JS)] + [f"{base}/index{e}" for e in sorted(JS)]:
                if self._have(c):
                    return self._have(c)
            m = re.search(r"\.[cm]?jsx?$", str(base))    # TS'da './a.js' aslida a.ts
            return next((self._have(str(base)[:m.start()] + e) for e in (".ts", ".tsx", ".mts", ".cts") if self._have(str(base)[:m.start()] + e)), []) if m else []
        d = d.split("?")[0]
        if d.startswith("."):
            return files_at(p.parent / d)
        m = re.match(r"[@~#]/(.+)", d)
        if m:                                            # odatiy taxallus: @/x → src/x yoki x
            for base in [q for q in (*p.parents,)]:
                for sub in ("src", "app", ""):
                    got = files_at(base / sub / m.group(1))
                    if got:
                        return got
        name = "/".join(d.split("/")[:2 if d.startswith("@") else 1])
        if not (d.startswith("node:") or name in NODE_CORE or (name in self.deps and name not in self.own)):
            self.unclear[r].append(f"«{d}» qaysi fayl ekani noma'lum")
        return []

    def _jvm(self, d) -> set:
        head, _, last = d.rpartition(".")
        if last == "*":
            return self.packs.get(head, set()) | self.stems.get(tuple(head.rpartition(".")[::2]), set())
        up, _, cls = head.rpartition(".")
        return self.stems.get((head, last)) or self.stems.get((up, cls)) or self.packs.get(head, set())

    def reach(self, starts) -> dict:
        """{fayl: necha qadam narida} — shu fayllar va ularga bevosita yoki bilvosita bog'liq hamma fayl."""
        out, todo = dict.fromkeys(starts, 0), list(starts)
        for r in todo:
            for q in sorted(self.rev.get(r, ())):
                if q not in out:
                    out[q] = out[r] + 1
                    todo.append(q)
        return out

    def is_test(self, r: str) -> bool:
        return bool(((self.files.get(r) or {}).get("f") or {}).get("test"))

    def hubs(self, n: int) -> list:
        """Eng ko'p fayl tayanadigan fayllar (bevosita)."""
        c = Counter({r: len(v) for r, v in self.rev.items() if not self.is_test(r)})
        return [(r, k) for r, k in sorted(c.items(), key=lambda x: (-x[1], x[0]))[:n] if k > 1]


def impact(new: dict, old: dict, changed: list) -> dict:
    """O'zgarish ta'siri: {changed, affected — kod fayllari, tests — test fayllari, wide — ta'siri importdan bilinmaydigan fayllar}."""
    g = Graph(new, old)
    got = g.reach([r for r in changed if PurePosixPath(r).suffix in LINKED])
    live = sorted((r for r in got if r in new), key=lambda r: (got[r], r))     # yaqinlari oldin
    return {"changed": changed, "affected": [r for r in live if not g.is_test(r) and r not in changed], "tests": [r for r in live if g.is_test(r)],
            "wide": [r for r in changed if not DOC.search(r) and (PurePosixPath(r).suffix not in LINKED or SHARED.search(r) or r in g.foreign)]}


def pick(new: dict, old: dict, changed: list, langs: set) -> tuple:
    """(yuritiladigan test fayllari | None — to'liq kerak, sababi). Shubha bo'lsa — to'liq."""
    for r in changed:
        if DOC.search(r):
            continue
        if PurePosixPath(r).suffix not in langs or SHARED.search(r):
            return None, f"{r} o'zgargan, uning ta'siri importlardan bilinmaydi"
    g = Graph(new, old, strict=True)
    return sorted(r for r in g.reach([r for r in changed if not DOC.search(r)]) if r in new and g.is_test(r)), ""


# --- bitta fayl: boshqa obyektlar va eksport ---

def target_file(cfg, t) -> Path:
    """Obyekt xaritasining joyi: fayl yonida. Git repo ichida, yozib bo'lmaydigan joyda yoki mahalliy bo'lmasa — profil papkasida."""
    own = paths.data_dir() / "profiles" / cfg.name / f"{t.name}{NAME}"
    p = Path(t.location).expanduser()
    if t.kind == "image" or not p.is_absolute() or not p.exists():
        return own
    f = p.with_name(p.name + NAME)
    if any((x / ".git").exists() for x in p.parents) or not os.access(p.parent, os.W_OK) or f.is_symlink():
        return own
    return own if f.exists() and read_file(f) is None else f


def read_file(f: Path) -> dict | None:
    """`*.sinovchi` fayli yoki None — bu Sinovçi xaritasi emas."""
    try:
        d = json.loads(f.read_text(encoding="utf-8")) if f.stat().st_size < 64 * 1024 ** 2 else None
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("tool") == "sinovchi" and isinstance(d.get("context"), str) else None


def identity(t) -> str:
    """Obyektning mazmuni bo'yicha belgisi; mahalliy bo'lmasa — bo'sh."""
    p = Path(t.location).expanduser()
    if t.kind == "image" or not p.is_absolute() or not p.exists():
        return ""
    if p.is_file():
        with open(p, "rb") as fh:
            return hashlib.file_digest(fh, "sha256").hexdigest()[:24]
    h = hashlib.sha256()
    for f in sorted(p.rglob("*")):
        if f.is_file() and not f.is_symlink():
            h.update(os.fsencode(f.relative_to(p)) + b"\0" + str(f.stat().st_size).encode() + hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()[:24]


def write_file(f: Path, name: str, kind: str, context: str, **more) -> Path:
    f.parent.mkdir(parents=True, exist_ok=True)
    _write(f, json.dumps({"schema": SCHEMA, "tool": "sinovchi", "name": name, "kind": kind, **more, "context": context}, ensure_ascii=False, indent=1) + "\n")
    return f


def shared(m: dict) -> dict:
    """Eksport uchun: git ko'rmaydigan fayllar va `.env` yozuvlarisiz."""
    return {r: {k: v for k, v in e.items() if k in ("h", "f")} for r, e in m["files"].items() if not e.get("i") and not is_env(Path(r))}
