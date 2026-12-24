"""Testlarning o'zi qanchalik ishonchli: mutatsion sinov, kod qamrovi, beqaror testlar.

Mutatsion sinovda kod ataylab buziladi, shuning uchun u faqat vaqtinchalik nusxada va tizim himoyasida (macOS `sandbox-exec`) yuradi:
nusxadan tashqariga yozish, tarmoq va begona jarayonlarga signal yopiq. Himoya bo'lmagan tizimda yuritilmaydi.
Sozlash: `[kinds."test.mutation".options] minutes = 10, max = 40, min = 80`; `test.coverage`: min; `test.flaky`: times = 5, minutes = 15.
"""
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import replace
from pathlib import Path

from .. import atlas
from ..redact import redact
from ..results import MSG_LIMIT, Case
from .anyinput import is_env, list_files

TESTS = ("be.unit", "mob.unit", "mob.widget", "web.unit")
COPY_LIMIT = 3 * 1024 ** 3
# manifest → git ko'rmaydigan, lekin testlarga kerak papkalar (yuklab olingan paketlar)
DEPS = {"package.json": ("node_modules",), "pubspec.yaml": (".dart_tool",), "go.mod": ("vendor",), "composer.json": ("vendor",),
        "Package.swift": (".build/checkouts", ".build/repositories", ".build/artifacts", ".build/workspace-state.json")}
# vosita o'z keshiga yozmasdan ishlamaydi (yig'ish natijasi, qulf fayli)
CACHES = {"flutter": ["{sdk}/bin/cache", "~/.pub-cache", "~/.dart-tool", "~/.flutter-devtools", "~/.config/flutter"], "gradle": ["~/.gradle"], "mvn": ["~/.m2"],
          "go": ["~/Library/Caches/go-build", "~/go/pkg"], "cargo": ["~/.cargo"], "swift": ["~/Library/Caches/org.swift.swiftpm", "~/.swiftpm", "{sys}/C"],
          "dotnet": ["~/.nuget", "~/.dotnet"]}


def _kinds(ctx) -> list:
    """Testma-test natija beradigan, yoqilgan turlar."""
    return [k for k in ctx.config.kinds.values() if k.enabled and k.driver == "command" and k.kind in TESTS
            and k.parser != "exit" and k.repo in ctx.config.repos and (not ctx.repo or k.repo == ctx.repo)]


def _none(ctx) -> dict:
    return {"status": "not_applicable", "message": "testma-test natija beradigan, yoqilgan test turi yo'q"}


def _key(c) -> tuple:
    return c.classname, c.name


def _info(lines) -> Case:
    return Case(name="ma'lumot", classname="info", status="passed", message=redact("\n".join(filter(None, lines)))[:MSG_LIMIT])


def _floor(ctx, value: float, what: str) -> list:
    low = ctx.options.get("min")
    if low is None:
        return []
    return [Case(name=f"{what}: kamida {low}%", status="passed" if value >= low else "failed", message="" if value >= low else f"o'lchangani {value:.0f}%")]


def _run(cfg, k, where: Path, only=None):
    from ..run import run_kind
    where.mkdir(parents=True, exist_ok=True)
    return run_kind(cfg, replace(k, rerun=False), where, {}, only)


# --- mutatsion sinov ---

OPS = [(" <= ", " < "), (" >= ", " > "), (" < ", " <= "), (" > ", " >= "), (" === ", " !== "), (" !== ", " === "), (" == ", " != "), (" != ", " == "),
       (" && ", " || "), (" || ", " && "), (" and ", " or "), (" or ", " and "), (" + ", " - "), (" - ", " + "), (" * ", " / ")]
WORDS = [("true", "false"), ("false", "true"), ("True", "False"), ("False", "True")]
SKIP_LINE = re.compile(r"^\s*(?:import|from|export|package|use|using|include|part|library|assert|raise|throw|@|#|typealias|typedef|type|interface|where)\b"
                       r"|^\s*[@#]|\b(?:log|logger|print|println|debugPrint|console\.\w+|Log\.\w)\s*[.(]|__name__")
HASH = {".py", ".rb"}


