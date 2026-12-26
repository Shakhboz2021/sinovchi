"""sinovchi — buyruq qatori."""
import argparse
import contextlib
import io
import json
import os
import re
import shlex
import signal
import sys
import threading
import tomllib
from pathlib import Path

from . import __version__, baseline, commits, config, detect, dismiss, handoff, paths, remember, report, results
from . import run as runner
from . import scenario as scen
from . import verify as verify_mod
from .kinds import all_kinds, title

ICON = {"passed": "✅", "failed": "❌", "error": "⚠️", "skipped": "⏭", "flaky": "🔁", "not_applicable": "—"}


def _err(msg) -> int:
    print(f"sinovchi: {msg}", file=sys.stderr)
    return 2


def _cfg(args):
    return config.resolve(getattr(args, "config", None), getattr(args, "project", None))


def _slug(s: str) -> str:
    s = re.sub(r"[^a-z0-9-]+", "-", s.lower()).strip("-")
    return (s or "loyiha")[:40]


def cmd_kinds(args):
    for k, v in all_kinds().items():
        print(f"{k:16} {v['title']}")
    return 0


def cmd_detect(args):
    out = [detect.detect(Path(r)) for r in args.repos]
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    for d in out:
        print(f"{d['path']}  [{d['stack']}]")
        for kid, k in d["kinds"].items():
            off = "" if k.get("enabled", True) else "  (o'chirilgan)"
            what = ' '.join(k['cmd']) if k.get('cmd') else f"(ichki: {k.get('driver')})"
            print(f"  {kid:16} {what}{off}")
        for n in d["notes"]:
            print(f"  · {n}")
    return 0


BASELINE = (("src.inventory", "inventory"), ("src.secrets", "secrets"), ("src.formats", "formats"), ("sec.sast", "sast"), ("sec.deps", "deps"))


# papka bo'lsa qo'shiladi: tezkorlari yoqilgan, testlarni qayta yuritadiganlari (sekin) o'chiq
FOLDER = (("sec.infra", "infra", True), ("src.license", "license", True), ("db.migration", "migration", True),
          ("test.mutation", "mutation", False), ("test.coverage", "coverage", False), ("test.flaky", "flaky", False))
UNITS = ("be.unit", "mob.unit", "mob.widget", "web.unit")


def _extra(repos: bool, web: bool, kinds) -> list:
    """[(tur, drayver, yoqilganmi)] — bu loyihaga qo'shimcha turlar. Sifat turlari faqat testi bor loyihaga."""
    units = any(k.split(":")[0] in UNITS for k in kinds)
    return ([x for x in FOLDER if units or not x[0].startswith("test.")] if repos else []) + ([("web.perf", "webperf", True)] if web else [])


def _project_for(args) -> tuple:
    """(konfiguratsiya fayli, xato kodi): shu narsaning loyihasi bo'lsa — o'sha, chiqarilgan bo'lsa — tiklanadi, bo'lmasa `init`."""
    from . import targets as tg
    try:
        items = [tg.classify(x, args.as_kind) for x in args.things]
    except tg.TargetError as e:
        return None, _err(str(e))
    first = items[0]
    locs = [t.location.rstrip("/") if t.kind == "web" else t.location for t in items]

    def holds(f):                                        # shu narsa uchun oldin yaratilgan konfiguratsiyami
        old = config.load(f)
        return locs[0] in {str(r.path) for r in old.repos.values()} | {r.origin for r in old.repos.values()} \
            | {t.location for t in old.targets.values()} | {old.web.base_url if old.web else "", old.api.spec if old.api else ""}

    name, n = _slug(args.name or first.name), 1
    base = name
    known = remember.find(locs, name if args.name else None)

    def busy(name):                                      # nom boshqa loyihaniki (ro'yxatda yoki chiqarilgan)
        f = paths.project_config(name)
        return not holds(f) if f.exists() else not args.name and name != known and remember.exists(name)

    while busy(name):
        if args.name:
            return None, _err(f"«{name}» nomli boshqa loyiha bor ({paths.project_config(name)}) — --name bilan boshqa nom bering")
        n += 1
        name = f"{base[:37]}-{n}"
    if known and not paths.project_config(name).exists():
        name = known
    cfg_file = paths.project_config(name)
    args.name, args.output, args.force = name, None, False
    if cfg_file.exists():
        print(f"Loyiha bor: {cfg_file}")
        return cfg_file, 0
    if name == known:
        return cfg_file, _restore(args, cfg_file, all(t.kind == "source" for t in items))
    return cfg_file, cmd_init(args)


def _restore(args, cfg_file: Path, local: bool) -> int:
    """Chiqarilgan loyihani qaytaradi: sozlama tiklanadi, git o'zgargan bo'lsa — turlar qayta aniqlanib, yangilari qo'shiladi."""
    d = remember.folder(args.name)
    text = (d / "config.toml").read_text(encoding="utf-8")
    added = []
    if not (local and remember.is_same(args.name)):
        tmp = d / "init.new.toml"
        args.output, args.force = str(tmp), True
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cmd_init(args)
        if code:
            print(out.getvalue(), end="")
            return code
        fresh = tmp.read_text(encoding="utf-8")
        tmp.unlink()
        old = (d / "init.toml").read_text(encoding="utf-8") if (d / "init.toml").is_file() else None
        text, added = remember.merge(text, old, fresh)
        remember.keep_init(args.name, fresh)
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    cfg_file.write_text(text, encoding="utf-8")
    print(f"Oldingi sozlama tiklandi: {cfg_file}" + (f"\nYangi aniqlandi: {', '.join(added)}" if added else ""))
    return 0


def cmd_test(args):
    """Bir buyruqda: turini aniqlash → konfiguratsiya → run → hisobot (va --video)."""
    cfg_file, code = _project_for(args)
    if code:
        return code
    args.config, args.project = str(cfg_file), None
    args.kind = args.repo = args.baseline = None
    args.json = args.quiet = False
    print()
    return cmd_run(args)


def _add_missing(cfg):
    """Eski konfiguratsiyaga keyin paydo bo'lgan tezkor tekshiruvlarni qo'shadi (fayl oxiriga, qolgani o'zgarmaydi)."""
    have = {k.kind for k in cfg.kinds.values()}
    want = ([("sec.sast", "sast", True), ("sec.deps", "deps", True)] if cfg.repos else []) + ([("sec.dast", "dast", False)] if cfg.web else []) \
        + _extra(bool(cfg.repos), bool(cfg.web), cfg.kinds)
    new = [w for w in want if w[0] not in have]
    if not new or not cfg.source:
        return cfg
    text = cfg.source.read_text(encoding="utf-8").rstrip("\n") + "\n"
    for kid, driver, on in new:
        text += f'\n[kinds."{kid}"]\nrepo = ""\ndriver = "{driver}"\n' + ("" if on else "enabled = false\n")
    config.parse(tomllib.loads(text))
    cfg.source.write_text(text, encoding="utf-8")
    return config.load(cfg.source)


