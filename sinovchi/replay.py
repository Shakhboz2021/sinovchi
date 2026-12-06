"""Ssenariy «replay»i — o'zi yetarli HTML: qadamlar vaqt bo'yicha birin-ketin ochiladi (terminalga o'xshash).

Backend (http) uchun video o'rnida; web uchun video + qadamlar va skrinshotlar bir sahifada.
"""
import html
import os
from pathlib import Path

ICON = {"passed": "✅", "failed": "❌", "error": "⚠️"}
WORD = {"passed": "o'tdi", "failed": "yiqildi", "error": "bajarib bo'lmadi"}
CSS = """
:root{--bg:#0d1117;--fg:#e6edf3;--muted:#8b949e;--line:#30363d;--ok:#3fb950;--bad:#f85149;--warn:#d29922;--acc:#58a6ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace}
main{max-width:1100px;margin:0 auto;padding:20px}
h1{font-size:18px;margin:0 0 4px}.muted{color:var(--muted)}.passed{color:var(--ok)}.failed{color:var(--bad)}.error{color:var(--warn)}
.ev{border-left:3px solid var(--line);margin:14px 0;padding:6px 12px;opacity:0;animation:show .35s ease forwards}
.ev.bad{border-color:var(--bad)}.ev.good{border-color:var(--ok)}
.req{color:var(--acc)}pre{white-space:pre-wrap;word-break:break-word;background:#161b22;border:1px solid var(--line);
padding:8px;margin:6px 0;max-height:320px;overflow:auto}
.chk{margin:2px 0}.t{color:var(--muted);display:inline-block;min-width:70px}
img{max-width:100%;border:1px solid var(--line);margin-top:6px}video{max-width:100%;border:1px solid var(--line)}
#all:checked ~ main .ev{animation:none;opacity:1}label{cursor:pointer;color:var(--muted)}
@keyframes show{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
@media (prefers-reduced-motion:reduce){.ev{animation:none;opacity:1}}
"""


def _e(s) -> str:
    return html.escape(str(s or ""), quote=True)


def page(ac: str, ac_text: str, title: str, kind: str, status: str, message: str, events: list,
         media: list, here: Path, run_dir: Path) -> str:
    """events — accept.Outcome.events; media — run_dir ga nisbiy yo'llar; here — HTML yoziladigan papka."""
    def rel(m):
        return os.path.relpath(run_dir / m, here)

    P = ["<!DOCTYPE html><html lang=\"uz\"><head><meta charset=\"utf-8\">",
         f"<title>{_e(ac)} — replay</title><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">",
         f"<style>{CSS}</style></head><body><input type=\"checkbox\" id=\"all\" hidden>", "<main>",
         f"<h1>{_e(ac)} · {_e(title or ac_text)}</h1>",
         f"<p class=\"muted\">{_e(ac_text)}</p>" if ac_text and title else "",
         f"<p class=\"{status}\">{ICON.get(status, '')} {WORD.get(status, status)}"
         f"{' — ' + _e(message) if message else ''}</p>",
         "<p><label for=\"all\">▶ hammasini birdan ko'rsatish</label></p>"]
    videos = [m for m in media if m.endswith((".webm", ".mp4"))]
    for v in videos:
        P.append(f"<video src=\"{_e(rel(v))}\" controls preload=\"metadata\"></video>")
    for n, ev in enumerate(events):
        delay = f"{min(n * 0.9, 60):.1f}s"
        bad = ev.get("error") or ev.get("ok") is False or any(not c["ok"] for c in ev.get("checks", []))
        cls = "bad" if bad else "good"
        head = f"<span class=\"t\">+{ev.get('t', 0):.2f}s</span> <b>{ev['i']}.</b> {_e(ev.get('name'))}"
        P.append(f"<div class=\"ev {cls}\" style=\"animation-delay:{delay}\">{head}")
        if kind == "http":
            who = f" <span class=\"muted\">({_e(ev['user'])})</span>" if ev.get("user") else ""
            P.append(f"<div class=\"req\">$ {_e(ev['method'])} {_e(ev['path'])}{who}</div>")
            if ev.get("request"):
                P.append(f"<pre>{_e(ev['request'])}</pre>")
            if "status" in ev:
                st = ev["status"]
                P.append(f"<div class=\"{'failed' if st >= 400 else 'passed'}\">← {st} · {ev.get('ms', 0)} ms</div>")
            if ev.get("response"):
                P.append(f"<pre>{_e(ev['response'])}</pre>")
            for c in ev.get("checks", []):
                got = f" <span class=\"muted\">(bo'ldi: {_e(c['got'])})</span>" if not c["ok"] and c.get("got") else ""
                P.append(f"<div class=\"chk {'passed' if c['ok'] else 'failed'}\">{'✓' if c['ok'] else '✗'} {_e(c['what'])}{got}</div>")
        else:
            P.append(f"<div class=\"req\">› {_e(ev.get('action'))} {_e(ev.get('arg'))}</div>"
                     f"<div class=\"muted\">{_e(ev.get('url'))} · {ev.get('ms', 0)} ms</div>")
            if ev.get("shot"):
                P.append(f"<a href=\"{_e(rel(ev['shot']))}\"><img src=\"{_e(rel(ev['shot']))}\" loading=\"lazy\" alt=\"qadam {ev['i']}\"></a>")
        if ev.get("error"):
            P.append(f"<div class=\"failed\">✗ {_e(ev['error'])}</div>")
        P.append("</div>")
    if not events:
        P.append("<p class=\"muted\">Qadamlar bajarilmadi.</p>")
    P.append("<p class=\"muted\">sinovchi · qabul ssenariysi</p></main></body></html>")
    return "\n".join(x for x in P if x) + "\n"