def mask(text: str, ext: str) -> str:
    """Matn va izohlar o'rniga bir xil uzunlikda «"» — amal belgisi faqat koddan qidirilsin."""
    quotes = r"'''.*?'''|\"\"\".*?\"\"\"|" + (r"`(?:\\.|[^`\\])*`|" if ext not in HASH else "")
    strings = quotes + r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'"
    comments = r"#[^\n]*" if ext in HASH else r"//[^\n]*|/\*.*?\*/"
    return re.sub(f"{strings}|{comments}", lambda m: re.sub(r"[^\n]", '"', m[0]), text, flags=re.S)


def mutants(text: str, ext: str) -> list:
    """[(boshi, oxiri, yangi matn, qator)] — buzish mumkin bo'lgan joylar."""
    out, pos, code = [], 0, mask(text, ext)
    for n, line in enumerate(code.splitlines(keepends=True), 1):
        if not SKIP_LINE.search(line) and len(line) < 400:
            taken = set()
            for a, b in OPS:
                for m in re.finditer(re.escape(a), line):
                    at = m.start() + 1
                    near = line[max(0, m.start() - 1):m.start()] + line[m.end():m.end() + 1]
                    if at in taken or a in (" + ", " - ", " * ") and re.search(r"[\"\[]", near) or not line[:m.start()].strip():
                        continue
                    if a in (" < ", " > ") and re.search(r"<\s*\w+(?:\s*,\s*\w+)*\s*>", line):      # generik tur
                        continue
                    taken.add(at)
                    out.append((pos + at, pos + m.end() - 1, b.strip(), n))
            for a, b in WORDS:
                out += [(pos + m.start(), pos + m.end(), b, n) for m in re.finditer(rf"(?<![\w.\"]){a}(?![\w\"])", line)]
        pos += len(line)
    if ext == ".py":
        out = [m for m in out if _parses(text[:m[0]] + m[2] + text[m[1]:])]
    return sorted(out)


def _parses(text: str) -> bool:
    try:
        ast.parse(text)
        return True
    except (SyntaxError, ValueError):
        return False


def pick(files: dict, limit: int) -> list:
    """{fayl: [mutant]} → aralash tartib: har fayldan navbat bilan, joyi mazmunga qarab — qayta yurganda o'sha tanlov."""
    queues = {f: sorted(ms, key=lambda m: hashlib.sha256(f"{f}:{m}".encode()).digest()) for f, ms in files.items() if ms}
    out = []
    while queues and len(out) < limit:
        for f in list(queues):
            out.append((f, queues[f].pop(0)))
            if not queues[f]:
                del queues[f]
            if len(out) >= limit:
                break
    return out


def _system() -> str:
    """macOS foydalanuvchi keshlari papkasi (`T` va `C` ning otasi); TMPDIR unga ta'sir qilmaydi."""
    try:
        return str(Path(os.confstr(65537) or "/x/T").parent)
    except (ValueError, OSError):
        return "/x"


def profile(work: Path, cmd: list) -> str:
    """Yozish, tarmoq, signal va boshqa dasturni ochish faqat nusxa ichida. SBPL'da keyingi qoida ustun."""
    exe = Path(cmd[0]).name if cmd else ""
    tool = next((t for t in CACHES if t in (exe.replace("gradlew", "gradle").replace("mvnw", "mvn"),)), "")
    sdk = str(Path(shutil.which(cmd[0]) or "/x/x").resolve().parent.parent) if cmd else ""

    def sub(paths):
        return " ".join(f"(subpath {json.dumps(str(p))})" for p in paths)
    own = sub([work.resolve() / "nusxa", work.resolve() / "tmp"])
    caches = [Path(p.format(sdk=sdk, sys=_system())).expanduser().resolve() for p in CACHES.get(tool, [])]
    shared = ""
    if tool == "swift":                                      # Foundation TMPDIR'ga qaramaydi: umumiy papka ochiladi, unda oldindan borlari yopiq qoladi
        top = Path(_system()).resolve() / "T"
        there = [p for p in top.iterdir() if p.name != "TemporaryItems"] if top.is_dir() else []
        shared = f"(allow file-write* (subpath {json.dumps(str(top))}))\n(deny file-write* (literal {json.dumps(str(top))}) {sub(there)})\n"
    return f"""(version 1)
(allow default)
(deny file-write*)
{shared}(allow file-write* {own} {sub([*caches, "/dev"])})
(deny network*)
(allow network-outbound (remote ip "localhost:*") (remote unix-socket {own}))
(allow network-bind (local ip "localhost:*") (local unix-socket {own}))
(allow network-inbound (local ip "localhost:*") (local unix-socket {own}))
(deny signal)
(allow signal (target same-sandbox))
(deny lsopen)
(deny appleevent-send)
(deny process-exec (literal "/usr/bin/open") (literal "/usr/bin/osascript") (literal "/bin/launchctl"))
"""