STATE = {"ready": "✅ hozir yuradi", "setup": "🔧 kerak", "write": "✍️ test yozish kerak"}


def _memory_lines(m: dict) -> list:
    if not m["total"]:
        out = []
    elif m["cached"]:
        out = [f"♻️ Fayllar o'zgarmagan: {m['total']} fayl .sinovchi dan olindi, qayta o'qilmadi"]
    elif m["changed"] is not None and m["read"] < m["total"]:
        out = [f"♻️ {m['changed']} fayl o'zgargan: {m['read']} tasi qayta o'qildi, qolgani .sinovchi dan"]
    else:
        out = [f"O'rganildi: {m['total']} fayl"]
    i = m["impact"]
    if m["last_run"]:
        out.append(f"Oxirgi tekshiruv: {m['last_run']}" + (", shundan beri kod " + ("o'zgarmagan" if m["same_since_run"] else "o'zgargan: qayta tekshiring") if m["total"] else ""))
    if i["changed"]:
        out.append(f"Ta'siri: {i['changed']} o'zgargan fayl → {i['affected']} bog'liq fayl, {i['tests']} test fayli"
                   + (f"; {i['wide']} tasining ta'sirini avtomatik bilib bo'lmaydi" if i["wide"] else ""))
    return out + [f"Xarita: {x}" for x in m["stores"]]


def cmd_map(args):
    """Xaritani ko'rsatish, bitta faylning ta'siri, bitta faylga eksport."""
    from . import atlas, study
    if args.file:
        f = Path(args.file).expanduser()
        d = atlas.read_file(f)
        if d is None:
            return _err(f"{f} — Sinovçi xaritasi emas")
        if args.json:
            print(json.dumps(d, ensure_ascii=False, indent=2))
            return 0
        print(f"{d.get('name')} ({d.get('kind')})" + ("" if not d.get("last_run") else f" · oxirgi tekshiruv: {d['last_run'].get('id')} — {d['last_run'].get('status')}"))
        print("\n" + d["context"])
        return 0
    cfg = _cfg(args)
    if args.impact:
        maps = study.look(cfg)
        for root, m in maps.items():
            p = Path(args.impact)
            r = p.resolve().relative_to(root).as_posix() if p.is_absolute() and p.resolve().is_relative_to(root) else p.as_posix()
            if r in m["files"]:
                d = atlas.impact(m["files"], {}, [r])
                if args.json:
                    print(json.dumps(d, ensure_ascii=False, indent=2))
                else:
                    print("\n".join(study.delta_md({**d, "since": r})[1:]))
                return 0
        return _err(f"{args.impact} — loyihada bunday fayl yo'q")
    data, d = study.study(cfg, fresh=False)
    text = (d / "context.md").read_text(encoding="utf-8")
    if args.export:
        out = Path(args.export).expanduser()
        out = out if out.name.endswith(atlas.NAME) else out.with_name(out.name + atlas.NAME)
        if out.is_symlink() or out.is_dir() or out.exists() and atlas.read_file(out) is None:
            return _err(f"{out} — boshqa fayl, ustidan yozilmaydi")
        maps = study.look(cfg)
        for root in maps:
            text = text.replace(str(root), ".")
        text = text.replace(str(Path.home()), "~")
        atlas.write_file(out, cfg.name, "source" if maps else "target", text, files={n: atlas.shared(maps[p]) for n, p in study._source_roots(cfg)})
        print(f"Yozildi: {out}")
        return 0
    print(json.dumps(data["memory"], ensure_ascii=False, indent=2) if args.json else text)
    return 0


def cmd_study(args):
    """O'rganish: konfiguratsiya + profil + kontekst + takliflar. Hech narsa yuritilmaydi."""
    from . import study
    if args.things:
        cfg_file, code = _project_for(args)
        if code:
            return code
        cfg = config.load(cfg_file)
    else:
        cfg = _cfg(args)
    data, d = study.study(_add_missing(cfg), fresh=not args.things)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    p = data["profile"]
    print()
    if p["source"]:
        print("Tillar: " + (", ".join(x["name"] for x in p["languages"]) or "—") + f" · {p['files']} fayl, {p['lines']} qator")
        print(f"Freymvork: {', '.join(p['frameworks']) or '—'} · endpoint {p['endpoints']} · ekran {p['screens']} · test fayli {p['tests']}")
    print("\n".join(_memory_lines(data["memory"])))
    for n in data["notes"]:
        print(f"⚠️ {n}")
    print("\nNimani test qilish mumkin:")
    for g in data["groups"]:
        items = [s for s in data["suggestions"] if s["group"] == g["id"]]
        if items:
            print(f"\n{g['title']}")
        for s in items:
            print(f"  {STATE[s['state']]}{'' if s['state'] != 'setup' else ': ' + s['need']}")
            print(f"     {s['title']}" + (f"  [{', '.join(s['kinds'])}]" if s["kinds"] else ""))
            print(f"     {s['why']}")
    print(f"\nKontekst (yordamchi uchun): {data['context']}")
    print(f"Takliflar: {d / 'profile.json'}")
    print(f"Tanlab yuritish: sinovchi run -p {cfg.name} -k <tur> [-k <tur>]")
    return 0


def cmd_video(args):
    from .lang import LANGS
    langs = [x.strip() for x in args.lang.split(",") if x.strip()] if args.lang else list(LANGS)
    if not langs or set(langs) - set(LANGS):
        return _err(f"--lang: {', '.join(LANGS)} (vergul bilan bir nechtasi)")
    return _video(runner.find_run(_cfg(args).name, args.run), args.voice, args.no_voice, langs)


def _video(run_dir, voice=None, silent=False, langs=None):
    from . import video as v
    from .lang import LANGS
    try:
        out, notes = v.make_all(run_dir, langs or LANGS, voice, silent, progress=lambda m: print(m, flush=True))
    except v.VideoError as e:
        return _err(f"video tayyorlanmadi: {e}")
    for n in notes:
        print(f"⚠️ {n}")
    for f in out:
        print(f"Video: {f}")
    return 0


