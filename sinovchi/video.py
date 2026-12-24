"""Ovozli video xulosa: natija → ovoz matni → slaydlar (Playwright chizadi) → Gapiring ovozi → summary.mp4.

Hammasi shu kompyuterda: tashqi servisga hech narsa yuborilmaydi. Matn results.json dagi niqoblangan qiymatlardan olinadi.
mp4 yig'ish hozircha faqat macOS'da (AVFoundation, swiftc). Gapiring ulanmagan bo'lsa — subtitrli ovozsiz video.
"""
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import wave
from base64 import b64encode
from pathlib import Path

from . import handoff, levels, paths, report, results, why
from .kinds import title
from .lang import LANGS, RAW, explain, join, kind_title, risk, tr, verdict
from .redact import redact

NATIVE = Path(__file__).parent / "native"
FPS, W, H = 30, 1920, 1080
IN_FRAMES = 14                       # slayd kirish animatsiyasi
PAUSE = 0.55                         # jumlalar orasi
IMG = (".png", ".jpg", ".jpeg")
VOICES = ("m1", "f1")


class VideoError(Exception):
    pass


# --- TTS sozlamasi ---

def tts_file() -> Path:
    return paths.config_dir() / "tts.toml"


def link(model: str, python: str | None = None, voice: str = "m1") -> Path:
    m = Path(model).expanduser().resolve()
    if not (m / "runtime" / "pocket_onnx.py").is_file() or not (m / "large").is_dir():
        raise VideoError(f"{m}: Gapiring v2 papkasi emas (runtime/pocket_onnx.py va large/ kerak)")
    if voice not in VOICES:
        raise VideoError(f"ovoz — {', '.join(VOICES)}")
    # venv python'i symlink — resolve() qilinsa venv yo'qoladi
    py = os.path.abspath(os.path.expanduser(python)) if python else sys.executable
    p = subprocess.run([py, "-c", "import numpy, soundfile, onnxruntime"], capture_output=True, text=True)
    if p.returncode != 0:
        raise VideoError(f"{py}: Gapiring kutubxonalari yo'q — {(p.stderr.strip().splitlines() or ['?'])[-1]}")
    # tokenizers 1.x da Tokenizer.encode yo'q: import o'tadi, sintez esa yiqiladi — shuning uchun imkoniyat tekshiriladi, versiya emas
    p = subprocess.run([py, "-c", "from tokenizers import Tokenizer; Tokenizer.encode"], capture_output=True, text=True)
    if p.returncode != 0:
        raise VideoError(f"{py}: tokenizers yo'q yoki mos emas — {(p.stderr.strip().splitlines() or ['?'])[-1]}. "
                         f"O'rnating: {py} -m pip install \"tokenizers<0.23\"")
    f = tts_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("# Ovoz sintezi (Gapiring v2, gapi.uz: kod MIT, model CC BY 4.0)\n"
                 + "".join(f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in
                           (("model", str(m)), ("python", py), ("voice", voice))), encoding="utf-8")
    return f


def tts_conf() -> dict | None:
    try:
        c = tomllib.loads(tts_file().read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    return c if c.get("model") and c.get("python") and Path(c["model"]).is_dir() else None


# --- ovoz matni ---

SPOKEN = {"src.inventory": "tarkib", "src.secrets": "sirlar", "src.formats": "formatlar", "sec.sast": "kod xavfsizligi", "sec.deps": "tashqi paketlar",
          "sec.infra": "server sozlamalari", "src.license": "litsenziyalar", "web.perf": "sahifa tezligi", "db.migration": "baza migratsiyalari",
          "test.mutation": "testlar sezgirligi", "test.coverage": "kod qamrovi", "test.flaky": "beqaror testlar",
          "sec.dast": "stend xavfsizligi", "be.unit": "backend testlari",
          "be.api": "API shartnomasi", "be.security": "API xavfsizligi", "be.static": "backend kod tahlili",
          "app.audit": "ilova auditi", "bin.audit": "binar fayl auditi", "image.audit": "konteyner obrazi auditi",
          "web.smoke": "veb sahifa", "web.unit": "veb testlari", "web.static": "veb kod tahlili",
          "mob.unit": "mobil testlar", "mob.widget": "vidjet testlari", "mob.static": "mobil kod tahlili", "acceptance": "qabul ssenariylari"}


def spoken(kind: str, lang: str = "uz") -> str:
    if lang == "uz":
        return SPOKEN.get(kind) or re.sub(r"[^\w' -]+", " ", title(kind)).strip()
    t = kind_title(kind, lang)
    return t if t.split()[0].isupper() else t[0].lower() + t[1:]


def _low(t: str) -> str:
    return t if t[:2].isupper() or t[1:2].isdigit() else t[0].lower() + t[1:]


def _refs(g: dict, n: int = 3) -> str:
    """Muammo qaysi band bo'yicha: « · CWE-798, A07:2025»."""
    refs = list(dict.fromkeys(r for i in g["items"] for r in i["refs"]))[:n]
    return " · " + ", ".join(refs) if refs else ""


KEEP = {"ios": "iOS", "macos": "macOS", "api": "API", "sdk": "SDK", "ui": "UI", "ai": "A" + "I", "tv": "TV"}


def brand(name: str) -> str:
    """Loyiha nomi ovoz uchun: bts-ios → BTS iOS. Unlisiz qisqa bo'lak — qisqartma, katta harf bilan harflab o'qiladi."""
    return " ".join(KEEP.get(x.lower()) or (x.upper() if len(x) <= 5 and not re.search(r"[aeiouy\d]", x, re.I) else x) for x in re.split(r"[-_ ]+", name) if x)


LETTER = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "ey bi si di i ef ji eych ay jey key el em en ou pi kyu ar es ti yu vi dabalyu eks vay zi".split()))


