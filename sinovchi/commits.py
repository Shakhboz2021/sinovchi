"""Har commit alohida: toza nusxada yuritiladi, ota commit bilan solishtiriladi va hukm oladi — buzdi, buzmadi, tekshirilmagan.

Loyihaning papkasi, indeksi va `.git` i o'zgarmaydi: nusxa Sinovçi papkasidagi vaqtinchalik klon. Commit run'lari `<loyiha>@commit`
nomi ostida turadi, oddiy run'larning solishtirish asosiga aralashmaydi. Hukmlar `commits/<loyiha>.<repo>.json` da: run'lar
tozalansa ham qoladi.
"""
import contextlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path, PurePosixPath

from . import atlas, baseline, lines, packages, paths, remember, results, study, why
from . import run as runner
from .redact import redact

BROKE, FINE, UNCHECKED = "buzdi", "buzmadi", "tekshirilmagan"
READERS = {"inventory", "secrets", "formats", "sast", "deps", "infra", "license", "migration"}      # faqat manbani o'qiydigan tekshiruvlar
CODE = set(study.LANGS) - study.NOT_LOGIC
GIT_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_PREFIX")
SCHEMA = 1
RULE = "satr3"                                           # hukm qoidasi o'zgarsa almashadi: eski hukm qayta ishlatilmaydi


class CommitError(Exception):
    pass