def guard(work: Path, cmd: list) -> list | None:
    """Himoya buyrug'i yoki None: bu tizimda himoya yo'q yoki u ishlamayapti."""
    if sys.platform != "darwin" or not shutil.which("sandbox-exec"):
        return None
    f = work / "himoya.sb"                                  # yoziladigan papkalardan tashqarida: buzilgan kod uni o'zgartira olmaydi
    f.write_text(profile(work, cmd), encoding="utf-8")
    wrap = ["sandbox-exec", "-f", str(f)]
    probe = Path.home() / f".sinovchi-himoya-{work.name}"
    inside = work / "tmp" / "yozish"
    test = "import sys,pathlib\npathlib.Path(sys.argv[1]).touch()\ntry:\n    pathlib.Path(sys.argv[2]).touch()\nexcept OSError:\n    sys.exit(7)\n"
    try:
        p = subprocess.run([*wrap, sys.executable, "-c", test, str(inside), str(probe)], capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    leaked = probe.exists()
    probe.unlink(missing_ok=True)
    return wrap if p.returncode == 7 and inside.exists() and not leaked else None


def copy(root: Path, dest: Path) -> str:
    """Repo nusxasi: git ko'radigan fayllar va bog'liqlik papkalari. `.env` olinmaydi. → xato matni."""
    files, full = list_files(root)
    files = [f for f in files if not is_env(f) and (f.is_file() or f.is_symlink())]
    if not full or sum(f.lstat().st_size for f in files) > COPY_LIMIT:
        return "loyiha juda katta — nusxa olinmadi"
    for f in files:
        to = dest / f.relative_to(root)
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, to, follow_symlinks=False)
    for f in [f for f in files if f.name in DEPS]:
        for n in DEPS[f.name]:
            src, to = f.parent / n, dest / f.parent.relative_to(root) / n
            if src.exists() and not to.exists():
                to.parent.mkdir(parents=True, exist_ok=True)
                fast = ["cp", "-cR"] if sys.platform == "darwin" else ["cp", "-R", "--reflink=auto"]
                if subprocess.run([*fast, str(src), str(to)], capture_output=True).returncode != 0:
                    shutil.rmtree(to, ignore_errors=True)
                    shutil.copytree(src, to, symlinks=True) if src.is_dir() else shutil.copy2(src, to)
    return ""


def _tail(where: Path, n: int = 6) -> str:
    log = next(iter((where / "logs").glob("*.log")), None)
    lines = [x.strip()[:300] for x in log.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()] if log else []
    return "\n".join([x for x in lines if re.search(r"error|fatal|denied|not permitted", x, re.I)][-n:] or lines[-n:])


def _outer(cfg, repo: Path) -> Path:
    """Monorepo'da qo'shni papkalar ham kerak: eng tashqi repo."""
    return min((r.path for r in cfg.repos.values() if repo == r.path or repo.is_relative_to(r.path)), key=lambda p: len(p.parts))


def _reached(g, tests: set) -> set:
    """Shu testlar import orqali ishlatadigan fayllar (dinamik yuklash hisobga olinmaydi: u hamma faylga «yetadi»)."""
    seen, down = set(), {}
    for f in g.files:
        for user in g.rev.get(f, ()):
            down.setdefault(user, set()).add(f)
    todo = list(tests)
    while todo:
        for f in down.get(todo.pop(), ()):
            if f not in seen:
                seen.add(f)
                todo.append(f)
    return seen


