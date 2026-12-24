"""QA hisoboti: report.md va o'zi yetarli report.html (inline CSS, JS'siz, faqat nisbiy havolalar).

Xulosa qoida asosida, odamning yakuniy qarori o'rnini bosmaydi: «Qo'lda QA» doim ko'rib chiqishni kutadi.
"""
import html
from pathlib import Path

from .kinds import title

# loyihada bunday fayl bo'lmasa tekshiradigan narsa ham yo'q: xulosa «qamrov to'liq emas» bo'lmaydi
IF_PRESENT = {"sec.infra", "src.license", "db.migration"}
ICON = {"passed": "✅", "failed": "❌", "error": "⚠️", "skipped": "⏭", "flaky": "🔁", "not_applicable": "—"}
WORD = {"passed": "o'tdi", "failed": "yiqildi", "error": "xato", "skipped": "o'tkazildi", "flaky": "beqaror",
        "not_applicable": "taalluqli emas"}
BAD = ("failed", "error")


def verdict(data: dict) -> tuple:
    """(darajasi: yes|conditional|no, matn, sabablar)."""
    suites = data["suites"]
    reasons = []
    bad = [s for s in suites if s["status"] in BAD]
    sec = [c for s in suites if s["kind"] == "be.security" for c in s["cases"] if c["status"] in BAD]
    if sec:
        reasons.append(f"xavfsizlik topilmalari: {len(sec)} ta")
    for s in bad:
        n = sum(1 for c in s["cases"] if c["status"] in BAD)
        reasons.append(f"{title(s['kind'])} ({s['repo']}): {WORD[s['status']]}" + (f", {n} ta" if n else "")
                       + (f" — {s['message']}" if s["status"] == "error" and s.get("message") else ""))
    if bad:
        return "no", "Yo'q — chiqarishdan oldin tuzatish kerak", reasons
    cond = []
    flaky = [c for s in suites for c in s["cases"] if c["status"] == "flaky"]
    if flaky:
        cond.append(f"beqaror testlar: {len(flaky)} ta")
    na = [s for s in suites if s["status"] in ("not_applicable", "skipped") and s["kind"] != "regression"
          and not (s["status"] == "not_applicable" and s["kind"] in IF_PRESENT)]
    if na:
        cond.append("bajarilmagan turlar: " + ", ".join(f"{title(s['kind'])} ({s['repo']})" for s in na))
    stopped = (data.get("regression") or {}).get("stopped") or []
    if stopped:
        cond.append(f"oldin yurgan, bu safar yurmagan testlar: {len(stopped)} ta — " + ", ".join(stopped[:3]) + (" …" if len(stopped) > 3 else ""))
    part = [s for s in suites if s.get("message", "").startswith("qisman:")]
    if part:
        cond.append("faqat o'zgarishga bog'liq testlar yurdi: " + ", ".join(f"{title(s['kind'])} ({s['repo']})" for s in part))
    if data.get("gaps"):
        cond.append("qamrovsiz turlar: " + ", ".join(title(k) for k in data["gaps"]))
    if cond:
        return "conditional", "Shartli — avtomatik tekshiruvlar o'tdi, lekin qamrov to'liq emas", cond
    return "yes", "Ha — avtomatik tekshiruvlar to'liq o'tdi", []


def _counts(s):
    n = len(s["cases"])
    ok = sum(1 for c in s["cases"] if c["status"] in ("passed", "flaky"))
    return ok, n


def _first(msg, n=200):
    return (msg or "").strip().splitlines()[0][:n] if msg else ""


def risks(data: dict) -> list:
    out = []
    for s in data["suites"]:
        if s["kind"] == "be.security":
            for c in s["cases"]:
                if c["status"] in BAD:
                    out.append(f"🔒 {c['name']}: {_first(c.get('message'))}")
    for s in data["suites"]:
        for c in s["cases"]:
            if c["status"] == "flaky":
                out.append(f"🔁 {title(s['kind'])} · {c['name']} — beqaror")
        if s.get("repo_changes"):
            out.append(f"🧹 {title(s['kind'])} ({s['repo']}): repo'da iz qoldi — {', '.join(s['repo_changes'][:5])}")
        if s["status"] == "error" and s.get("message"):
            out.append(f"⚠️ {title(s['kind'])} ({s['repo']}) bajarilmadi: {_first(s['message'])}")
    for k in data.get("gaps", []):
        out.append(f"🕳 {title(k)} — sozlanmagan (stack bo'yicha kutilgan)")
    return out