def git(root: Path, *args) -> str:
    env = {k: v for k, v in os.environ.items() if k not in GIT_ENV} | {"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
    p = subprocess.run(["git", "-C", str(root), "-c", "core.hooksPath=/dev/null", *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env, stdin=subprocess.DEVNULL, timeout=600)
    if p.returncode:
        raise CommitError("git: " + ((p.stderr or p.stdout).strip().splitlines() or [f"{args[0]} xato"])[-1][:300])
    return p.stdout


def _try(root: Path, *args) -> str:
    try:
        return git(root, *args).strip()
    except CommitError:
        return ""


# --- qaysi repo ---

def source(cfg, repo: str | None = None) -> tuple:
    """(git ildizi, shu ildizdagi repo nomlari). Loyihada bir nechta git repo bo'lsa, `repo` bilan tanlanadi."""
    if repo and repo not in cfg.repos:
        raise CommitError(f"'{repo}' repo konfiguratsiyada yo'q")
    roots = {}
    for n, r in cfg.repos.items():
        top = _try(r.path, "rev-parse", "--show-toplevel") if r.path.is_dir() else ""
        if top:
            roots.setdefault(Path(top).resolve(), []).append(n)
    if repo:
        found = next(((t, ns) for t, ns in roots.items() if repo in ns), None)
        if not found:
            raise CommitError(f"{repo}: git repo emas")
        return found
    if not roots:
        raise CommitError("loyihada git repo yo'q")
    if len(roots) > 1:
        raise CommitError("loyihada bir nechta git repo bor, bittasini tanlang: " + ", ".join(f"-r {ns[0]}" for ns in roots.values()))
    return next(iter(roots.items()))


def info(root: Path, ref: str) -> dict:
    sha = _try(root, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}")
    if not sha:
        raise CommitError(f"commit topilmadi: {ref}")
    parents, _, subject = git(root, "show", "-s", "--format=%P%x00%s", sha).strip("\n").partition("\0")
    parent = (parents.split() or [""])[0]                # merge commit birinchi ota bilan solishtiriladi
    if parent and not _try(root, "rev-parse", "--verify", "--quiet", f"{parent}^{{commit}}"):
        parent = ""                                      # sayoz klon: ota commit bu yerda yo'q
    return {"sha": sha, "parent": parent, "subject": redact(subject)[:200]}


# --- hukmlar daftari ---

def _place(cfg, names: list) -> Path:
    return paths.data_dir() / "commits" / f"{cfg.name}.{names[0]}.json"


def ledger(f: Path) -> dict:
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except FileNotFoundError:
        d = {}
    except (OSError, ValueError) as e:
        raise CommitError(f"{f} o'qilmadi: {e}") from None
    if d and d.get("schema") != SCHEMA:
        raise CommitError(f"{f}: noma'lum ko'rinish")
    return {"schema": SCHEMA, "seen": {}, "commits": {}, **d}


def _edit(f: Path, part: str, key: str, value) -> None:
    """Bitta yozuv qo'shadi. `watch` va `commit` bir vaqtda yozsa, birining yozuvi yo'qolmasin."""
    with _locked(f.with_name(f.stem + ".edit")):
        d = ledger(f)
        d[part].pop(key, None)                           # yangisi oxirida tursin
        d[part][key] = value
        remember._write(f, json.dumps(d, ensure_ascii=False, indent=1) + "\n")


@contextlib.contextmanager
def _locked(lock: Path, busy=None):
    import fcntl
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if busy:
                busy()
            fcntl.flock(fh, fcntl.LOCK_EX)
        yield


@contextlib.contextmanager
def _alone(f: Path, say):
    """Bitta repo bir vaqtda bitta joydan tekshiriladi. Majburan o'chirilgan oldingi ishning nusxasi ham shu yerda tozalanadi."""
    with _locked(f.with_name(f.stem + ".lock"), lambda: say("boshqa tekshiruv yurmoqda, tugashini kutaman")):
        for old in f.parent.glob(f"{f.stem}.work-*"):
            shutil.rmtree(old, ignore_errors=True)
        yield


# --- toza nusxa ---

def _aim(cfg, root: Path, names: list, clone: Path):
    """Sozlamaning nusxaga qaratilgani. Buyruqdagi asl papka yo'li ham almashadi, aks holda asl kod sinalardi."""
    def move(x):
        if isinstance(x, str):
            for r in dict.fromkeys((str(root), *(str(p) for p in spell))):
                x = x.replace(r, str(clone))
            return x
        return [move(i) for i in x] if isinstance(x, list) else {k: move(v) for k, v in x.items()} if isinstance(x, dict) else x
    repos, spell = {}, []
    for n in names:
        p = cfg.repos[n].path
        rel = p.resolve().relative_to(root)
        if len(rel.parts) < len(p.parts):                # /tmp va /private/tmp kabi boshqa yozuvi
            spell.append(Path(*p.parts[:len(p.parts) - len(rel.parts)]))
        repos[n] = replace(cfg.repos[n], path=clone / rel, origin="", origin_kind="", ref="")
    kinds = {i: replace(k, cmd=move(k.cmd), env=move(k.env), reports=move(k.reports), options=move(k.options)) for i, k in cfg.kinds.items()
             if k.enabled and (k.repo in repos and k.driver not in runner.LATE or not k.repo and k.driver in READERS)}
    return replace(cfg, name=f"{cfg.name}@commit", repos=repos, kinds=kinds, targets={}, api=None, security=None, web=None, source=None)


def _sig(cfg) -> str:
    return RULE + "|" + "|".join(f"{i}={runner._sig(k)}" for i, k in sorted(cfg.kinds.items()))


def _missing(root: Path) -> list:
    """Papkada bor, git'da yo'q narsalar: toza nusxada bo'lmaydi. Faqat nomi olinadi, ichi ochilmaydi."""
    out = _try(root, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z").split("\0")
    known = {"node_modules", "vendor", ".venv", "venv", "Pods"}
    return sorted({x.rstrip("/") for x in out if PurePosixPath(x).name in known or PurePosixPath(x).name.startswith(".env")})[:8]


def unlinked(new: dict, old: dict, changed: list) -> tuple:
    """O'zgargan kod fayllari: (birorta test importlar orqali bog'lanmagan, bu tilda bog'lanishni bilib bo'lmaydi)."""
    g = atlas.Graph(new, old)

    def runs(r):
        ext = PurePosixPath(r).suffix
        return r in new and g.is_test(r) and (ext not in atlas.PY | atlas.DART | atlas.JS or bool(atlas.RUNNABLE.search(r)))
    code = [r for r in changed if r in new and PurePosixPath(r).suffix in CODE and not g.is_test(r)]
    dark = [r for r in code if PurePosixPath(r).suffix not in atlas.LINKED]
    return [r for r in code if r not in dark and not any(runs(q) for q in g.reach([r]))], dark


# --- hukm ---

def _reason(message: str) -> str:
    """Nega yiqildi: tanilgan sabab, bo'lmasa xato satri, u ham bo'lmasa xabarning boshi."""
    lines = [x.strip() for x in message.splitlines() if x.strip()]
    error = next((x for x in reversed(lines) if re.match(r"[\w.]*(?:Error|Exception|Failure)\b", x)), "")
    return (why.cause(message, "uz") or error or " ".join(lines))[:200]


def _bad(data: dict) -> dict:
    """Yiqilganlar: {belgi: qisqa xabar}."""
    out = {}
    for s in data["suites"]:
        for c in s["cases"] if s["kind"] != "regression" else ():
            if c["status"] in baseline.BAD:
                key = (s["kind"], s["repo"], c.get("classname", ""), baseline._LINE.sub("", c["name"]))
                out.setdefault(baseline.label(key), _reason(c.get("message") or ""))
    return out


def _tests(data: dict) -> dict:
    """Oddiy testlar (topilmalar emas): {belgi: holatlar}."""
    return {baseline.label(k): v for k, v in baseline._cases(data).items() if " @ " not in k[3]}


def _whole(suite: dict) -> bool:
    """Yiqilgan va natijasi faqat buyruqning chiqish kodi: qaysi test yiqilgani noma'lum."""
    return [(c["name"], c["status"]) for c in suite["cases"]] == [(suite.get("cmd"), "failed")]


def judge(cur: dict, base: dict | None, commands: set, again: dict | None = None, loose=((), ()), packages: bool = True,
          missed=()) -> dict:
    """Ikki natijadan hukm. `commands` — loyihaning o'z testlari (tur, repo); `again` — yiqilganlar qayta yurgan natija;
    `loose` — `unlinked` javobi; `missed` — testda yurgani ko'rinmagan o'zgargan satrlar; `packages` — commit paketlar ro'yxatini o'zgartirganmi."""
    gaps, out = [], {"new": [], "fixed": [], "still": [], "flaky": [], "stopped": [], "removed": [], "outside": []}
    pair = {(s["kind"], s["repo"]): s for s in cur["suites"] if s["kind"] != "regression"}
    for (kind, repo), s in pair.items():
        if s["status"] == "error":
            gaps.append(f"{kind} ({repo}) oxiriga yetmadi: {s.get('message') or 'sababi nomaʼlum'}")
    if not any(c["status"] in ("passed", "flaky", "failed") for p, s in pair.items() if p in commands for c in s["cases"]):
        gaps.append("loyihaning birorta testi yurmadi")
    bad = _bad(cur)
    if base is None:
        gaps.append("solishtirish asosi yo'q: ota commit topilmadi")
        out["still"] = list(bad)
    else:
        d = baseline.compare(cur, base)
        lost = [f"{s['kind']} · {s['repo']} · " for s in base["suites"] if s["status"] == "error"]
        retry = _tests(again) if again else {}
        for x in dict.fromkeys(d["new_failures"]):
            if any(x.startswith(p) for p in lost):
                gaps.append(f"ota commit'da shu tekshiruv oxiriga yetmagan, kim buzgani nomaʼlum: {x}")
                out["still"].append(x)
            elif x.startswith("sec.deps · ") and not packages:
                out["outside"].append(x)                 # zaiflik bazasi yangilangan, commit paketlarga tegmagan
            elif retry.get(x) and all(v == "passed" for v in retry[x]):
                out["flaky"].append(x)
            else:
                out["new"].append(x)
        out["fixed"], out["stopped"] = d["fixed"], d["stopped"]
        for (kind, repo), s in pair.items():             # butun to'plam bitta natija: ichida yangi xato qo'shilgani ko'rinmaydi
            if (kind, repo) in commands and _whole(s) and any(_whole(b) and (b["kind"], b["repo"]) == (kind, repo) for b in base["suites"]):
                gaps.append(f"{kind} ({repo}) ota commit'da ham yiqilgan, testlari esa alohida ko'rinmaydi: yangi xato qo'shilganini bilib bo'lmaydi")
        out["still"] += d["still_failing"]
        out["flaky"] += [x for x in d["flaky"] if x not in out["flaky"]]
        ran = {p for p, s in pair.items() if s["status"] != "error"}
        gone = set(_tests(base)) - set(_tests(cur))
        out["removed"] = sorted(x for x in gone if any(x.startswith(f"{k} · {r} · ") for k, r in ran & commands))
    for text, rs in zip(("o'zgargan kodga bog'langan test importlardan topilmadi", "bu tilda o'zgargan kodga test bog'langanini bilib bo'lmaydi"), loose):
        if rs:
            gaps.append(f"{text}: " + ", ".join(rs[:5]) + (f" va yana {len(rs) - 5} ta" if len(rs) > 5 else ""))
    if missed:
        gaps.append("o'zgargan satr testda yurgani ko'rinmadi: " + "; ".join(missed[:5]) + (f" va yana {len(missed) - 5} fayl" if len(missed) > 5 else ""))
    return {"verdict": BROKE if out["new"] else UNCHECKED if gaps else FINE, "why": list(dict.fromkeys(gaps)),
            "messages": {x: bad[x] for x in out["new"] if bad.get(x)}, **out}


# --- tekshirish ---

def _touched(clone: Path, c: dict, changed: list, new: dict, got: dict, why: dict) -> tuple:
    """O'zgargan satrlar bo'yicha: (import qoidasiga qoladigan fayllar, yurmaganlari, hisobi)."""
    g, rest, missed, sums = atlas.Graph(new), [], [], {"ran": 0, "total": 0, "unmeasured": [], "deleted": []}
    for f in changed:
        ext = PurePosixPath(f).suffix
        if f not in new or ext not in CODE or g.is_test(f):
            continue
        nums, gone = lines.added(git(clone, "diff", "-U0", "--no-renames", "--no-ext-diff", "--no-textconv", "--text", c["parent"], c["sha"], "--", f":(literal){f}"))
        if gone:
            sums["deleted"].append(f)
        r = lines.look(clone, f, nums, got)
        if r is None:
            sums["unmeasured"].append(f"{f}: " + (why.get(lines.family(ext)) or lines.reason(ext)))
            rest.append(f)
            continue
        if gone and not r.ran + r.missed and not lines.used(f, got):
            rest.append(f)                               # faqat o'chirilgan: o'chgan satrni o'lchab bo'lmaydi, fayl yurgani esa ko'rinadi
        sums["ran"] += len(r.ran)
        sums["total"] += len(r.ran) + len(r.missed)
        if r.missed:
            missed.append(f"{f}:{lines.spans(r.missed)}")
    return rest, missed, sums


def _measure(aimed, root: Path, clone: Path, c: dict, base_run: str | None, progress, jobs, safe: set) -> tuple:
    """(run raqami, natija, paketlar nega ko'chirilmadi)."""
    lines.reset(jobs)
    git(clone, "checkout", "--quiet", "--force", "--detach", c["sha"])
    git(clone, "clean", "-ffdxq")
    lacks = packages.place(root, clone, git, safe)
    _, _, data = runner.run(aimed, progress=progress, baseline=base_run, commit=c)
    return data["run_id"], data, lacks


def _read_run(project: str, rid: str | None) -> dict | None:
    try:
        return results.read(paths.runs_dir(project) / rid / "results.json") if rid else None
    except (OSError, ValueError, KeyError):
        return None


def check(cfg, ref: str = "HEAD", repo: str | None = None, progress=None, force: bool = False) -> dict:
    """Commit'ni tekshiradi va hukmini daftarga yozadi. Shu sozlama bilan tekshirilgan bo'lsa, tayyor hukm qaytadi."""
    say = progress or (lambda m: None)
    root, names = source(cfg, repo)
    c, f = info(root, ref), _place(cfg, names)
    with _alone(f, say):
        work = Path(tempfile.mkdtemp(prefix=f"{f.stem}.work-", dir=f.parent)).resolve()
        try:
            clone = work / root.name
            aimed = _aim(cfg, root, names, clone)
            # belgi asl yo'l bilan olinadi: nusxa papkasi har safar boshqa
            book, sig = ledger(f), _sig(_aim(cfg, root, names, root))
            was = book["commits"].get(c["sha"])
            if was and was["sig"] == sig and was["verdict"] and not was.get("packages") and not force:       # paketlar keyin o'rnatilgan bo'lishi mumkin
                return was
            git(root, "clone", "--quiet", "--no-checkout", str(root), str(clone))
            base = old = None
            changed = [x for x in git(root, "diff", "--name-only", "--no-renames", "-z", c["parent"], c["sha"]).split("\0") if x] if c["parent"] else []
            git(clone, "checkout", "--quiet", "--force", "--detach", c["sha"])       # o'lchov loyiha sozlamasiga qaraydi
            safe = set()
            packages.place(root, clone, git, safe)              # vosita qaysi o'lchov paketi borligini shu yerdan ko'radi
            kinds, jobs, why_not = lines.plan(aimed.kinds, aimed.repos, {PurePosixPath(x).suffix for x in changed}, work / "satrlar", changed)
            gauged = replace(aimed, kinds=kinds)
            if c["parent"]:
                known = book["commits"].get(c["parent"]) or {}
                base = _read_run(aimed.name, known.get("run")) if known.get("sig") == sig and not known.get("packages") else None
                if base is None:
                    p = info(root, c["parent"])
                    say(f"ota commit {p['sha'][:7]} hali tekshirilmagan, avval u yuradi")
                    rid, base, lacks = _measure(gauged, root, clone, p, None, progress, jobs, safe)
                    # faqat asos sifatida yurdi: hukmi bo'lmasa bo'sh qoladi, bo'lsa o'zgarmaydi
                    _edit(f, "commits", p["sha"], {**p, "verdict": "", **known, "run": rid, "sig": sig, "when": _now(), "packages": lacks})
                git(clone, "checkout", "--quiet", "--force", "--detach", c["parent"])
                old = atlas.look(clone)["files"]
            say(f"commit {c['sha'][:7]} yuradi: {c['subject']}")
            rid, cur, lacks = _measure(gauged, root, clone, c, base["run_id"] if base else None, progress, jobs, safe)
            got_lines, silent = lines.seen(jobs, clone)
            new = atlas.look(clone)["files"]
            commands = {(k.kind, k.repo) for k in aimed.kinds.values() if k.driver == "command" and "static" not in k.kind}
            packs = any(PurePosixPath(x).name in study.PACKAGES | set(study.LOCKS) for x in changed)
            bare = bool(lacks) and any("node_modules" in k.requires for k in aimed.kinds.values() if k.driver == "command")
            silent = {**why_not, **silent, **({".js": "paketlar ko'chirilmagani uchun testlar yurmadi"} if bare else {})}
            rest, missed, sums = _touched(clone, c, changed, new, got_lines, silent)
            loose = unlinked(new, old or {}, rest)
            got = judge(cur, base, commands, None, loose, packs, missed)
            again = [k for k in aimed.kinds.values() if k.driver == "command" and any(x.startswith(f"{k.kind} · {k.repo} · ") for x in got["new"])]
            if again:
                # o'lchovsiz yuradi: o'lchov tufayli yiqilgani «buzdi» bo'lib qolmasin
                say(f"{len(got['new'])} ta yangi yiqilish: beqaror emasligini bilish uchun qayta yuradi")
                _, _, second = runner.run(aimed, [f"={k.id}" for k in again], progress=progress, baseline=base["run_id"], commit=c)
                got = judge(cur, base, commands, second, loose, packs, missed)
            if bare:
                got["why"].insert(0, f"paketlar toza nusxaga ko'chirilmadi: {lacks}")
                got["verdict"] = BROKE if got["new"] else UNCHECKED
            missing = _missing(root) if got["still"] or got["why"] or got["new"] else []
            entry = {**c, "run": rid, "sig": sig, "when": _now(), "duration": cur["duration"], "missing": [x for x in missing if lacks or PurePosixPath(x).name != "node_modules"], "packages": lacks, "lines": sums, **got}
            _edit(f, "commits", c["sha"], entry)
            runner.clean(aimed.name, cfg.keep_runs)
            return entry
        finally:
            shutil.rmtree(work, ignore_errors=True)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# --- kuzatish ---

def pending(root: Path, book: dict) -> tuple:
    """(branch, tekshiriladigan commit'lar — eskisi oldin). Birinchi marta faqat oxirgi commit."""
    branch = _try(root, "symbolic-ref", "--quiet", "--short", "HEAD") or "HEAD"
    head = _try(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    if not head or book["seen"].get(branch) == head:
        return branch, []
    seen = [s for s in dict.fromkeys(book["seen"].values()) if _try(root, "cat-file", "-t", s) == "commit"]
    if not seen:
        return branch, [head]
    return branch, git(root, "rev-list", "--reverse", "--topo-order", head, "--not", *seen).split()


def watch(cfg, repo: str | None = None, progress=None, report=None, every: float = 5, rounds: int | None = None) -> None:
    """Yangi commit'larni tartib bilan tekshiradi. Joyi har commit'dan keyin yoziladi, to'xtab yonsa shu yerdan davom etadi."""
    root, names = source(cfg, repo)
    f, n = _place(cfg, names), 0
    while True:
        branch, todo = pending(root, ledger(f))
        for i, sha in enumerate(todo):
            if progress and len(todo) > 1:
                progress(f"navbat: {i + 1}/{len(todo)}")
            entry = check(cfg, sha, names[0], progress)
            _edit(f, "seen", branch, sha)
            if report:
                report(entry)
        if not todo:
            head = _try(root, "rev-parse", "HEAD")
            if head and ledger(f)["seen"].get(branch) != head:       # eski commit'ga qaytilgan: yangisi yo'q
                _edit(f, "seen", branch, head)
        n += 1
        if rounds and n >= rounds:
            return
        time.sleep(every)


def history(cfg, repo: str | None = None) -> list:
    """Hukmi bor commit'lar, oxirgi tekshirilgani oldinda."""
    _, names = source(cfg, repo)
    got = [x for x in ledger(_place(cfg, names))["commits"].values() if x["verdict"]]
    return list(reversed(got))