def _tests_for(files: dict, f: str, pre: str, langs, own) -> tuple:
    """(bevosita ishlatadigan testlar, hamma bog'liq testlar) — repo'ga nisbatan; None — tanlab bo'lmaydi, hammasi yuradi."""
    if not langs or own is None:
        return None, None
    every, _ = atlas.pick(files, files, [f], langs)
    if every is None:
        return None, None
    near = {q for q in atlas.Graph(files).rev.get(f, ())}
    every = [r[len(pre):] for r in every if r.startswith(pre) and r[len(pre):] in own]
    return [r for r in every if pre + r in near], every


def mutate(ctx, k, work: Path, until: float, limit: int) -> dict:
    from .. import run as runner
    if k.parser == "xcodebuild":
        return {"skip": f"{k.id}: Xcode loyihasida mutatsion sinov yurmaydi (simulyator himoya ichida ishlamaydi)"}
    cfg = ctx.config
    repo = cfg.repos[k.repo].path
    outer = _outer(cfg, repo)
    base = work / "nusxa"
    err = copy(outer, base)
    if err:
        return {"error": err}
    there = base / repo.relative_to(outer)
    (work / "tmp").mkdir()
    cmd = list(k.cmd) + (["--disable-sandbox", "--disable-automatic-resolution"] if [Path(c).name for c in k.cmd[:2]] == ["swift", "test"] else [])
    wrap = guard(work, cmd)
    if wrap is None:
        return {"skip": "himoyalangan muhit yo'q (macOS sandbox-exec) — buzilgan kod himoyasiz yuritilmaydi"}
    cfg2 = replace(cfg, repos={**cfg.repos, k.repo: replace(cfg.repos[k.repo], path=there)})
    k2 = replace(k, cmd=cmd, wrap=wrap, env={**k.env, "TMPDIR": str(work / "tmp"), "PYTHONDONTWRITEBYTECODE": "1"})
    t0 = time.time()
    first = _run(cfg2, k2, work / "asl")
    took = time.time() - t0
    good = {_key(c) for c in first.cases if c.status == "passed"}
    if not good:
        why = first.message or next((c.message for c in first.cases if c.message), "")
        return {"error": f"testlar nusxada o'tmadi, mutatsion sinov yurmadi: {why[:400]}\n{_tail(work / 'asl')}"}
    clean = first.status == "passed"
    langs = runner._langs(k)
    files = atlas.look(base)["files"]
    pre = "" if there == base else there.relative_to(base).as_posix() + "/"
    own = set(runner._modules(there, *runner._discover(k.cmd)[1::2])) if k.parser == "unittest" and langs else \
        {r[len(pre):] for r in files if r.startswith(pre) and runner._runnable(r, langs)} if langs else None
    g = atlas.Graph(files)
    spots, plans = {}, {}
    known = _reached(g, {pre + r for r in own}) if own is not None else None
    exts = langs or {Path(r).suffix for r in files if r.startswith(pre) and g.is_test(r)}
    order = sorted((r for r, e in files.items() if r.startswith(pre) and Path(r).suffix in exts and (e.get("f") or {}).get("logic") and not e.get("i")),
                   key=lambda r: (-files[r]["f"].get("br", 0), r))
    for r in order:
        near, every = _tests_for(files, r, pre, langs, own)
        if every == [] or known is not None and r not in known:
            continue                                        # hech bir test yetmaydi — buni qamrov ko'rsatadi
        try:
            text = (base / r).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        spots[r], plans[r] = mutants(text, Path(r).suffix), (near, every)
    total = sum(map(len, spots.values()))
    res = {"total": total, "files": len(spots), "killed": 0, "weak": sum(c.status in ("failed", "error") for c in first.cases), "invalid": 0, "alive": [], "done": 0, "took": took}
    fast = [*cmd, "-f"] if clean and k.parser == "unittest" else [*cmd, "-x"] if clean and k.parser == "pytest" else cmd
    km = replace(k2, cmd=fast, timeout=int(took * 3) + 20)
    for i, (r, (a, b, new, line)) in enumerate(pick(spots, limit)):
        if time.time() > until:
            break
        f = base / r
        src = f.read_text(encoding="utf-8")
        f.write_text(src[:a] + new + src[b:], encoding="utf-8")
        try:
            near, every = plans[r]
            dead = None
            for step, only in enumerate([near, every] if near and near != every else [every]):
                for old in (p for pat in k.reports for p in there.glob(pat)):      # yig'ilmasa, oldingi hisobot o'qilib qolmasin
                    old.unlink()
                s = _run(cfg2, km, work / f"m{i}-{step}", only)
                ok = {_key(c) for c in s.cases if c.status == "passed"}
                bad = [c for c in s.cases if c.status in ("failed", "error")]
                if any(_key(c) in good for c in bad) or s.exit_code is None and s.message.startswith("vaqt tugadi"):
                    dead = True
                    break
                dead = False if ok and (only is not None and not bad or good <= ok) else None      # yig'ilmagan yoki natija to'liq emas
                if dead is None:
                    break
        finally:
            f.write_text(src, encoding="utf-8")
        res["done"] += 1
        if dead is None:
            res["invalid"] += 1
        elif dead:
            res["killed"] += 1
        else:
            lo = src.rfind("\n", 0, a) + 1
            hi = src.find("\n", b)
            hi = len(src) if hi < 0 else hi
            res["alive"].append((r, line, src[lo:hi].strip(), (src[lo:a] + new + src[b:hi]).strip()))
    return res