def markdown(data: dict) -> str:
    level, text, reasons = verdict(data)
    s = data["summary"]
    L = [f"# QA hisoboti — {data['project']}", "",
         f"Yugurish: `{data['run_id']}` · {data['started']} · {data['duration']:.1f} s", "",
         f"## Chiqarish mumkinmi: {text}"]
    L += [f"- {r}" for r in reasons]
    L += ["- Qo'lda QA: ⏳ ko'rib chiqish kerak (hisobotni ko'rib, boshqaruvchi tasdiqlaydi)", "",
          f"Testlar: {s['cases']} · ✅ {s['passed']} · ❌ {s['failed']} · ⚠️ {s['error']} · ⏭ {s['skipped']} · 🔁 {s['flaky']}"
          + (f" · xato emas: {s['dismissed']}" if s.get("dismissed") else ""),
          "", "## Turlar", "", "| Tur | Repo | Natija | O'tdi | Izoh |", "|---|---|---|---|---|"]
    for su in data["suites"]:
        ok, n = _counts(su)
        msg = _first(su.get("message"), 160).replace("|", "¦")
        L.append(f"| {title(su['kind'])} | {su['repo']} | {ICON[su['status']]} {WORD[su['status']]} | {ok}/{n} | {msg} |")
    reg = data.get("regression") or {}
    L += ["", "## Regressiya"]
    if not reg.get("baseline"):
        L.append("Baza yo'q — birinchi yugurish.")
    else:
        L.append(f"Baza: `{reg['baseline']}`{' (qadalgan)' if reg.get('pinned') else ''}")
        for key, head in (("new_failures", "Yangi yiqilganlar"), ("fixed", "Tuzalganlar"),
                          ("still_failing", "Hali yiqilganlar"), ("flaky", "Beqarorlar"), ("stopped", "Endi yurmaganlar")):
            items = reg.get(key) or []
            L.append(f"- {head}: {len(items)}")
            L += [f"  - {x}" for x in items[:30]]
        L.append(f"- Yangi testlar: {reg.get('new_tests', 0)}, yo'qolgan: {reg.get('removed_tests', 0)}")
    off = [(c["name"], c["dismissed"]) for su in data["suites"] for c in su["cases"] if c.get("dismissed")]
    if off:
        L += ["", f"## Xato emas deb belgilangan: {len(off)}"] + [f"- {n} — {why}" for n, why in off[:50]]
    rk = risks(data)
    L += ["", "## Xavfli joylar"] + ([f"- {r}" for r in rk] if rk else ["- topilmadi"])
    L += ["", "## Yiqilgan testlar"]
    any_bad = False
    for su in data["suites"]:
        if su["kind"] == "regression":
            continue
        bad = [c for c in su["cases"] if c["status"] in BAD]
        if not bad:
            continue
        any_bad = True
        L += ["", f"### {title(su['kind'])} — {su['repo']}"]
        for c in bad[:50]:
            where = f"{c['classname']} › " if c.get("classname") else ""
            L.append(f"- **{where}{c['name']}** — {WORD[c['status']]}")
            if c.get("message"):
                L += ["  ```", *("  " + x for x in c["message"].splitlines()[:12]), "  ```"]
            for m in c.get("media", []):
                img = m.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp"))
                L.append(f"  ![{Path(m).name}]({m})" if img else f"  [{Path(m).name}]({m})")
        if len(bad) > 50:
            L.append(f"- … yana {len(bad) - 50} ta")
        if su.get("log"):
            L.append(f"\nLog: [{su['log']}]({su['log']})")
    if not any_bad:
        L.append("Yo'q.")
    return "\n".join(L) + "\n"