def _terms() -> dict:
    """Atama → talaffuz; foydalanuvchi fayli ustun."""
    out = {}
    for f in (NATIVE / "say.uz.tsv", paths.config_dir() / "say.uz.tsv"):
        if f.is_file():
            for line in f.read_text(encoding="utf-8").splitlines():
                term, sep, say = line.partition("\t")
                if sep and not line.startswith("#"):
                    out[term.strip()] = say.strip()
    return out


def voiced(say: str, lang: str = "uz") -> str:
    """Ovoz uchun matn. Fayl nomi so'zlarga bo'linadi; o'zbekcha ovozga atamaning inglizcha talaffuzi yoziladi (model uni yozilishidan topolmaydi)."""
    say = re.sub(r"\b([\w+-]+)\.(swift|kt|java|dart|py|tsx?|jsx?|go|rs|cs|xml|json|ya?ml|plist|png)\b", r"\1 \2", say)
    say = re.sub(r"\b\w*[a-z][A-Z]\w*\b", lambda m: m[0] if m[0] in KEEP.values() else re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", m[0]), say)
    say = re.sub(r"\bI (Pad|Phone)\b", r"i\1", re.sub(r"(?<!\w)\.(?=[a-z]{2,5}\b)", "", say))
    say = re.sub(r"(?<=\w)_(?=\w)|[«»“”]", lambda m: " " if m[0] == "_" else "", say)
    if lang != "uz":                                     # ruscha va inglizcha ovoz lotincha atamani o'zi o'qiydi
        return say
    terms = _terms()
    low = {k: v for k, v in terms.items() if k.islower()}
    if terms:
        rx = "|".join(re.escape(k) for k in sorted(terms, key=len, reverse=True))
        say = re.sub(rf"(?<!\w)(?:{rx})(?!\w)", lambda m: terms.get(m[0]) or low.get(m[0].lower()) or m[0], say, flags=re.I)
    return re.sub(r"\b[B-DF-HJ-NP-TV-XZ]{2,5}\b", lambda m: "-".join(LETTER[c] for c in m[0]), say)      # notanish unlisiz qisqartma — harflab


def _explained(data: dict, lang: str) -> list:
    """Raqamlar tushuntirib: test darajalari → qoida tekshiruvlari → standartlar."""
    out, rows, rules, stds = [], levels.tests(data), levels.checks(data), levels.used(data)
    ran = [r for r in rows if r["ran"]]
    if ran:
        say = [tr("say.tests", lang)]
        for r in ran:
            name = tr(f"lv.{r['id']}", lang)
            say.append((tr("say.level", lang, name=name, what=tr(f"lw.{r['id']}", lang), all=r["all"], ok=r["passed"])
                        + (tr("say.bad", lang, n=r["failed"]) if r["failed"] else "") + (tr("say.skip", lang, n=r["skipped"]) if r["skipped"] else "")
                        + (tr("say.broken", lang, list=join(r["broken"], lang)) if r["broken"] else "")
                        if r["all"] else tr("say.level.no", lang, name=name) + (": " + join(r["broken"], lang) if r["broken"] else "")) + ".")
        out.append({"kind": "tests", "rows": ran, "say": " ".join(say)})
        off = [r["id"] for r in rows if not r["ran"]]
        if off:
            out.append({"kind": "off", "rows": off, "say": tr("say.off", lang, list=join([_low(tr(f"lv.{x}", lang)) for x in off], lang)) + " "
                        + tr("say.off.risk", lang, list=join([tr(f"off.{x}", lang) for x in off], lang))})
    if rules:
        hit = [spoken(r["kind"], lang) for r in rules if r["bad"] or r["warn"]]
        say = tr("say.checks", lang, n=len(rules)) + (tr("say.checks.bad", lang, list=join(hit[:4], lang)) if hit else
                                                      "." if any(r["broken"] for r in rules) else tr("say.checks.ok", lang))
        out.append({"kind": "checks", "rows": rules[:10], "say": say + ("" if stds else " " + tr("say.std.none", lang))})
    if stds:
        names = [x["name"].split(" (")[0] for x in stds]             # ovozda har biri alohida gap: ro'yxatda qisqartmalar qo'shilib ketadi
        out.append({"kind": "standards", "rows": stds, "say": tr("say.std", lang, list=join(names, lang)),
                    "voice": tr("say.std", lang, list=". ".join(names)).replace(": ", ". ", 1)})
    return out


def script(data: dict, lang: str = "uz") -> list:
    """Slaydlar: [{kind, say, …}]. Faqat haqiqiy natijadan, taxminsiz."""
    level = report.verdict(data)[0]
    text = verdict(level, lang)
    suites = [x for x in data["suites"] if x["kind"] != "regression"]
    bad, warns, broken = handoff.groups(data, report.BAD), handoff.groups(data, ("skipped",)), handoff.broken(data)
    nwarn = sum(len(g["items"]) for g in warns)
    soft = level == "yes" and nwarn
    head = tr("head.warn", lang, n=nwarn) if soft else tr(f"head.{level}", lang)
    out = [{"kind": "title", "level": level, "name": data["project"], "text": text, "run": data["run_id"],
            "say": tr("checked", lang, name=brand(data["project"])) + " " + head}]
    out += _explained(data, lang)
    for x in broken[:2]:
        head, todo, text_ = handoff.off_text(x, lang)
        reason = why.cause(handoff.clean(x.get("message")), lang)
        gone = "" if x["cases"] else risk("build", lang)
        say = [tr("broken", lang, title=head, module=x["repo"] if x["repo"] != "_all" else data["project"], kind=spoken(x["kind"], lang)),
               tr("d.cause", lang, x=reason) if reason else tr("d.raw", lang), gone]
        out.append({"kind": "problem", "tag": kind_title(x["kind"], lang), "name": head, "level": "error", "risk": gone, "say": " ".join(filter(None, say)),
                    "facts": [("l.module", x["repo"] if x["repo"] != "_all" else ""), ("l.cause", reason)], "msg": handoff.clean(x["cmd"]) + "\n" + text_})
    for n, g in enumerate(bad[:3], 1):
        title_, todo = explain(g["topic"], lang)
        i, count = g["items"][0], len(g["items"])
        d = why.detail(i, g["topic"], lang)
        if g["topic"] in RAW and i["message"]:
            msg = i["message"]
        else:
            msg = ""
        if count > 1:
            msg = "\n".join(filter(None, [msg, *(x["where"] + (f" ({c})" if (c := why.cause(x["message"], lang)) else "") for x in g["items"][1:6]), f"+{count - 6}" if count > 6 else ""]))
        at = f"{d['file']}:{d['line']}" if d["line"] else d["file"]
        say = [tr("problem", lang, i=n, title=title_), tr("d.module", lang, x=d["module"]) if d["module"] else "", tr("d.test", lang, x=d["test"]) if d["test"] else "",
               tr("d.place", lang, file=d["file"], line=d["line"]) if d["line"] else tr("d.file", lang, file=d["file"]) if d["file"] else "",
               tr("d.cause", lang, x=d["cause"]) if d["cause"] else tr("d.raw", lang) if g["topic"] in RAW and i["message"] else "",
               tr("d.more", lang, n=count - 1) if count > 1 else "", handoff.danger(g, lang), tr("problem.todo", lang, todo=todo)]
        out.append({"kind": "problem", "tag": join([kind_title(k, lang) for k in g["kinds"][:2]], lang) + f" · {count}" + _refs(g), "name": title_, "msg": msg, "level": "failed",
                    "risk": handoff.danger(g, lang), "say": " ".join(filter(None, say)),
                    "facts": [("l.module", d["module"]), ("l.test", d["test"]), ("l.place", at or ("" if d["test"] else i["where"])), ("l.cause", d["cause"])]})
    if len(bad) > 3:
        out[-1]["say"] += " " + tr("more", lang, n=len(bad) - 3)
    if warns:
        items = [(f"{explain(g['topic'], lang)[0]} · {len(g['items'])}{_refs(g, 1)}", tr("l.eg", lang, x=g["items"][0]["where"].rsplit("/", 1)[-1]) + ". " + handoff.danger(g, lang)) for g in warns]
        out.append({"kind": "list", "head": tr("l.warn", lang), "items": items[:5],
                    "more": tr("l.more", lang, n=len(items) - 5) if len(items) > 5 else "", "say": tr("warn", lang, n=nwarn) + " " + tr("warn.top", lang, x=_low(explain(warns[0]["topic"], lang)[0]), n=len(warns[0]["items"]),
                                                                                  file=warns[0]["items"][0]["where"].rsplit("/", 1)[-1].split(":")[0])})
    shots = [m for x in suites for c in x["cases"] for m in c.get("media", []) if m.lower().endswith(IMG)]
    shots = list(dict.fromkeys(shots))[:3]
    if shots:
        out.append({"kind": "shots", "shots": shots, "say": tr("shots", lang)})
    reg = data.get("regression") or {}
    if reg.get("baseline"):
        nf, fx, nt = len(reg.get("new_failures") or []), len(reg.get("fixed") or []), reg.get("new_tests", 0)
        say = (tr("reg.new", lang, n=nf) if nf else tr("reg.none", lang)) + (tr("reg.fixed", lang, n=fx) if fx else "") + (
            tr("reg.tests", lang, n=nt) if nt else "") + "."
        out.append({"kind": "regression", "nf": nf, "fx": fx, "nt": nt, "base": reg["baseline"], "say": say})
    out.append({"kind": "end", "level": level, "text": text, "say": tr("end.warn" if soft else f"end.{level}", lang)})
    return out


# --- slaydlar ---

COLOR = {"yes": "#3fb950", "conditional": "#d29922", "no": "#f85149", "passed": "#3fb950", "failed": "#f85149", "error": "#f85149",
         "flaky": "#d29922", "skipped": "#d29922", "not_applicable": "#8b949e"}
MARK = {"yes": "✓", "conditional": "!", "no": "✕", "passed": "✓", "failed": "✕", "error": "!", "flaky": "~", "skipped": "!",
        "not_applicable": "–"}
CSS = """
*{box-sizing:border-box;margin:0}body{width:1920px;height:1080px;overflow:hidden;background:#0d1117;color:#e6edf3;
font-family:-apple-system,system-ui,'Segoe UI',Roboto,sans-serif}
.slide{position:absolute;inset:0;padding:90px 120px 230px;display:none;flex-direction:column;justify-content:center;gap:36px}
.a{opacity:0}h1{font-size:104px;line-height:1.1;letter-spacing:-2px;overflow-wrap:anywhere}h2{font-size:60px}.m{color:#8b949e;font-size:40px}
.big{width:190px;height:190px;border-radius:50%;display:grid;place-items:center;font-size:120px;font-weight:800;color:#0d1117}
.nums{display:flex;gap:36px}.num{flex:1;background:#161b22;border-radius:28px;padding:44px 40px}.num b{display:block;font-size:130px;
line-height:1;font-variant-numeric:tabular-nums}.num span{font-size:38px;color:#8b949e}
.rows{display:grid;grid-template-columns:1fr 1fr;gap:20px 48px}.row{display:flex;gap:24px;align-items:center;font-size:42px}
.dot{flex:none;width:58px;height:58px;border-radius:50%;display:grid;place-items:center;font-size:36px;font-weight:800;color:#0d1117}
.risk{font-size:38px;line-height:1.35}.risk b{color:#d29922}.risk b.k{color:#58a6ff}.row i,.l i,li i{display:block;font-style:normal;font-size:30px;color:#8b949e;margin-top:4px}u{text-decoration:none}
.lv{display:flex;flex-direction:column;gap:18px}.l{display:flex;gap:28px;align-items:center;background:#161b22;border-radius:22px;padding:20px 32px}
.l>div:nth-child(2){flex:1}.l b{font-size:42px}.l>span{font-size:36px;text-align:right;line-height:1.3}.s{font-size:32px;color:#8b949e}
.name{font-size:56px;font-weight:700;line-height:1.2;overflow-wrap:anywhere}
pre{background:#161b22;border-radius:22px;padding:36px;font:32px/1.45 ui-monospace,Menlo,monospace;white-space:pre-wrap;overflow-wrap:anywhere;
max-height:250px;overflow:hidden}li{font-size:40px;margin:14px 0;overflow-wrap:anywhere;list-style:none}
.shots{display:flex;gap:40px;justify-content:center;align-items:center}.shots img{max-height:640px;max-width:1100px;border-radius:18px}
#sub{position:absolute;left:0;right:0;bottom:0;min-height:190px;padding:34px 160px 46px;background:#010409;display:grid;place-items:center;
text-align:center;font-size:44px;line-height:1.35}#bar{position:absolute;left:0;bottom:0;height:8px;background:#58a6ff}
"""
JS = r"""
window.show = (i, p, total) => {
  document.querySelectorAll('.slide').forEach((s, k) => {
    s.style.display = k === i ? 'flex' : 'none';
    if (k !== i) return;
    const els = s.querySelectorAll('.a'), step = 0.5 / Math.max(1, els.length - 1);
    els.forEach((e, n) => {
      const x = Math.min(1, Math.max(0, (p - (els.length > 1 ? n * step : 0)) / 0.5)), q = 1 - Math.pow(1 - x, 3);
      e.style.opacity = q; e.style.transform = `translateY(${(1 - q) * 30}px)`;
    });
  });
  const sub = document.getElementById('sub'), say = window.subs[i];
  sub.textContent = say; sub.style.fontSize = say.length > 330 ? '29px' : say.length > 210 ? '34px' : '';
  document.getElementById('bar').style.width = total * 100 + '%';
};
"""


def _e(s) -> str:
    return html.escape(redact(str(s or "")), quote=True)


def _dot(st, big=False) -> str:
    return f"<div class=\"{'big' if big else 'dot'} a\" style=\"background:{COLOR.get(st, '#8b949e')}\">{MARK.get(st, '–')}</div>"


def slide_html(sl: dict, run_dir: Path, lang: str = "uz") -> str:
    def t(key, **kw):
        return _e(tr(key, lang, **kw))

    k = sl["kind"]
    if k == "title":
        b = f"{_dot(sl['level'], True)}<h1 class=a>{_e(sl['name'])}</h1><div class='m a'>{_e(sl['text'])}</div><div class='m a'>{_e(sl['run'])}</div>"
    elif k == "tests":
        b = f"<h2 class=a>{t('l.tests')}</h2><div class=lv>"
        for r in sl["rows"]:
            st = "failed" if r["failed"] or r["broken"] else "passed" if r["passed"] else "skipped"
            v = [f"<u style='color:{COLOR['passed']}'>{t('lv.ok', ok=r['passed'], all=r['all'])}</u>"] if r["all"] else []
            v += [f"<u style='color:{COLOR[c]}'>{t(f'lv.{x}', **({'list': ', '.join(r[y])} if x == 'broken' else {'n': r[y]}))}</u>"
                  for x, y, c in (("bad", "failed", "failed"), ("skip", "skipped", "skipped"), ("broken", "broken", "failed")) if r[y]]
            b += (f"<div class='l a'>{_dot(st).replace(' a', '', 1)}<div><b>{t('lv.' + r['id'])}</b><i>{t('lw.' + r['id'])}</i></div>"
                  f"<span>{'<br>'.join(v) or t('lv.off')}</span></div>")
        b += f"</div><div class='s a'>{t('l.tests.by')}</div>"
    elif k == "off":
        b = f"<h2 class=a>{t('l.off')}</h2><div class=lv>" + "".join(
            f"<div class='l a'>{_dot('not_applicable').replace(' a', '', 1)}<div><b>{t('lv.' + x)}</b><i>{t('lw.' + x)}</i>"
            f"<i style='color:{COLOR['skipped']}'>{t('l.off.risk', what=tr('off.' + x, lang))}</i></div></div>" for x in sl["rows"]) + "</div>"
    elif k == "checks":
        b = f"<h2 class=a>{t('l.checks')}</h2><div class=rows>"
        for r in sl["rows"]:
            n, st = r["bad"] + r["warn"], "error" if r["broken"] else "failed" if r["bad"] else "skipped" if r["warn"] else "passed"
            v = t("lv.off") if r["broken"] else t("l.found", n=n) if n else t("l.clean")
            by = " · " + t("l.by", list=", ".join(r["by"])) if r["by"] else ""
            b += f"<div class='row a'>{_dot(st).replace(' a', '', 1)}<div>{_e(kind_title(r['kind'], lang))}<i><u style='color:{COLOR[st]}'>{v}</u>{by}</i></div></div>"
        b += "</div>"
    elif k == "standards":
        b = f"<h2 class=a>{t('p.std')}</h2><div class=lv>" + "".join(
            f"<div class='l a'>{_dot('skipped' if r['found'] else 'passed').replace(' a', '', 1)}<div><b>{_e(r['name'])}</b><i>{_e(r['version'])}</i></div>"
            f"<span>{t('l.std', seen=r['seen'], all=r['all'])}<br><u style='color:{COLOR['skipped' if r['found'] else 'passed']}'>"
            f"{t('l.std.bad', n=r['found']) if r['found'] else t('l.clean')}</u></span></div>" for r in sl["rows"]) + "</div>"
    elif k == "problem":
        lines = [x for x in (sl["msg"] or "").splitlines() if x.strip()]
        if lines and lines[0].startswith("Traceback"):
            lines = lines[-6:]                           # xato matni oxirida
        b = (f"<div class='m a'>{_e(sl['tag'])}</div><div class='name a' style='color:{COLOR['failed']}'>{_e(sl['name'][:160])}</div>"
             + "".join(f"<div class='risk a'><b class=k>{t(key)}:</b> {_e(v[:170])}</div>" for key, v in sl.get("facts", []) if v)
             + (f"<div class='risk a'><b>{t('risk')}:</b> {_e(sl['risk'])}</div>" if sl.get("risk") else "")
             + (f"<pre class=a>{_e(chr(10).join(lines[:9])[:620])}</pre>" if lines else ""))
    elif k == "list":
        b = f"<h2 class=a>{_e(sl['head'])}</h2><ul style='padding:0'>" + "".join(
            f"<li class=a><span style='color:{COLOR['skipped']}'>●</span> {_e(x if len(x) <= 92 else x[:91] + "…")}<i>{_e(r)}</i></li>" for x, r in sl["items"]) + "</ul>" + (
            f"<div class='m a'>{_e(sl['more'])}</div>" if sl["more"] else "")
    elif k == "shots":
        b = "<div class=shots>"
        for m in sl["shots"]:
            f = (run_dir / m).resolve()
            if f.is_file() and f.is_relative_to(run_dir.resolve()):
                mime = "png" if f.suffix.lower() == ".png" else "jpeg"
                b += f"<img class=a src=\"data:image/{mime};base64,{b64encode(f.read_bytes()).decode()}\">"
        b += "</div>"
    elif k == "regression":
        cells = [(t("l.newbad"), sl["nf"], COLOR["failed"] if sl["nf"] else COLOR["passed"]), (t("l.fixed"), sl["fx"], "#e6edf3"),
                 (t("l.newtests"), sl["nt"], "#e6edf3")]
        b = f"<h2 class=a>{t('l.prev')}</h2><div class=nums>" + "".join(
            f"<div class='num a'><b style='color:{c}'>{v}</b><span>{n}</span></div>" for n, v, c in cells) + (
            f"</div><div class='m a'>{t('l.base', x=sl['base'])}</div>")
    else:
        b = f"{_dot(sl['level'], True)}<h1 class=a style='font-size:76px'>{_e(sl['text'])}</h1><div class='m a'>{t('l.full')}</div>"
    return f"<section class=slide>{b}</section>"


def page(slides: list, run_dir: Path, lang: str = "uz") -> str:
    subs = json.dumps([s["say"] for s in slides], ensure_ascii=False).replace("<", "\\u003c")
    return (f"<!doctype html><html lang={lang}><meta charset=utf-8><style>{CSS}</style><body>"
            + "".join(slide_html(s, run_dir, lang) for s in slides)
            + f"<div id=sub></div><div id=bar></div><script>window.subs={subs};{JS}</script></body></html>")


RENDER_JS = r"""
const fs = require('fs');
const spec = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const { chromium } = require(spec.module);
(async () => {
  const b = await chromium.launch();
  const page = await b.newPage({ viewport: { width: spec.w, height: spec.h } });
  await page.goto('file://' + spec.page);
  await page.waitForLoadState('load');
  for (const f of spec.frames) {
    await page.evaluate(([i, p, t]) => window.show(i, p, t), [f.slide, f.p, f.total]);
    await page.screenshot({ path: f.png });
  }
  await b.close();
})().catch((e) => { process.stderr.write(String(e && e.message || e)); process.exit(1); });
"""


def _run(cmd, what, **kw):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, **kw)
    except subprocess.TimeoutExpired:
        raise VideoError(f"{what}: vaqt tugadi") from None
    if p.returncode != 0:
        text = p.stderr.strip() or p.stdout.strip()
        if "Executable doesn't exist" in text:
            from .drivers.accept import browser_trouble
            raise VideoError(f"{what}: {browser_trouble(text)}")
        raise VideoError(f"{what}: {text[-400:]}")
    return p