def cmd_init(args):
    from urllib.parse import urlsplit
    from . import targets as tg
    try:
        items = [tg.classify(x, args.as_kind) for x in args.things]
    except tg.TargetError as e:
        return _err(str(e))
    name = _slug(args.name or (items[0].name if len(items) == 1 else Path.cwd().name))
    target = Path(args.output).expanduser() if args.output else paths.project_config(name)
    if target.exists() and not args.force:
        return _err(f"{target} allaqachon bor (--force bilan qayta yoziladi)")
    for it in items:
        if it.kind == "source" and target.resolve().is_relative_to(Path(it.location)):
            return _err("konfiguratsiya tekshiriladigan repo ichiga yozilmaydi — boshqa --output tanlang")
    data = {"project": {"name": name}, "repos": {}, "targets": {}, "kinds": {}}
    hosts = list(config.DEFAULT_HOSTS)
    used = set()

    def key_for(n):
        k = re.sub(r"[^A-Za-z0-9_-]+", "-", n)[:40] or "obyekt"
        while k in used:
            k += "-2"
        used.add(k)
        return k

    for it in items:
        print(f"· {it.location} → {it.kind} ({it.detail})")
        if it.kind in tg.SOURCE_LIKE:
            try:
                path = tg.materialize(it, name, args.ref)
            except (tg.TargetError, OSError) as e:
                return _err(f"{it.location}: {e}")
            if it.kind != "source":
                print(f"  ochildi: {path}")
            found = detect.projects(path)
            if (not found or found[0][0] != "") and (it.kind != "source" or not any((path / rel / ".git").exists() for rel, _ in found)):
                # ildiz ham yoziladi: ichki paketlardan tashqaridagi kod (masalan Xcode ilovasi) tekshiruvsiz qolmasin, git/arxiv esa
                # shu yozuv orqali qayta olinadi. Ichki loyihalar alohida git repo bo'lsa — har biri o'z ildizi bilan
                found.insert(0, ("", detect.detect(path)))
            for rel, d in found or [("", detect.detect(path))]:
                key = key_for(f"{it.name}-{rel}" if rel else it.name)
                repo = {"path": str(path / rel) if rel else str(path), "stack": d["stack"]}
                if it.kind != "source" and not rel:
                    repo.update({"origin": it.location, "origin_kind": it.kind})
                    if args.ref and it.kind == "git":
                        repo["ref"] = args.ref
                data["repos"][key] = repo
                detect.add_kinds(data["kinds"], d, key)
                if rel:
                    print(f"  {rel}: {', '.join(d['stacks'])}")
                for n in d["notes"]:
                    print(f"  · {n}")
        elif it.kind in ("web", "api"):
            u = urlsplit(it.location)
            if u.hostname and u.hostname not in hosts:
                hosts.append(u.hostname)
                print(f"  allowed_hosts ga qo'shildi: {u.hostname} — faqat dev/test stend bo'lsin")
            if it.kind == "web":
                data["web"] = {"base_url": it.location.rstrip("/")}
                data["kinds"]["web.smoke"] = {"repo": "", "driver": "websmoke"}
                data["kinds"]["sec.dast"] = {"repo": "", "driver": "dast", "enabled": False}
                print("  web.smoke: sahifa ochilishi, xatolar, telefon ko'rinishi; ssenariylar: sinovchi scenario init --type web")
            else:
                data["api"] = {"base_url": f"{u.scheme}://{u.netloc}", "spec": it.location}
                print("  be.api: OpenAPI bo'yicha faqat o'quvchi so'rovlar; ssenariylar: scenario init")
        else:
            data["targets"][key_for(it.name)] = {"kind": it.kind, "location": it.location}
            if it.kind in config.APP_TARGETS:
                data["kinds"].setdefault("app.audit", {"repo": "", "driver": "audit"})
                print("  app.audit: manifest/Info.plist, sirlar, ichki manzillar (barcha ilova obyektlari)")
            elif it.kind == "binary":
                data["kinds"]["bin.audit"] = {"repo": "", "driver": "binary"}
                print("  bin.audit: arxitektura, himoya bayroqlari, imzo, ichidagi sirlar (ishga tushirilmaydi)")
            elif it.kind == "image":
                data["kinds"]["image.audit"] = {"repo": "", "driver": "image"}
                print("  image.audit: root, sirlar, portlar, hajm (konteyner ishga tushirilmaydi)")
    if data.get("api") and not data["repos"]:
        data["kinds"]["be.api"] = {"repo": "", "driver": "api"}
    if data["repos"] or any(t["kind"] != "image" for t in data["targets"].values()):
        # har qanday kirish kamida shularni oladi; sof binary'da matn yo'q — uning sirlarini bin.audit ko'radi
        pure = not data["repos"] and all(it.kind == "binary" and "skript" not in it.detail for it in items)
        for kid, driver in BASELINE[:1] if pure else BASELINE:
            data["kinds"][kid] = {"repo": "", "driver": driver}
    for kid, driver, on in _extra(bool(data["repos"]), bool(data.get("web")), data["kinds"]):
        data["kinds"].setdefault(kid, {"repo": "", "driver": driver, **({} if on else {"enabled": False})})
    for sect in ("repos", "targets"):
        if not data[sect]:
            del data[sect]
    data["retention"] = {"keep_runs": 50, "keep_reports": 10}
    data["safety"] = {"allowed_hosts": hosts}
    text = "# sinovchi konfiguratsiyasi — sinovchi init yaratdi, qo'lda tahrirlash mumkin\n" + config.dumps(data)
    config.parse(tomllib.loads(text))  # o'zimiz yozganini tekshiramiz
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    if target == paths.project_config(name):
        remember.keep_init(name, text)
    print(f"Yozildi: {target}")
    print(f"Turlar: {', '.join(data['kinds']) or 'yo‘q'}")
    return 0


def cmd_fetch(args):
    """git/arxivdan olingan manbalarni yangilash."""
    from . import targets as tg
    cfg = _cfg(args)
    n = 0
    for r in cfg.repos.values():
        if not r.origin_kind:
            continue
        t = tg.Target(r.origin_kind, r.origin, r.path.name)
        try:
            if r.origin_kind == "git":
                tg.clone(r.origin, r.path, r.ref or None)
            else:
                tg.unpack(Path(r.origin).expanduser(), r.path)
        except (tg.TargetError, OSError) as e:
            return _err(f"{r.name}: {e}")
        print(f"{r.name}: yangilandi ← {t.location}")
        n += 1
    if not n:
        print("Yangilanadigan manba yo'q (faqat git/arxivdan olinganlar)")
    return 0