def check_mutation(ctx):
    kinds = _kinds(ctx)
    if not kinds:
        return _none(ctx)
    minutes, limit = ctx.options.get("minutes", 10), ctx.options.get("max", 40)
    cases, notes, killed, alive, skipped = [], [], 0, 0, []
    end = time.time() + minutes * 60
    for i, k in enumerate(kinds):
        until = time.time() + max(30, (end - time.time()) / (len(kinds) - i))
        with tempfile.TemporaryDirectory(prefix="sinovchi-mut-", ignore_cleanup_errors=True) as t:
            r = mutate(ctx, k, Path(t).resolve(), until, limit)
        if "skip" in r:
            skipped.append(r["skip"])
            continue
        if "error" in r:
            cases.append(Case(name=f"{k.id}: boshlanishi", status="error", message=redact(r["error"])[:MSG_LIMIT]))
            continue
        killed, alive = killed + r["killed"], alive + len(r["alive"])
        pre = f"{k.repo}/" if len(kinds) > 1 else ""
        for f, line, was, now in r["alive"]:
            cases.append(Case(name=redact(f"sezilmadi @ {pre}{f}:{line}"), status="skipped",
                              message=redact(f"Kod buzildi, testlar baribir o'tdi.\nedi:    {was[:200]}\nbo'ldi: {now[:200]}")[:MSG_LIMIT]))
        notes.append(f"{k.id}: {r['killed'] + len(r['alive'])} buzishdan {r['killed']} tasini testlar sezdi; sinalgani {r['done']}/{r['total']} joy, {r['files']} fayl"
                     + (f"; {r['invalid']} tasi yig'ilmadi, hisobga olinmadi" if r["invalid"] else "") + (f"; {r['weak']} test nusxada yiqildi va hisobga kirmadi" if r["weak"] else "")
                     + ("; vaqt tugadi" if r["done"] < min(limit, r["total"]) else ""))
    seen = killed + alive
    if not seen:
        bad = any(c.status == "error" for c in cases)
        return {"cases": cases, "status": "error" if bad else "not_applicable", "message": "; ".join(notes + skipped) or "buziladigan joy topilmadi"}
    score = 100 * killed / seen
    cases += _floor(ctx, score, "testlar sezgirligi") + [_info(notes + skipped + ["Ba'zi buzishlar natijani umuman o'zgartirmaydi: har birini ko'rib chiqing."])]
    return {"cases": cases, "message": f"testlar sezgirligi {score:.0f}% ({killed}/{seen}); " + "; ".join(notes + skipped)}


# --- kod qamrovi ---

def _python_lines(f: Path) -> set:
    """Bajariladigan qatorlar (kompilyator bergani), `linecov` belgilaydigani bilan bir xil manba."""
    try:
        todo, out = [compile(f.read_bytes(), str(f), "exec")], set()
    except (SyntaxError, ValueError, OSError):
        return set()
    while todo:
        c = todo.pop()
        out |= {n for _, _, n in c.co_lines() if n}
        todo += [x for x in c.co_consts if hasattr(x, "co_lines")]
    return out


