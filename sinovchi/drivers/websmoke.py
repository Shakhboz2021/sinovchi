"""Web sahifaning tez tekshiruvi (`web.smoke`): Playwright bosh sahifani kompyuter va telefon o'lchamida ochadi.

Formalar to'ldirilmaydi, tugmalar bosilmaydi — faqat ochib ko'riladi.
"""
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from .. import http
from ..redact import redact
from ..results import MSG_LIMIT, Case
from ..standards import catalog

SLOW_MS = 5000
WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]
JS = r"""
const spec = JSON.parse(require('fs').readFileSync(process.argv[2], 'utf8'));
const { chromium } = require(spec.module);
(async () => {
  const browser = await chromium.launch({ proxy: spec.proxy || undefined });
  const out = [];
  for (const v of spec.views) {
    const ctx = await browser.newContext({ viewport: { width: v.width, height: v.height }, isMobile: v.mobile, hasTouch: v.mobile });
    const page = await ctx.newPage();
    const r = { name: v.name, console: [], errors: [], failed: [] };
    page.on('console', (m) => { if (m.type() === 'error') r.console.push(m.text()); });
    page.on('pageerror', (e) => r.errors.push(String(e && e.message || e)));
    page.on('response', (x) => { if (x.status() >= 400 && x.request().resourceType() !== 'document') r.failed.push(x.status() + ' ' + x.url()); });
    page.on('requestfailed', (x) => r.failed.push((x.failure() || {}).errorText + ' ' + x.url()));
    const t0 = Date.now();
    try {
      const resp = await page.goto(spec.url, { timeout: spec.timeout, waitUntil: 'load' });
      r.ms = Date.now() - t0;
      r.status = resp ? resp.status() : 0;
      r.headers = resp ? resp.headers() : {};
      r.url = page.url();
      await page.waitForTimeout(800);
      Object.assign(r, await page.evaluate(() => ({
        title: document.title, lang: document.documentElement.lang, text: document.body ? document.body.innerText.trim().length : 0,
        noAlt: [...document.images].filter((i) => !i.hasAttribute('alt')).length,
        noLabel: [...document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]),select,textarea')]
          .filter((e) => !(e.labels && e.labels.length) && !e.getAttribute('aria-label') && !e.getAttribute('aria-labelledby') && !e.title).length,
        viewport: !!document.querySelector('meta[name=viewport]'),
        overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth })));
      await page.screenshot({ path: v.shot });
      r.shot = true;
      if (spec.axe) {
        try {
          await page.evaluate(require('fs').readFileSync(spec.axe, 'utf8') + ';0');
          r.axe = await page.evaluate(async (tags) => {
            const x = await axe.run(document, { runOnly: { type: 'tag', values: tags } });
            const crit = (r) => r.tags.map((t) => /^wcag(\d)(\d)(\d+)$/.exec(t)).filter(Boolean).map((m) => m.slice(1).join('.'));
            const row = (r) => ({ id: r.id, help: r.help, crit: crit(r), n: r.nodes.length,
              where: r.nodes.slice(0, 5).map((n) => n.target.flat(3).join(' ')) });
            return { bad: x.violations.map(row), ok: x.passes.map(row), ask: x.incomplete.map(row) };
          }, spec.tags);
        } catch (e) { r.axeError = String(e && e.message || e).split('\n')[0]; }
      }
    } catch (e) { r.fatal = String(e && e.message || e).split('\n')[0]; }
    out.push(r);
    await ctx.close();
  }
  await browser.close();
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stderr.write(String(e && e.message || e)); process.exit(1); });
"""


def wcag(views: list) -> tuple:
    """axe-core natijasi → (Case'lar, ko'rib chiqilgan bandlar, odam ko'radigan qoidalar soni).

    Mezon darajasi hal qiladi: A buzilgan — yiqildi, AA — ogohlantirish. Element matni yozilmaydi, faqat selektori."""
    level = {i["id"]: i["level"] for s in catalog()["standards"] if s["key"] == "wcag" for i in s["items"]}
    bad, seen, ask = {}, set(), set()
    for v in views:
        a = v.get("axe") or {}
        for r in a.get("ok", []) + a.get("bad", []):
            seen |= {f"WCAG {c}" for c in r["crit"]} & set(level)
        ask |= {r["id"] for r in a.get("ask", [])}
        for r in a.get("bad", []):
            refs = [f"WCAG {c}" for c in r["crit"] if f"WCAG {c}" in level]
            if refs:
                b = bad.setdefault(r["id"], {"refs": refs, "help": r["help"], "n": 0, "where": []})
                b["n"] = max(b["n"], r["n"])
                b["where"] += [w for w in r["where"] if w not in b["where"]]
    cases = []
    for rid, b in sorted(bad.items()):
        strict = any(level[x] == "A" for x in b["refs"])
        text = f"{b['help']}\n{', '.join(f'{x} ({level[x]})' for x in b['refs'])}; elementlar: {b['n']}\n" + "\n".join(b["where"][:5])
        cases.append(Case(name=f"WCAG: {rid}", classname="wcag", status="failed" if strict else "skipped",
                          message=redact(text)[:MSG_LIMIT], refs=b["refs"]))
    if seen and not cases:
        cases.append(Case(name="WCAG 2.2 A va AA: avtomatik qismi", classname="wcag", status="passed"))
    return cases, sorted(seen), len(ask)