def encoder() -> Path:
    src = NATIVE / "encode.swift"
    tag = hashlib.sha256(src.read_bytes()).hexdigest()[:12]
    out = paths.data_dir() / "tools" / "bin" / f"encode-{tag}"
    if not out.is_file():
        if sys.platform != "darwin" or not shutil.which("swiftc"):
            raise VideoError("mp4 yig'ish faqat macOS'da, Xcode vositalari (swiftc) bilan ishlaydi")
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(f".{os.getpid()}")
        _run(["swiftc", "-O", str(src), "-o", str(tmp)], "encoder yig'ilmadi", timeout=300)
        tmp.replace(out)
    return out


SYSTEM_VOICE = {"ru": ("Milena", "ru_RU"), "en": ("Samantha", "en_US")}


def system_voice(lang: str) -> str | None:
    """macOS ovozi (say): tts.toml dagi voice_ru / voice_en, bo'lmasa sukutdagisi — o'rnatilgan bo'lsa."""
    if not shutil.which("say"):
        return None
    try:
        conf = tomllib.loads(tts_file().read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        conf = {}
    want, locale = conf.get(f"voice_{lang}") or SYSTEM_VOICE[lang][0], SYSTEM_VOICE[lang][1]
    have = [x for x in subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout.splitlines() if x.strip()]
    if any(x.startswith(want) for x in have):
        return want
    return next((re.split(r"\s{2,}|\s+[a-z]{2}_[A-Z]{2}", x)[0] for x in have if locale in x), None)


def _voice(slides, tmp: Path, conf: dict, voice: str, lang: str = "uz") -> list:
    """Har jumlaga WAV; uzunliklari (sekund)."""
    jobs = [{"text": voiced(s.get("voice") or s["say"], lang), "wav": str(tmp / f"v{i:02d}.wav")} for i, s in enumerate(slides)]
    if lang == "uz":
        _run([conf["python"], "-s", str(NATIVE / "synth.py"), conf["model"], voice], "ovoz sintezi",
             input=json.dumps(jobs, ensure_ascii=False), timeout=900)
    else:
        for j in jobs:
            _run(["say", "-v", voice, "-o", j["wav"], "--file-format=WAVE", "--data-format=LEI16@24000", "-f", "-"], "ovoz sintezi",
                 input=j["text"], timeout=120)
    out = []
    for j in jobs:
        with wave.open(j["wav"]) as w:
            out.append(w.getnframes() / w.getframerate())
    return out


def _mix(slides, starts, total, tmp: Path) -> Path:
    out = tmp / "all.wav"
    with wave.open(str(tmp / "v00.wav")) as w:
        rate = w.getframerate()
    buf = bytearray(int(total * rate) * 2)
    for i, st in enumerate(starts):
        with wave.open(str(tmp / f"v{i:02d}.wav")) as w:
            pcm = w.readframes(w.getnframes())
        o = int(st * rate) * 2
        pcm = pcm[:max(0, len(buf) - o)]
        buf[o:o + len(pcm)] = pcm
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(buf))
    return out