def read_python(data: dict, repo: Path) -> dict:
    out = {}
    for f in list_files(repo)[0]:
        if f.suffix == ".py":
            lines = _python_lines(f)
            if lines:
                out[f.relative_to(repo).as_posix()] = (len(lines & set(data.get(str(f.resolve()), ()))), len(lines))
    return out


def read_lcov(text: str) -> dict:
    out, name, hit, n = {}, "", 0, 0
    for x in text.splitlines():
        if x.startswith("SF:"):
            name, hit, n = x[3:], 0, 0
        elif x.startswith("DA:"):
            n += 1
            hit += x.split(",")[1] != "0"
        elif x == "end_of_record" and name:
            out[name] = (hit, n)
    return out


def read_summary(data: dict) -> dict:
    return {f: (v["lines"]["covered"], v["lines"]["total"]) for f, v in data.items() if f != "total"}


def read_go(text: str) -> dict:
    out = {}
    for m in re.finditer(r"^(\S+\.go):\d+\.\d+,\d+\.\d+ (\d+) (\d+)$", text, re.M):
        h, n = out.get(m[1], (0, 0))
        out[m[1]] = (h + (int(m[2]) if m[3] != "0" else 0), n + int(m[2]))
    return out


def read_llvm(data: dict) -> dict:
    return {f["filename"]: (f["summary"]["lines"]["covered"], f["summary"]["lines"]["count"]) for d in data["data"] for f in d["files"]}


def read_xccov(data: dict) -> dict:
    return {f["path"]: (f["coveredLines"], f["executableLines"]) for t in data.get("targets", []) for f in t.get("files", [])}


def read_jacoco(text: str) -> dict:
    out = {}
    for p in ET.fromstring(re.sub(r"<!DOCTYPE[^>]*>", "", text)).iter("package"):
        for f in p.iter("sourcefile"):
            c = next((x for x in f.findall("counter") if x.get("type") == "LINE"), None)
            if c is not None:
                out[f"{p.get('name')}/{f.get('name')}"] = (int(c.get("covered")), int(c.get("covered")) + int(c.get("missed")))
    return out


def _fresh(repo: Path, pattern: str, since: float) -> list:
    return [p for p in repo.glob(pattern) if p.stat().st_mtime >= since - 1]