def cmd_check(args):
    cfg = _cfg(args)
    print(f"{cfg.source}: to'g'ri — loyiha '{cfg.name}', repo: {len(cfg.repos)}, tur: {len(cfg.kinds)}")
    for r in cfg.repos.values():
        if not r.path.is_dir():
            print(f"  ⚠️ {r.name}: papka yo'q — {r.path}")
    return 0


def _summary_lines(data: dict) -> list:
    s = data["summary"]
    lines = [f"{data['project']} · {data['run_id']} · {ICON.get(data['status'], '')} {data['status']} · "
             f"{data['duration']:.1f} s",
             f"testlar: {s['cases']} | ✅ {s['passed']} | ❌ {s['failed']} | ⚠️ {s['error']} | "
             f"⏭ {s['skipped']} | 🔁 {s['flaky']}" + (f" | xato emas: {s['dismissed']}" if s.get("dismissed") else ""), ""]
    for su in data["suites"]:
        n = len(su["cases"])
        ok = sum(1 for c in su["cases"] if c["status"] in ("passed", "flaky"))
        lines.append(f"{ICON.get(su['status'], '')} {title(su['kind']):28} {su['repo']:14} {ok}/{n}"
                     + (f"  — {su['message']}" if su.get("message") else ""))
        bad = [c for c in su["cases"] if c["status"] in ("failed", "error")]
        for c in bad[:10]:
            first = (c.get("message") or "").splitlines()[0][:160] if c.get("message") else ""
            where = f"{c['classname']} › " if c.get("classname") else ""
            lines.append(f"     ❌ {where}{c['name']}" + (f": {first}" if first else ""))
        if len(bad) > 10:
            lines.append(f"     … yana {len(bad) - 10} ta")
    return lines


def cmd_run(args):
    cfg = _cfg(args)
    for k in args.kind or []:
        if k.removeprefix("=") not in cfg.kinds and k not in {kc.kind for kc in cfg.kinds.values()}:
            return _err(f"'{k}' turi konfiguratsiyada yo'q")
    for r in args.repo or []:
        if r not in cfg.repos:
            return _err(f"'{r}' repo konfiguratsiyada yo'q")
    if not runner.select(cfg, args.kind, args.repo):
        return _err("bajariladigan tur yo'q (konfiguratsiyada [kinds] bo'sh yoki hammasi o'chirilgan)")
    prog = None if args.quiet or args.json else (lambda m: print(m + "\n", end="", flush=True))      # bitta yozuv: parallel satrlar yopishmasin
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, signal.default_int_handler)      # ikkala signal ham testlarni o'chirib chiqadi
    run, run_dir, data = runner.run(cfg, args.kind, args.repo, progress=prog, baseline=args.baseline, changed=getattr(args, "changed", False))
    if args.json:
        print(json.dumps({"run_dir": str(run_dir), **data}, ensure_ascii=False, indent=2))
    else:
        print()
        print("\n".join(_summary_lines(data)))
        print(f"\nChiqarish mumkinmi: {report.verdict(data)[1]}")
        print(f"Hisobot: {run_dir / 'report.html'}")
        print(f"Odam uchun: {run_dir / 'summary.uz.html'} (ru, en ham bor)")
        print(f"Yordamchi uchun: {run_dir / 'fix.md'}")
        if args.video:
            _video(run_dir)
    removed = runner.clean(cfg.name, cfg.keep_runs)
    if removed and not args.json:
        print(f"Eski run'lar o'chirildi: {len(removed)} ta (keep_runs = {cfg.keep_runs})")
    return 0 if data["status"] in ("passed", "flaky", "skipped", "not_applicable") else 1


MARK = {commits.BROKE: "❌", commits.FINE: "✅", commits.UNCHECKED: "⚠️"}


def _verdict_lines(e: dict) -> list:
    """Bitta commit hukmi: nima buzildi, nega, nima isbotlanmagan."""
    out = [f"{MARK[e['verdict']]} {e['sha'][:7]} {e['subject']}: {e['verdict']}"]
    out += [f"     buzildi: {x}" + (f" — {e['messages'][x]}" if e["messages"].get(x) else "") for x in e["new"][:10]]
    out += [f"     … yana {len(e['new']) - 10} ta"] * (len(e["new"]) > 10)
    out += [f"     sababi: {w}" for w in e["why"]]
    for key, name in (("fixed", "tuzaldi"), ("still", "oldindan yiqilgan"), ("flaky", "beqaror"), ("stopped", "endi yurmaydi"), ("removed", "o'chirilgan test"),
                      ("outside", "yangi zaiflik, lekin commit paketlarga tegmagan")):
        if e[key]:
            out.append(f"     {name}: {len(e[key])} — " + "; ".join(e[key][:3]) + (" …" if len(e[key]) > 3 else ""))
    if e.get("packages") and not any(e["packages"] in w for w in e["why"]):
        out.append("     node_modules nusxaga ko'chirilmadi: " + e["packages"])
    n = e.get("lines") or {}                                 # 0023 dan oldingi hukmlarda yo'q
    if n.get("total"):
        out.append(f"     o'zgargan satrlar: {n['ran']}/{n['total']} testda yurgan (natijasi tekshirilgani emas)")
    if n.get("unmeasured"):
        out.append("     satrlar o'lchanmadi, importlarga qaraldi: " + "; ".join(n["unmeasured"][:3]) + (" …" if len(n["unmeasured"]) > 3 else ""))
    if n.get("deleted"):
        out.append("     o'chirilgan satrlar bor, ularni o'lchab bo'lmaydi: " + ", ".join(n["deleted"][:3]) + (" …" if len(n["deleted"]) > 3 else ""))
    if e["missing"]:
        out.append("     git'da yo'q, toza nusxaga tushmagan: " + ", ".join(e["missing"]))
    return out


def _signals() -> None:
    if threading.current_thread() is threading.main_thread():
        for s in (signal.SIGTERM, signal.SIGINT):            # `watch &` da shell SIGINT ni o'chiradi, bu testlarga ham o'tib qolardi
            signal.signal(s, signal.default_int_handler)
    for k in commits.GIT_ENV:                                # git hook ichidan chaqirilsa, bular asl repo'ga ishora qiladi
        os.environ.pop(k, None)