CSS = """
:root{--bg:#fff;--fg:#1d2228;--muted:#5b6670;--line:#e3e7eb;--card:#f6f8fa;--ok:#1a7f37;--bad:#cf222e;--warn:#9a6700}
@media (prefers-color-scheme:dark){:root{--bg:#0d1117;--fg:#e6edf3;--muted:#8b949e;--line:#30363d;--card:#161b22;--ok:#3fb950;--bad:#f85149;--warn:#d29922}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 -apple-system,system-ui,Segoe UI,Roboto,sans-serif}
main{max-width:1040px;margin:0 auto;padding:24px 16px 64px}h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:32px 0 8px}
.muted{color:var(--muted)}.verdict{border:1px solid var(--line);border-left:6px solid var(--warn);background:var(--card);padding:12px 16px;border-radius:8px;margin:16px 0}
.verdict.yes{border-left-color:var(--ok)}.verdict.no{border-left-color:var(--bad)}.verdict b{font-size:17px}
.stats{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}.stat{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:6px 12px}
.tbl{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:14px}th,td{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left;vertical-align:top}
th{color:var(--muted);font-weight:600}td.st{white-space:nowrap}.failed,.error{color:var(--bad)}.passed{color:var(--ok)}.flaky,.skipped{color:var(--warn)}
details{border:1px solid var(--line);border-radius:8px;margin:6px 0;background:var(--card)}summary{cursor:pointer;padding:8px 12px}
pre{margin:0;padding:8px 12px;overflow-x:auto;white-space:pre-wrap;word-break:break-word;font-size:13px;border-top:1px solid var(--line)}
img{max-width:100%;border:1px solid var(--line);border-radius:6px;margin:8px 12px}ul{padding-left:20px}a{color:inherit}
"""


def _e(x) -> str:
    return html.escape(str(x), quote=True)