def file_name(lang: str) -> str:
    return "summary.mp4" if lang == "uz" else f"summary.{lang}.mp4"


def make_all(run_dir: Path, langs=LANGS, voice=None, silent=False, progress=None) -> tuple:
    """Bir nechta tilda parallel: ([mp4], ogohlantirishlar). Hammasi yiqilsa — VideoError."""
    from concurrent.futures import ThreadPoolExecutor
    encoder()                                            # bir marta yig'iladi
    out, notes = [], []

    def one(lang):
        try:
            return make(run_dir, voice, silent, (lambda m: progress(f"[{lang}] {m}")) if progress else None, lang)
        except VideoError as e:
            return None, [f"{lang}: video tayyorlanmadi — {e}"]
    with ThreadPoolExecutor(max_workers=3) as ex:
        for f, n in ex.map(one, langs):
            notes += n
            out += [f] if f else []
    if not out:
        raise VideoError("; ".join(notes))
    report.write(results.read(run_dir / "results.json"), run_dir)      # report.html ga videolar qo'shiladi
    return out, notes


def make(run_dir: Path, voice=None, silent=False, progress=None, lang: str = "uz") -> tuple:
    """(mp4 yo'li, ogohlantirishlar)."""
    from .drivers.accept import browser_env, playwright_module
    say = progress or (lambda m: None)
    data = results.read(run_dir / "results.json")
    node, module = shutil.which("node"), playwright_module()
    if not node or not module:
        raise VideoError("Playwright kerak — `sinovchi tools install playwright`")
    enc = encoder()
    slides, notes = script(data, lang), []
    conf, v = None, ""
    if lang == "uz":
        conf = None if silent else tts_conf()
        v = voice or (conf or {}).get("voice", "m1")
        if v not in VOICES:
            raise VideoError(f"ovoz — {', '.join(VOICES)}")
        if not silent and conf is None:
            notes.append("ovoz yo'q: Gapiring ulanmagan — `sinovchi tools link gapiring --model <papka> --python <python>`")
    elif not silent:
        v = system_voice(lang)
        conf = {"system": True} if v else None
        if not v:
            notes.append(f"{lang}: ovoz yo'q — macOS sozlamalarida shu til ovozini yuklang")
    with tempfile.TemporaryDirectory(prefix="sinovchi-video-") as t:
        tmp = Path(t)
        lens = None
        if conf:
            say(f"→ ovoz ({len(slides)} jumla)")
            try:
                lens = _voice(slides, tmp, conf, v, lang)
            except (VideoError, OSError) as e:
                notes.append(f"ovoz tayyorlanmadi, video ovozsiz: {e}")
        read = lens or [max(3.0, len(s["say"]) / 14) for s in slides]     # ovozsiz: o'qib ulgurish vaqti
        starts, at = [], 0.0
        for i, n in enumerate(read):
            starts.append(at + 0.35)
            hold = {"problem": 2.0, "list": 5.0, "shots": 1.5, "checks": 2.0, "off": 1.0, "standards": 1.5}.get(slides[i]["kind"], 0.0)   # ekrandagi matnni o'qishga
            at += 0.35 + n + PAUSE + hold
        total = at + 0.6
        begins = [s - 0.35 for s in starts]
        frames = []
        for i, b in enumerate(begins):
            for f in range(IN_FRAMES + 1):
                tt = b + f / FPS
                frames.append({"slide": i, "p": f / IN_FRAMES, "total": tt / total, "t": round(tt, 4),
                               "png": str(tmp / f"f{i:02d}-{f:02d}.png")})
        say(f"→ kadrlar ({len(frames)})")
        (tmp / "page.html").write_text(page(slides, run_dir, lang), encoding="utf-8")
        (tmp / "render.js").write_text(RENDER_JS, encoding="utf-8")
        (tmp / "spec.json").write_text(json.dumps({"module": module, "w": W, "h": H, "page": str(tmp / "page.html"),
                                                   "frames": frames}), encoding="utf-8")
        _run([node, str(tmp / "render.js"), str(tmp / "spec.json")], "slaydlar chizilmadi", timeout=600, cwd=tmp, env=browser_env(module))
        wav = _mix(slides, starts, total, tmp) if lens else None
        say("→ mp4")
        (tmp / "timeline.json").write_text(json.dumps({"fps": FPS, "duration": total, "width": W, "height": H,
                                                       "wav": str(wav) if wav else None,
                                                       "frames": [{"png": f["png"], "t": f["t"]} for f in frames]}), encoding="utf-8")
        _run([str(enc), str(tmp / "timeline.json"), str(tmp / "out.mp4")], "mp4 yig'ilmadi", timeout=600)
        out = run_dir / file_name(lang)
        shutil.move(tmp / "out.mp4", out)
    return out, notes