def cmd_commit(args):
    _signals()
    prog = None if args.quiet or args.json else (lambda m: print(m + "\n", end="", flush=True))
    e = commits.check(_cfg(args), args.sha, args.repo, prog, args.again)
    print(json.dumps(e, ensure_ascii=False, indent=2) if args.json else "\n".join(_verdict_lines(e)))
    return {commits.FINE: 0, commits.BROKE: 1}.get(e["verdict"], 3)


def cmd_watch(args):
    _signals()
    cfg = _cfg(args)
    root, names = commits.source(cfg, args.repo)
    os.nice(10)                                              # fon ishi: Mac'dagi asosiy ishga xalaqit bermasin
    print(f"{root} kuzatilmoqda. To'xtatish: Ctrl-C", flush=True)
    commits.watch(cfg, names[0], None if args.quiet else (lambda m: print(m + "\n", end="", flush=True)),
                  lambda e: print("\n".join(_verdict_lines(e)), flush=True))
    return 0


def cmd_commits(args):
    got = commits.history(_cfg(args), args.repo)[:args.last]
    if args.json:
        print(json.dumps(got, ensure_ascii=False, indent=2))
        return 0
    for e in got:
        note = f"{len(e['new'])} ta yangi yiqilish" if e["new"] else e["why"][0] if e["why"] else f"tuzaldi: {len(e['fixed'])}" if e["fixed"] else ""
        print(f"{MARK[e['verdict']]} {e['sha'][:7]}  {e['verdict']:14}  {e['subject'][:60]}" + (f"  — {note}" if note else ""))
    if not got:
        print("Hali commit tekshirilmagan: sinovchi commit yoki sinovchi watch")
    return 0


def cmd_mcp(args):
    from . import mcp
    return mcp.serve()


def cmd_connect(args):
    """Yordamchilarga ulash buyruqlari. Hech narsa yozilmaydi — odam o'zi bajaradi."""
    from . import connect
    rows = connect.table()
    if args.assistant:
        rows = [x for x in rows if x["id"] == args.assistant]
        if not rows:
            return _err(f"'{args.assistant}' ro'yxatda yo'q. Bor: " + ", ".join(x["id"] for x in connect.table()))
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    print("\n\n".join(connect.text(x) for x in rows))
    if not args.assistant:
        print("\nRo'yxatda yo'q yordamchi MCP (stdio) ni tushunsa, server buyrug'i:\n  " + shlex.join(connect.server()))
    print("\nSinovçi o'zi hech narsa yubormaydi. Bulutdagi yordamchi esa o'qigan natijasini o'z xizmatiga yuboradi; lokal modelda u kompyuterda qoladi.")
    return 0


def cmd_brief(args):
    """Oxirgi natijaning qisqa matni: kichik lokal modelga beriladi."""
    cfg = _cfg(args)
    if args.chars < 2000 or args.skip < 0:
        return _err("--chars kamida 2000, --skip kamida 0 bo'lsin")
    print(handoff.brief(results.read(runner.find_run(cfg.name, args.run) / "results.json"), args.chars, args.skip))
    return 0


def cmd_verify(args):
    cfg = _cfg(args)
    spec = Path(args.spec_file).expanduser()
    if not spec.is_file():
        return _err(f"spec fayli topilmadi: {spec}")
    prog = None if args.quiet or args.json else (lambda m: print(m, flush=True))
    run, run_dir, data = verify_mod.verify(cfg, spec, args.scenarios, regression=not args.no_regression,
                                           progress=prog, baseline=args.baseline)
    if args.json:
        print(json.dumps({"run_dir": str(run_dir), **data}, ensure_ascii=False, indent=2))
    else:
        acc = next(s for s in data["suites"] if s["kind"] == verify_mod.KIND)
        print()
        for c in acc["cases"]:
            print(f"{ICON[c['status']]} {c['name']}")
            if c["status"] != "passed" and c.get("message"):
                print("   " + c["message"].splitlines()[0])
        print("\n".join(_summary_lines(data)))
        print(f"\nChiqarish mumkinmi: {report.verdict(data)[1]}")
        print(f"Hisobot: {run_dir / 'report.html'}")
    runner.clean(cfg.name, cfg.keep_runs)
    return 0 if data["status"] in ("passed", "flaky", "skipped", "not_applicable") else 1


def cmd_scenario(args):
    cfg = _cfg(args)
    spec = Path(args.spec_file).expanduser() if args.spec_file else None
    if args.action == "init" and not spec:
        return _err("--spec-file kerak")
    d = Path(args.dir).expanduser() if args.dir else verify_mod.scenarios_dir(cfg.name, verify_mod.spec_id(spec)) \
        if spec else None
    if d is None:
        return _err("--dir yoki --spec-file kerak")
    if args.action == "init":
        made = verify_mod.init_scenarios(spec, d, args.type)
        print(f"Papka: {d}")
        for f in made:
            print(f"  + {f.name}")
        print(f"Yangi qoralama: {len(made)} ta (bor ssenariylarga tegilmadi)")
        return 0
    try:
        scs = scen.load_dir(d)
    except scen.ScenarioError as e:
        return _err(str(e))
    have = {s.ac for s in scs}
    print(f"Papka: {d} — ssenariy: {len(scs)} ta, xato yo'q")
    if spec:
        for ac, text in scen.spec_acs(spec):
            print(f"  {'✅' if ac in have else '— '} {ac}: {text[:100]}")
        missing = [ac for ac, _ in scen.spec_acs(spec) if ac not in have]
        if missing:
            print(f"Ssenariysiz AC: {', '.join(missing)}")
            return 1
    return 0


def cmd_tools(args):
    import shutil
    import subprocess
    from .drivers import accept
    if args.tool == "gapiring":
        from . import video
        if args.action != "link" or not args.model:
            return _err("sinovchi tools link gapiring --model <papka> [--python <venv python>] [--voice m1|f1]")
        try:
            print(f"Yozildi: {video.link(args.model, args.python, args.voice)}")
        except video.VideoError as e:
            return _err(str(e))
        return 0
    npm = shutil.which("npm")
    if not npm:
        return _err("npm topilmadi (Node.js kerak)")
    d = accept.tools_dir()
    (d / "browsers").mkdir(parents=True, exist_ok=True)
    env = {"PLAYWRIGHT_BROWSERS_PATH": str(d / "browsers"), **os.environ}
    print(f"Playwright o'rnatiladi: {d} (loyiha repo'lariga tegilmaydi; internetdan yuklanadi)")
    for cmd in ([npm, "install", "--prefix", str(d), "--no-audit", "--no-fund", "playwright@1", "axe-core@4"],
                [str(d / "node_modules" / ".bin" / "playwright"), "install", "chromium"]):
        print("$ " + " ".join(cmd))
        if subprocess.run(cmd, cwd=d, env=env).returncode != 0:
            return _err("o'rnatish muvaffaqiyatsiz")
    print("Tayyor.")
    return 0