def measure(cfg, k, where: Path) -> tuple:
    """(suite, {fayl: (yurgan, jami)} | None, sabab)."""
    repo, t0 = cfg.repos[k.repo].path, time.time()
    out = where / "cov"
    out.mkdir(parents=True)
    names = [Path(c).name for c in k.cmd]

    def go(cmd):
        return _run(cfg, replace(k, cmd=cmd), where)
    if k.parser in ("unittest", "pytest") and k.cmd[1:2] == ["-m"]:
        v = subprocess.run([k.cmd[0], "-c", "import sys; print(sys.version_info >= (3, 12))"], capture_output=True, text=True, cwd=repo)
        if v.stdout.strip() != "True":
            return None, None, "qamrov uchun Python 3.12+ kerak"
        s = go([k.cmd[0], str(Path(__file__).with_name("linecov.py")), str(out / "py.json"), str(repo), *k.cmd[2:]])
        f = out / "py.json"
        return s, read_python(json.loads(f.read_text()), repo) if f.is_file() else None, "natija yozilmadi"
    if k.parser == "jest-json":
        flags = ["--coverage.enabled", "--coverage.reporter=json-summary", f"--coverage.reportsDirectory={out}"] if "vitest" in names else \
            ["--coverage", "--coverageReporters=json-summary", f"--coverageDirectory={out}"]
        s, f = go([*k.cmd, *flags]), out / "coverage-summary.json"
        return s, read_summary(json.loads(f.read_text())) if f.is_file() else None, "qamrov vositasi o'rnatilmagan (masalan @vitest/coverage-v8)"
    if k.parser == "flutter":
        s, f = go([*k.cmd, "--coverage", f"--coverage-path={out / 'lcov.info'}"]), out / "lcov.info"
        return s, read_lcov(f.read_text(encoding="utf-8")) if f.is_file() else None, "natija yozilmadi"
    if k.parser == "go-test" and names[:2] == ["go", "test"]:
        s, f = go([*k.cmd[:2], f"-coverprofile={out / 'go.out'}", *k.cmd[2:]]), out / "go.out"
        mod = re.search(r"^module\s+(\S+)", (repo / "go.mod").read_text(), re.M) if (repo / "go.mod").is_file() else None
        got = read_go(f.read_text()) if f.is_file() else None
        return s, {n.removeprefix(mod[1] + "/") if mod else n: v for n, v in got.items()} if got else None, "natija yozilmadi"
    if k.parser == "xcodebuild":
        s = go([*k.cmd, "-enableCodeCoverage", "YES", "-resultBundlePath", str(out / "t.xcresult")])
        p = subprocess.run(["xcrun", "xccov", "view", "--report", "--json", str(out / "t.xcresult")], capture_output=True, timeout=300)
        return s, read_xccov(json.loads(p.stdout)) if p.returncode == 0 else None, "xccov hisoboti o'qilmadi"
    if names[:2] == ["swift", "test"]:
        s = go([*k.cmd, "--enable-code-coverage"])
        f = _fresh(repo, ".build/**/codecov/*.json", t0)
        return s, read_llvm(json.loads(f[0].read_text())) if f else None, "natija yozilmadi"
    if any((repo / n).is_file() and "jacoco" in (repo / n).read_text(errors="replace") for n in ("build.gradle", "build.gradle.kts", "pom.xml")):
        s = go([*k.cmd, "jacocoTestReport"] if any("gradle" in n for n in names) else k.cmd)
        got = {}
        for f in _fresh(repo, "**/jacoco*.xml", t0):
            got.update(read_jacoco(f.read_text(encoding="utf-8")))
        return s, got or None, "jacoco hisoboti (XML) yozilmadi"
    return None, None, "bu vosita bilan qamrov o'lchanmaydi (JVM uchun loyihada jacoco bo'lsin)"


def check_coverage(ctx):
    kinds = _kinds(ctx)
    if not kinds:
        return _none(ctx)
    cfg, cases, notes, hit, total, seen = ctx.config, [], [], 0, 0, 0
    for k in kinds:
        repo = cfg.repos[k.repo].path
        s, got, why = measure(cfg, k, ctx.run_dir / "qamrov" / k.id.replace(":", "-"))
        if s is not None and s.repo_changes:
            cases.append(Case(name=f"{k.id}: repo o'zgardi", status="error", message=s.message[:MSG_LIMIT]))
        if not got:
            notes.append(f"{k.id}: o'lchanmadi — {why}" + (f" ({s.message[:200]})" if s is not None and s.message else ""))
            continue
        files = {}
        for f, v in got.items():
            p = Path(f)
            for a, b in ((p, repo), (p.resolve() if p.is_absolute() else p, repo.resolve())):
                if p.is_absolute() and a.is_relative_to(b):
                    f = a.relative_to(b).as_posix()
                    break
            else:
                if p.is_absolute():
                    continue
            files[f] = v
        bad = [c for c in s.cases if c.status in ("failed", "error")]
        if bad:
            cases.append(Case(name=f"{k.id}: o'lchov paytida testlar yiqildi", status="failed", message=redact(
                f"{len(bad)} ta: " + ", ".join(c.name for c in bad[:10]) + ". Foiz haqiqiysidan kam chiqishi mumkin.")[:MSG_LIMIT]))
        g = atlas.look(repo)["files"]
        graph = atlas.Graph(g)
        known = {f: v for f, v in files.items() if not graph.is_test(f) and v[1] and not re.search(r"(^|/)(?:node_modules|\.build|build|\.venv|venv)/", f)}
        if not known:
            notes.append(f"{k.id}: o'lchanmadi — hisobotda loyiha kodi yo'q")
            continue
        seen += 1
        h, n = (sum(v[i] for v in known.values()) for i in (0, 1))
        hit, total = hit + h, total + n
        notes.append(f"{k.id}: {100 * h / n:.0f}% ({h}/{n} qator, {len(known)} fayl)" + ("" if s.status in ("passed", "flaky") else f"; testlar holati: {s.status}"))
        suffix = {Path(f).suffix for f in known}
        weak, absent = [], 0
        for f, e in g.items():
            br = (e.get("f") or {}).get("br", 0)
            if br < 8 or Path(f).suffix not in suffix or graph.is_test(f) or e.get("i"):
                continue
            a, b = known.get(f) or next((v for x, v in known.items() if f.endswith("/" + x)), (0, 0))
            if not b:
                absent += 1
            elif a / b < 0.5:
                weak.append((br, f, a, b))
        for br, f, a, b in sorted(weak, key=lambda x: (-x[0], x[1]))[:40]:
            cases.append(Case(name=redact(f"kam-sinalgan @ {k.repo + '/' if len(kinds) > 1 else ''}{f}"), status="skipped",
                              message=f"{a}/{b} qator ({100 * a / b:.0f}%), {br} shart"
                              + ("" if a else ". Testlar uni alohida jarayonda yuritsa, o'lchovda ko'rinmaydi")))
        if absent:                                          # vosita ko'rsatmagani «yurmadi» degani emas
            notes.append(f"{k.id}: {absent} ta murakkab fayl qamrov hisobotiga kirmagan (vosita ularni ko'rmadi yoki testlar yuklamadi)")
        if len(weak) > 40:
            notes.append(f"{k.id}: yana {len(weak) - 40} ta kam sinalgan murakkab fayl")
    if not seen:
        return {"cases": cases, "status": "error" if cases else "not_applicable", "message": "; ".join(notes)}
    pct = 100 * hit / total
    cases += _floor(ctx, pct, "qamrov") + [_info(notes + ["Qamrov qator yurganini ko'rsatadi, natijasi tekshirilganini emas — buni mutatsion sinov ko'rsatadi."])]
    return {"cases": cases, "message": f"qamrov {pct:.0f}% ({hit}/{total} qator); " + "; ".join(notes)}