def html_page(data: dict, videos=()) -> str:
    level, text, reasons = verdict(data)
    s = data["summary"]
    P = ["<!doctype html><html lang=\"uz\"><head><meta charset=\"utf-8\">",
         "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">",
         f"<title>QA hisoboti — {_e(data['project'])}</title><style>{CSS}</style></head><body><main>",
         f"<h1>QA hisoboti — {_e(data['project'])}</h1>",
         f"<div class=\"muted\">Yugurish {_e(data['run_id'])} · {_e(data['started'])} · {data['duration']:.1f} s</div>",
         f"<div class=\"verdict {level}\"><b>Chiqarish mumkinmi: {_e(text)}</b><ul>"]
    P += [f"<li>{_e(r)}</li>" for r in reasons]
    P.append("<li>Qo'lda QA: ⏳ ko'rib chiqish kerak</li></ul></div>")
    for video in videos:
        P.append(f"<p class=\"muted\">Video: {_e(video)}</p><video src=\"{_e(video)}\" controls playsinline preload=\"metadata\" style=\"max-width:100%\"></video>")
    P.append("<div class=\"stats\">")
    for k, lab in (("cases", "testlar"), ("passed", "✅ o'tdi"), ("failed", "❌ yiqildi"), ("error", "⚠️ xato"),
                   ("skipped", "⏭ o'tkazildi"), ("flaky", "🔁 beqaror"), ("dismissed", "xato emas")):
        if k in s:
            P.append(f"<div class=\"stat\">{lab}: <b>{s[k]}</b></div>")
    P += ["</div><h2>Turlar</h2><div class=\"tbl\"><table><tr><th>Tur</th><th>Repo</th><th>Natija</th>"
          "<th>O'tdi</th><th>Izoh</th></tr>"]
    for su in data["suites"]:
        ok, n = _counts(su)
        log = f" · <a href=\"{_e(su['log'])}\">log</a>" if su.get("log") else ""
        P.append(f"<tr><td>{_e(title(su['kind']))}</td><td>{_e(su['repo'])}</td>"
                 f"<td class=\"st {su['status']}\">{ICON[su['status']]} {_e(WORD[su['status']])}</td><td>{ok}/{n}</td>"
                 f"<td>{_e(_first(su.get('message'), 220))}{log}</td></tr>")
    P.append("</table></div>")
    reg = data.get("regression") or {}
    P.append("<h2>Regressiya</h2>")
    if not reg.get("baseline"):
        P.append("<p class=\"muted\">Baza yo'q — birinchi yugurish.</p>")
    else:
        P.append(f"<p>Baza: {_e(reg['baseline'])}{' (qadalgan)' if reg.get('pinned') else ''} · yangi testlar "
                 f"{reg.get('new_tests', 0)}, yo'qolgan {reg.get('removed_tests', 0)}</p>")
        for key, head in (("new_failures", "Yangi yiqilganlar"), ("fixed", "Tuzalganlar"),
                          ("still_failing", "Hali yiqilganlar"), ("flaky", "Beqarorlar"), ("stopped", "Endi yurmaganlar")):
            items = reg.get(key) or []
            P.append(f"<details{' open' if key == 'new_failures' and items else ''}><summary>{head}: {len(items)}</summary>"
                     + ("<ul>" + "".join(f"<li>{_e(x)}</li>" for x in items[:100]) + "</ul>" if items else "")
                     + "</details>")
    off = [(c["name"], c["dismissed"]) for su in data["suites"] for c in su["cases"] if c.get("dismissed")]
    if off:
        P.append(f"<h2>Xato emas deb belgilangan: {len(off)}</h2><ul>" + "".join(f"<li>{_e(n)} — {_e(why)}</li>" for n, why in off[:100]) + "</ul>")
    rk = risks(data)
    P.append("<h2>Xavfli joylar</h2><ul>" + ("".join(f"<li>{_e(r)}</li>" for r in rk) or "<li>topilmadi</li>") + "</ul>")
    P.append("<h2>Yiqilgan testlar</h2>")
    any_bad = False
    for su in data["suites"]:
        if su["kind"] == "regression":
            continue
        bad = [c for c in su["cases"] if c["status"] in BAD]
        if not bad:
            continue
        any_bad = True
        P.append(f"<h3>{_e(title(su['kind']))} — {_e(su['repo'])}</h3>")
        for c in bad[:100]:
            where = f"{c['classname']} › " if c.get("classname") else ""
            body = f"<pre>{_e(c['message'])}</pre>" if c.get("message") else ""
            imgs = "".join(f"<a href=\"{_e(m)}\"><img src=\"{_e(m)}\" alt=\"{_e(Path(m).name)}\" loading=\"lazy\"></a>"
                           for m in c.get("media", []) if m.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")))
            vids = "".join(f"<video src=\"{_e(m)}\" controls preload=\"metadata\" style=\"max-width:100%\"></video>"
                           for m in c.get("media", []) if m.lower().endswith((".mp4", ".webm")))
            links = " · ".join(f"<a href=\"{_e(m)}\">{_e(Path(m).name)}</a>"
                               for m in c.get("media", []) if m.lower().endswith(".html"))
            links = f"<p>▶ {links}</p>" if links else ""
            P.append(f"<details><summary class=\"{c['status']}\">{ICON[c['status']]} {_e(where + c['name'])}</summary>"
                     f"{links}{body}{imgs}{vids}</details>")
        if len(bad) > 100:
            P.append(f"<p class=\"muted\">… yana {len(bad) - 100} ta</p>")
    if not any_bad:
        P.append("<p class=\"muted\">Yo'q.</p>")
    P.append("<p class=\"muted\">sinovchi · results.json shu papkada</p></main></body></html>")
    return "\n".join(P) + "\n"


def write(data: dict, run_dir: Path) -> tuple:
    md = run_dir / "report.md"
    hp = run_dir / "report.html"
    md.write_text(markdown(data), encoding="utf-8")
    videos = [n for n in ("summary.mp4", "summary.ru.mp4", "summary.en.mp4") if (run_dir / n).is_file()]
    hp.write_text(html_page(data, videos), encoding="utf-8")
    return md, hp