def cmd_report(args):
    cfg = _cfg(args)
    d = runner.find_run(cfg.name, args.run)
    data = results.read(d / "results.json")
    if not (d / "report.html").is_file() or args.rebuild:
        report.write(data, d)
        handoff.write(data, d)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    elif args.md:
        print((d / "report.md").read_text(encoding="utf-8"), end="")
    else:
        print("\n".join(_summary_lines(data)))
        print(f"\nChiqarish mumkinmi: {report.verdict(data)[1]}")
        print(f"Hisobot: {d / 'report.html'}")
    return 0


def cmd_diff(args):
    cfg = _cfg(args)
    runs = runner.list_runs(cfg.name)
    if args.a and args.b:
        a, b = args.a, args.b
    elif args.a:
        a, b = args.a, (runs[-1] if runs else None)
    else:
        if len(runs) < 2:
            return _err("solishtirish uchun kamida ikki run kerak")
        a, b = runs[-2], runs[-1]
    da = results.read(runner.find_run(cfg.name, a) / "results.json")
    db = results.read(runner.find_run(cfg.name, b) / "results.json")
    diff = baseline.compare(db, da)
    print(f"{a} → {b}  (solishtirilgan tur×repo: {diff['compared_suites']})")
    for key, head in (("new_failures", "❌ yangi yiqilgan"), ("fixed", "✅ tuzalgan"),
                      ("still_failing", "⏳ hali yiqilgan"), ("flaky", "🔁 beqaror"), ("stopped", "⏭ endi yurmagan")):
        print(f"{head}: {len(diff[key])}")
        for x in diff[key][:50]:
            print(f"   {x}")
    print(f"yangi test: {diff['new_tests']}, yo'qolgan: {diff['removed_tests']}")
    return 1 if diff["new_failures"] else 0


def cmd_baseline(args):
    cfg = _cfg(args)
    if args.action == "set":
        rid = runner.find_run(cfg.name, args.run).name
        baseline.pin(cfg.name, rid)
        print(f"Baza qadaldi: {rid} (clean uni o'chirmaydi)")
    elif args.action == "clear":
        baseline.unpin(cfg.name)
        print("Baza olib tashlandi — endi oldingi run bilan solishtiriladi")
    else:
        p = baseline.pinned(cfg.name)
        print(f"Qadalgan baza: {p}" if p else "Qadalgan baza yo'q — oldingi run bilan solishtiriladi")
    return 0


def cmd_dismiss(args):
    cfg = _cfg(args)
    if not args.finding:
        items = dismiss.load(cfg.name)
        for x in items:
            print(f"{x['kind']} · {x['repo']} · {x['name']}\n   sababi: {x['reason']}  ({x['when'][:10]})")
        print(f"Jami belgilangan: {len(items)}")
        return 0
    d = runner.find_run(cfg.name, args.run)
    data = results.read(d / "results.json")
    try:
        if args.undo:
            n = dismiss.undo(cfg.name, data, args.finding, args.kind, args.repo)
        else:
            n = dismiss.add(cfg.name, data, args.finding, args.reason or "", args.kind, args.repo)
    except ValueError as e:
        return _err(str(e))
    data = dismiss.reapply(cfg.name, d)
    runner.export(data, d)
    print(f"{'Belgi olindi' if args.undo else 'Xato emas deb belgilandi'}: {n} ta")
    print(f"Chiqarish mumkinmi: {report.verdict(data)[1]}")
    if any(d.glob("summary*.mp4")):
        print("Video eski natijani aytadi: sinovchi video bilan qayta tayyorlang")
    return 0


def cmd_standards(args):
    from . import lang, standards
    cfg = _cfg(args)
    data = results.read(runner.find_run(cfg.name, args.run) / "results.json")
    if not any("covers" in s for s in data["suites"]):
        return _err("bu run'da standartlar yozilmagan — qayta tekshiring: sinovchi run")
    cover = standards.coverage(data)
    if args.json:
        print(json.dumps(cover, ensure_ascii=False, indent=1))
        return 0
    icon = {"found": "❌", "clean": "🔹", "off": "⏭", "manual": "👤"}
    for s in cover:
        print(f"\n{s['name']} {s['version']}" + ("" if s["relevant"] else f" — {lang.tr('s.none', 'uz').lower()}"))
        if not s["relevant"]:
            continue
        for k in standards.STATES:
            rows = [r for r in s["rows"] if r["state"] == k]
            if rows and (k in ("found", "clean") or args.all):
                for r in rows:
                    n = f" — {lang.tr('s.n', 'uz', bad=r['bad'], warn=r['warn'])}" if k == "found" else ""
                    print(f"  {icon[k]} {r['id']} {handoff._title(r, 'uz')}{n}")
            elif rows:
                print(f"  {icon[k]} {lang.tr('s.' + k, 'uz')}: {len(rows)}")
    print("\n" + lang.tr("p.std.note", "uz"))
    return 0


def cmd_runs(args):
    cfg = _cfg(args)
    for r in runner.list_runs(cfg.name):
        try:
            data = results.read(paths.runs_dir(cfg.name) / r / "results.json")
            print(f"{r}  {ICON.get(data['status'], '')} {data['status']:8} {data['summary']['cases']} test")
        except (OSError, ValueError, KeyError):
            print(f"{r}  (o'qilmadi)")
    return 0


def cmd_clean(args):
    cfg = _cfg(args)
    keep = args.keep if args.keep is not None else cfg.keep_runs
    old = runner.clean(cfg.name, keep, dry_run=args.dry_run)
    verb = "o'chiriladi" if args.dry_run else "o'chirildi"
    print(f"{len(old)} ta run {verb} (qoladi: {keep})")
    for r in old:
        print(f"  {r}")
    return 0