# --- beqaror testlar ---

def check_flaky(ctx):
    kinds = _kinds(ctx)
    if not kinds:
        return _none(ctx)
    times, end = ctx.options.get("times", 5), time.time() + ctx.options.get("minutes", 15) * 60
    cases, notes, most = [], [], 0
    for k in kinds:
        seen, first, n = {}, {}, 0
        for i in range(times):
            if n >= 2 and time.time() > end:
                break
            s = _run(ctx.config, k, ctx.run_dir / "beqaror" / f"{k.id.replace(':', '-')}-{i + 1}")
            if not s.cases:
                notes.append(f"{k.id}: {i + 1}-yurishda natija yo'q — {s.message[:200]}")
                break
            n += 1
            for c in s.cases:
                seen.setdefault(_key(c), Counter())["ok" if c.status in ("passed", "flaky") else "bad" if c.status in ("failed", "error") else "skip"] += 1
                if c.status in ("failed", "error"):
                    first.setdefault(_key(c), c.message)
        most = max(most, n)
        if n < 2:
            continue
        mixed = [(key, c) for key, c in seen.items() if c["bad"] and c["ok"] or c["bad"] + c["ok"] + c["skip"] < n]
        always = sum(c["bad"] == n for c in seen.values())
        for (cls, name), c in mixed:
            cases.append(Case(name=f"beqaror: {name}", classname=cls, status="failed", message=redact(
                f"{n} yurishdan {c['ok']} tasida o'tdi, {c['bad']} tasida yiqildi, {n - sum(c.values())} tasida ko'rinmadi. Kod o'zgarmagan.\n{first.get((cls, name), '')}")[:MSG_LIMIT]))
        notes.append(f"{k.id}: {n} marta yuritildi, {len(seen)} test, beqaror {len(mixed)}" + (f", doim yiqiladi {always}" if always else "")
                     + (f" (vaqt tugadi, {times} o'rniga)" if n < times else ""))
    if most < 2:
        return {"cases": cases, "status": "error", "message": "; ".join(notes) or "testlar ikki marta yurmadi"}
    return {"cases": [*cases, _info(notes)], "message": "; ".join(notes)}