def analyse(views: list, url: str, shots: dict) -> list:
    """Brauzer natijasi → Case'lar."""
    cases = []

    def add(name, ok, msg="", warn=False, media=()):
        cases.append(Case(name=name, classname="web", status="passed" if ok else ("skipped" if warn else "failed"),
                          message=redact("" if ok else msg)[:MSG_LIMIT], media=list(media)))
    for v in views:
        n, media = v["name"], [shots[v["name"]]] if v.get("shot") else []
        if v.get("fatal"):
            cases.append(Case(name=f"{n}: sahifa ochildi", classname="web", status="error",
                              message=redact(f"sahifaga yetib bo'lmadi: {v['fatal']}")[:MSG_LIMIT]))
            continue
        add(f"{n}: sahifa ochildi", 200 <= v["status"] < 400, f"HTTP {v['status']}", media=media)
        add(f"{n}: sahifa bo'sh emas", v["text"] > 0 or not v["errors"], "ko'rinadigan matn yo'q va skript xatosi bor")
        add(f"{n}: skript xatolari", not v["errors"], "\n".join(v["errors"][:10]))
        add(f"{n}: konsol xatolari", not v["console"], "\n".join(v["console"][:10]), warn=True)
        add(f"{n}: resurslar yuklandi", not v["failed"], "\n".join(v["failed"][:10]), warn=True)
        add(f"{n}: tezlik", v["ms"] <= SLOW_MS, f"{v['ms']} ms (chegara {SLOW_MS} ms)", warn=True)
        if n == "telefon":
            add("telefon: ekranga sig'adi", v["viewport"] and v["overflow"] <= 1,
                "viewport meta yo'q" if not v["viewport"] else f"gorizontal {v['overflow']} px chiqib ketgan", warn=True)
    first = next((v for v in views if not v.get("fatal")), None)
    if first:
        h = {k.lower(): x for k, x in first["headers"].items()}
        if not any(v.get("axe") for v in views):           # aks holda WCAG tekshiruvi buni to'liqroq ko'radi
            add("sarlavha (title) va til (lang)", bool(first["title"] and first["lang"]),
                f"title: {'bor' if first['title'] else 'yo`q'}, lang: {first['lang'] or 'yo`q'}", warn=True)
            add("rasmlarda alt, maydonlarda nom", not (first["noAlt"] or first["noLabel"]),
                f"alt'siz rasm: {first['noAlt']}, nomsiz maydon: {first['noLabel']}", warn=True)
        want = ["content-security-policy", "x-content-type-options"]
        if url.startswith("https:"):
            want.append("strict-transport-security")
        miss = [w for w in want if w not in h]
        add("xavfsizlik sarlavhalari", not miss, "yo'q: " + ", ".join(miss), warn=True)
    return cases


def check(ctx) -> dict:
    from .accept import browser_env, browser_proxy, browser_trouble, playwright_module
    web = getattr(ctx.config, "web", None)
    if not web:
        return {"status": "error", "message": "[web] base_url sozlanmagan"}
    http.check_host(web.base_url, ctx.config.allowed_hosts)
    node, module = shutil.which("node"), playwright_module()
    if not node or not module:
        return {"status": "error", "message": "Playwright kerak — `sinovchi tools install playwright`"}
    axe = Path(module).parent / "axe-core" / "axe.min.js"
    media = ctx.run_dir / "media" / "web"
    media.mkdir(parents=True, exist_ok=True)
    views = [{"name": "kompyuter", "width": 1280, "height": 800, "mobile": False},
             {"name": "telefon", "width": 390, "height": 844, "mobile": True}]
    for v in views:
        v["shot"] = str(media / f"{v['name']}.png")
    with tempfile.TemporaryDirectory(prefix="sinovchi-web-") as t:
        (Path(t) / "run.js").write_text(JS, encoding="utf-8")
        (Path(t) / "spec.json").write_text(json.dumps({"module": module, "url": web.base_url, "timeout": 45_000, "views": views,
                                                        "axe": str(axe) if axe.is_file() else None, "tags": WCAG_TAGS,
                                                        "proxy": browser_proxy(web.base_url)}),
                                           encoding="utf-8")
        p = subprocess.run([node, f"{t}/run.js", f"{t}/spec.json"], capture_output=True, text=True, timeout=180, cwd=t,
                           stdin=subprocess.DEVNULL, env=browser_env(module))
    if p.returncode != 0:
        return {"status": "error", "message": browser_trouble(p.stderr)}
    got = json.loads(p.stdout)
    cases = analyse(got, web.base_url, {v["name"]: f"media/web/{v['name']}.png" for v in views})
    more, seen, ask = wcag(got)
    ctx.covers += seen
    note = f"; WCAG: avtomatik ko'rilgan mezonlar {len(seen)}, odam qarashi kerak bo'lgan qoidalar {ask}"
    if not axe.is_file():
        note = "; WCAG tekshirilmadi: axe-core yo'q — `sinovchi tools install playwright`"
    elif not seen:
        note = "; WCAG tekshirilmadi: " + redact(next((v["axeError"] for v in got if v.get("axeError")), "sahifa ochilmadi"))[:200]
    return {"cases": cases + more, "message": web.base_url + note}