def cmd_plugins(args):
    from . import plugins as pl
    reg = pl.registry()
    if args.action == "list":
        rows = [{"name": p.name, "source": p.source, "api": p.api, "path": str(p.path), "description": p.description,
                 "provides": p.provides()} for p in reg.plugins.values()]
        if args.json:
            print(json.dumps({"api": pl.API_VERSION, "mode": pl.mode(), "user_dir": str(pl.user_dir()),
                              "plugins": rows, "warnings": reg.warnings, "problems": reg.problems},
                             ensure_ascii=False, indent=2))
            return 0
        print(f"Plaginlar (API {pl.API_VERSION}; foydalanuvchi papkasi: {pl.user_dir()}"
              + ("; rejim: faqat ichki" if pl.mode() == "builtin" else "") + ")")
        for r in rows:
            print(f"  {r['name']:12} {pl.SOURCES[r['source']]:13} {', '.join(r['provides']) or '—'}")
        for w in reg.warnings:
            print(f"  ⚠️ {w}")
        for e in reg.problems:
            print(f"  ❌ {e}")
        return 0
    errors = list(reg.problems)
    if args.paths:
        for f in args.paths:
            try:
                p = pl.read(Path(f).expanduser().resolve(), "user")
            except pl.PluginError as e:
                errors.append(str(e))
                continue
            errors += pl.verify(p)
            print(f"{p.name}: {', '.join(p.provides()) or 'hech narsa bermaydi'}")
    else:
        for p in reg.plugins.values():
            errors += pl.verify(p)
    for w in reg.warnings:
        print(f"⚠️ {w}")
    for e in errors:
        print(f"❌ {e}")
    if not errors:
        print(f"Plaginlar to'g'ri ({len(reg.plugins)} ta yuklangan" + (f", {len(args.paths)} ta fayl tekshirildi" if args.paths else "") + ")")
    return 1 if errors else 0


def build_parser():
    p = argparse.ArgumentParser(prog="sinovchi", description="QA vositasi: test to'plamlarini yuritadi va natijani yig'adi.")
    p.add_argument("--version", action="version", version=f"sinovchi {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def with_cfg(sp):
        sp.add_argument("-c", "--config", help="konfiguratsiya fayli")
        sp.add_argument("-p", "--project", help="loyiha nomi (~/.config/sinovchi/projects/<nom>.toml)")
        return sp

    sp = sub.add_parser("kinds", help="test turlari ro'yxati")
    sp.set_defaults(fn=cmd_kinds)

    sp = sub.add_parser("detect", help="repo'dan test turlarini aniqlash (faqat o'qiydi)")
    sp.add_argument("repos", nargs="+")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_detect)

    sp = sub.add_parser("init", help="konfiguratsiya: papka, git URL, arxiv, apk/aab/ipa/app, binary, web/API URL, docker://image")
    sp.add_argument("things", nargs="+", metavar="OBYEKT")
    sp.add_argument("--as", dest="as_kind", help="turini aniq ko'rsatish: source, git, archive, apk, aab, ipa, ios-app, binary, file, web, api, image")
    sp.add_argument("--ref", help="git branch yoki tag")
    sp.add_argument("--name", help="loyiha nomi")
    sp.add_argument("--output", help="fayl yo'li (sukut: ~/.config/sinovchi/projects/<nom>.toml)")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(fn=cmd_init)

    sp = with_cfg(sub.add_parser("fetch", help="git/arxivdan olingan manbalarni yangilash"))
    sp.set_defaults(fn=cmd_fetch)

    sp = with_cfg(sub.add_parser("check", help="konfiguratsiyani tekshirish"))
    sp.set_defaults(fn=cmd_check)

    sp = with_cfg(sub.add_parser("run", help="testlarni yuritish"))
    sp.add_argument("--changed", action="store_true", help="faqat o'zgarish ta'sir qilgan testlar (flutter, pytest, unittest, jest, vitest; bilib bo'lmasa — to'liq)")
    sp.add_argument("-k", "--kind", action="append", help="faqat shu tur (bir necha marta); «=be.unit» — aynan shu yozuv, «be.unit:nom» larsiz")
    sp.add_argument("-r", "--repo", action="append", help="faqat shu repo (bir necha marta)")
    sp.add_argument("--json", action="store_true", help="natijani JSON bilan chiqarish")
    sp.add_argument("-q", "--quiet", action="store_true")
    sp.add_argument("--baseline", help="shu run bilan solishtirish (sukut: qadalgan baza yoki oldingi)")
    sp.add_argument("--video", action="store_true", help="ovozli video xulosa ham tayyorlash")
    sp.set_defaults(fn=cmd_run)

    sp = with_cfg(sub.add_parser("commit", help="bitta commit'ni toza nusxada tekshirish va ota commit bilan solishtirish"))
    sp.add_argument("sha", nargs="?", default="HEAD", help="commit (sukut: HEAD)")
    sp.add_argument("-r", "--repo", help="loyihada bir nechta git repo bo'lsa, qaysi biri")
    sp.add_argument("--again", action="store_true", help="hukmi bor bo'lsa ham qayta tekshirish")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("-q", "--quiet", action="store_true")
    sp.set_defaults(fn=cmd_commit)

    sp = with_cfg(sub.add_parser("watch", help="yangi commit'larni kuzatib, har birini tekshirish"))
    sp.add_argument("-r", "--repo", help="loyihada bir nechta git repo bo'lsa, qaysi biri")
    sp.add_argument("-q", "--quiet", action="store_true")
    sp.set_defaults(fn=cmd_watch)

    sp = with_cfg(sub.add_parser("commits", help="tekshirilgan commit'lar va hukmlari"))
    sp.add_argument("-r", "--repo", help="loyihada bir nechta git repo bo'lsa, qaysi biri")
    sp.add_argument("--last", type=int, default=20, help="nechta (sukut: 20)")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_commits)

    sp = with_cfg(sub.add_parser("verify", help="vazifani tekshirish: spec'dagi har AC uchun qabul ssenariysi + regressiya"))
    sp.add_argument("--spec-file", required=True, help="vazifa spec'i (docs/specs/NNNN-….md)")
    sp.add_argument("--scenarios", help="ssenariylar papkasi (sukut: ~/.config/sinovchi/projects/<loyiha>/scenarios/NNNN)")
    sp.add_argument("--no-regression", action="store_true", help="faqat qabul ssenariylari")
    sp.add_argument("--baseline")
    sp.add_argument("-q", "--quiet", action="store_true")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_verify)

    sp = with_cfg(sub.add_parser("scenario", help="qabul ssenariylari: init (qoralama) | check"))
    sp.add_argument("action", choices=["init", "check"])
    sp.add_argument("--spec-file")
    sp.add_argument("--dir")
    sp.add_argument("--type", choices=["http", "web"], default="http")
    sp.set_defaults(fn=cmd_scenario)

    sp = sub.add_parser("tools", help="yordamchi vositalar: install playwright | link gapiring")
    sp.add_argument("action", choices=["install", "link"])
    sp.add_argument("tool", choices=["playwright", "gapiring"])
    sp.add_argument("--model", help="gapiring: Gapiring v2 papkasi (runtime/ va large/)")
    sp.add_argument("--python", help="gapiring: runtime/requirements.txt o'rnatilgan Python")
    sp.add_argument("--voice", default="m1", help="gapiring: m1 yoki f1")
    sp.set_defaults(fn=cmd_tools)

    sp = with_cfg(sub.add_parser("report", help="run xulosasi"))
    sp.add_argument("run", nargs="?", default="latest")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--md", action="store_true", help="report.md ni chiqarish")
    sp.add_argument("--rebuild", action="store_true", help="hisobotni results.json dan qayta yaratish")
    sp.set_defaults(fn=cmd_report)

    sp = with_cfg(sub.add_parser("diff", help="ikki run'ni solishtirish (sukut: oxirgi ikkitasi)"))
    sp.add_argument("a", nargs="?")
    sp.add_argument("b", nargs="?")
    sp.set_defaults(fn=cmd_diff)

    sp = with_cfg(sub.add_parser("baseline", help="regressiya bazasini qadash"))
    sp.add_argument("action", choices=["show", "set", "clear"], nargs="?", default="show")
    sp.add_argument("run", nargs="?", default="latest")
    sp.set_defaults(fn=cmd_baseline)

    sp = with_cfg(sub.add_parser("standards", help="standartlar bo'yicha qamrov: OWASP, MASVS, WCAG, CWE Top 25, ISO 25010, RFC"))
    sp.add_argument("run", nargs="?", default="latest")
    sp.add_argument("--all", action="store_true", help="tekshirilmagan bandlarni ham sanab chiqish")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_standards)

    sp = with_cfg(sub.add_parser("dismiss", help="topilmani «xato emas» deb sababi bilan yopish (bo'sh — ro'yxat)"))
    sp.add_argument("finding", nargs="?", metavar="TOPILMA", help="to'liq nomi: \"qoida @ fayl:qator\"")
    sp.add_argument("--reason", help="nega xato emas (majburiy)")
    sp.add_argument("--undo", action="store_true", help="belgini olib tashlash")
    sp.add_argument("--run", default="latest", help="qaysi run (sukut: oxirgisi)")
    sp.add_argument("--kind", help="faqat shu tur")
    sp.add_argument("--repo", help="faqat shu repo")
    sp.set_defaults(fn=cmd_dismiss)

    sp = sub.add_parser("test", help="bir buyruqda: istalgan narsani aniqlash, tekshirish va hisobot")
    sp.add_argument("things", nargs="+", metavar="OBYEKT")
    sp.add_argument("--name", help="loyiha nomi")
    sp.add_argument("--as", dest="as_kind", help="turini aniq ko'rsatish")
    sp.add_argument("--ref", help="git branch yoki tag")
    sp.add_argument("--video", action="store_true", help="ovozli video xulosa ham tayyorlash")
    sp.set_defaults(fn=cmd_test)

    sp = with_cfg(sub.add_parser("map", help=".sinovchi xaritasi: tuzilish, o'zgarish va ta'siri (hech narsa yuritilmaydi)"))
    sp.add_argument("file", nargs="?", help="*.sinovchi fayli (bo'sh bo'lsa — loyiha, -p/-c)")
    sp.add_argument("--impact", metavar="FAYL", help="shu fayl o'zgarsa nimaga ta'sir qiladi")
    sp.add_argument("--export", metavar="FAYL", help="bitta *.sinovchi fayliga yozish (git ko'rmaydigan fayllarsiz)")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_map)

    sp = with_cfg(sub.add_parser("study", help="o'rganish va nimani test qilishni taklif qilish (hech narsa yuritilmaydi)"))
    sp.add_argument("things", nargs="*", metavar="OBYEKT", help="bo'sh bo'lsa — bor loyiha (-p/-c)")
    sp.add_argument("--name", help="loyiha nomi")
    sp.add_argument("--as", dest="as_kind", help="turini aniq ko'rsatish")
    sp.add_argument("--ref", help="git branch yoki tag")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_study)

    sp = with_cfg(sub.add_parser("video", help="run'ning ovozli video xulosasi (summary.mp4)"))
    sp.add_argument("run", nargs="?", default="latest")
    sp.add_argument("--lang", help="uz,ru,en dan (sukut: uchalasi)")
    sp.add_argument("--voice", help="o'zbekcha ovoz: m1 yoki f1")
    sp.add_argument("--no-voice", action="store_true", help="ovozsiz")
    sp.set_defaults(fn=cmd_video)

    sp = sub.add_parser("mcp", help="yordamchilar uchun MCP server (stdio); uni yordamchi o'zi ishga tushiradi")
    sp.set_defaults(fn=cmd_mcp)

    sp = sub.add_parser("connect", help="yordamchiga ulash buyruqlari: mashhurlari va lokal modellar")
    sp.add_argument("assistant", nargs="?", help="bittasi (nomi ro'yxatda)")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_connect)

    sp = with_cfg(sub.add_parser("brief", help="natijaning qisqa matni (kichik lokal model uchun)"))
    sp.add_argument("run", nargs="?", default="latest")
    sp.add_argument("--chars", type=int, default=8000, help="eng ko'p belgi (sukut 8000)")
    sp.add_argument("--skip", type=int, default=0, help="shuncha muammodan keyingisi")
    sp.set_defaults(fn=cmd_brief)

    sp = sub.add_parser("plugins", help="plaginlar: list | check [fayl …]")
    sp.add_argument("action", choices=["list", "check"], nargs="?", default="list")
    sp.add_argument("paths", nargs="*", help="check: tekshiriladigan tavsif fayl(lar)i")
    sp.add_argument("--json", action="store_true", help="list: JSON bilan")
    sp.set_defaults(fn=cmd_plugins)

    sp = with_cfg(sub.add_parser("runs", help="run'lar ro'yxati"))
    sp.set_defaults(fn=cmd_runs)

    sp = with_cfg(sub.add_parser("clean", help="eski run'larni o'chirish"))
    sp.add_argument("--keep", type=int)
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(fn=cmd_clean)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except (config.ConfigError, commits.CommitError) as e:
        return _err(str(e))
    except FileNotFoundError as e:
        return _err(str(e))
    except KeyboardInterrupt:
        return 130
