"""Sahifa tezligi (`web.perf`): Playwright bosh sahifani telefon sharoitida uch marta ochadi, o'rtachasi (mediana) baholanadi.

Chegaralar web.dev (LCP, CLS, FCP, TTFB) va Lighthouse (TBT, mobil) sahifalaridan. Bu laboratoriya o'lchovi: haqiqiy foydalanuvchilarniki emas,
INP esa odam bosmasa o'lchanmaydi. Formalar to'ldirilmaydi, tugmalar bosilmaydi.
"""
import json
import os
import shutil
import statistics
import subprocess
import tempfile
from pathlib import Path

from .. import http
from ..redact import redact
from ..results import MSG_LIMIT, Case

RUNS = 3
# ko'rsatkich → (yaxshi ≤, yomon >, birlik, tavsif)
LIMITS = {"LCP": (2500, 4000, "ms", "asosiy narsa ko'rinishi"), "CLS": (0.1, 0.25, "", "sahifa sakrashi"), "FCP": (1800, 3000, "ms", "birinchi narsa ko'rinishi"),
          "TTFB": (800, 1800, "ms", "server javobi"), "TBT": (200, 600, "ms", "sahifa qotib turishi")}
# Lighthouse mobil sozlamasi: sekin 4G va 4 barobar sekin protsessor
NET = {"offline": False, "latency": 150, "downloadThroughput": 1.6 * 1024 * 1024 / 8, "uploadThroughput": 750 * 1024 / 8}
CPU = 4
JS = r"""
const spec = JSON.parse(require('fs').readFileSync(process.argv[2], 'utf8'));
const { chromium } = require(spec.module);
(async () => {
  const browser = await chromium.launch({ proxy: spec.proxy || undefined });
  const out = [];
  for (let i = 0; i < spec.runs; i++) {
    const ctx = await browser.newContext({ viewport: { width: 412, height: 823 }, deviceScaleFactor: 1.75, isMobile: true, hasTouch: true });
    const page = await ctx.newPage();
    try {
      const cdp = await ctx.newCDPSession(page);
      await cdp.send('Network.enable');
      await cdp.send('Network.emulateNetworkConditions', spec.net);
      await cdp.send('Emulation.setCPUThrottlingRate', { rate: spec.cpu });
      await page.addInitScript(() => {
        const v = window.__v = { lcp: 0, cls: 0, long: [], what: '', moved: '' };
        const see = (type, fn) => { try { new PerformanceObserver((l) => l.getEntries().forEach(fn)).observe({ type, buffered: true }); } catch (e) {} };
        const tag = (n) => n && n.tagName ? n.tagName.toLowerCase() + (n.id ? '#' + n.id : '') : '';
        see('largest-contentful-paint', (e) => { v.lcp = e.startTime; v.what = tag(e.element); });
        let win = 0, first = 0, last = 0;
        see('layout-shift', (e) => {
          if (e.hadRecentInput) return;
          if (e.startTime - last > 1000 || e.startTime - first > 5000) { win = 0; first = e.startTime; }
          last = e.startTime; win += e.value;
          if (win > v.cls) { v.cls = win; v.moved = tag(((e.sources || [])[0] || {}).node) || v.moved; }
        });
        see('longtask', (e) => v.long.push([e.startTime, e.duration]));
      });
      const r = await page.goto(spec.url, { timeout: spec.timeout, waitUntil: 'load' });
      await page.waitForLoadState('networkidle', { timeout: 10000 }).catch(() => {});
      await page.waitForTimeout(1500);
      out.push(Object.assign({ status: r ? r.status() : 0 }, await page.evaluate(() => {
        const nav = performance.getEntriesByType('navigation')[0], v = window.__v;
        const fcp = (performance.getEntriesByName('first-contentful-paint')[0] || {}).startTime;
        const res = performance.getEntriesByType('resource');
        return { LCP: v.lcp || null, CLS: v.cls, FCP: fcp === undefined ? null : fcp, TTFB: nav.responseStart,
          TBT: v.long.filter((x) => fcp !== undefined && x[0] + x[1] > fcp).reduce((s, x) => s + Math.max(0, x[0] + x[1] - Math.max(x[0], fcp) - 50), 0),
          what: v.what, moved: v.moved, count: res.length, bytes: res.reduce((s, x) => s + (x.transferSize || 0), nav.transferSize || 0) };
      })));
    } catch (e) { out.push({ fatal: String(e && e.message || e).split('\n')[0] }); }
    await ctx.close();
  }
  await browser.close();
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stderr.write(String(e && e.message || e)); process.exit(1); });
"""


def _show(name: str, v: float) -> str:
    return f"{v:.2f}" if name == "CLS" else f"{v / 1000:.1f} s" if v >= 1000 else f"{v:.0f} ms"


def analyse(runs: list, busy: bool = False) -> tuple:
    """(Case'lar, xulosa). Yomon — yiqildi, o'rtacha — ogohlantirish. Kompyuter band bo'lsa, vaqtga bog'liq ko'rsatkich yiqitmaydi."""
    ok = [r for r in runs if not r.get("fatal") and 200 <= r["status"] < 400]
    if not ok:
        why = next((r["fatal"] for r in runs if r.get("fatal")), "") or f"HTTP {runs[0]['status'] if runs else 0}"
        return [Case(name="sahifa ochildi", classname="tezlik", status="error", message=redact(f"sahifa ochilmadi: {why}")[:MSG_LIMIT])], "o'lchanmadi"
    cases, short = [], []
    for name, (good, poor, _, what) in LIMITS.items():
        vals = [r[name] for r in ok if r.get(name) is not None]
        if not vals:
            cases.append(Case(name=f"{name}: {what}", classname="tezlik", status="not_applicable", message="brauzer bu ko'rsatkichni bermadi"))
            continue
        v = statistics.median(vals)
        short.append(f"{name} {_show(name, v)}")
        status = "passed" if v <= good else "failed" if v > poor and not (busy and name != "CLS") else "skipped"
        who = next((r.get("what" if name == "LCP" else "moved") for r in ok if r.get(name) == v), "") if name in ("LCP", "CLS") else ""
        msg = f"{_show(name, v)}; yaxshi — {_show(name, good)} gacha, yomon — {_show(name, poor)} dan ko'p; o'lchovlar: {', '.join(_show(name, x) for x in vals)}" + (f"; element: {who}" if who else "")
        if busy and v > poor and name != "CLS":
            msg += "; o'lchov paytida kompyuter band edi, bo'sh paytda qayta yuriting"
        cases.append(Case(name=f"{name}: {what}", classname="tezlik", status=status, message="" if status == "passed" else redact(msg)[:MSG_LIMIT]))
    return cases, ", ".join(short) + f"; {ok[0]['count'] + 1} so'rov, {ok[0]['bytes'] / 1024:.0f} KB"


def check(ctx) -> dict:
    from .accept import browser_env, browser_proxy, browser_trouble, playwright_module
    web = getattr(ctx.config, "web", None)
    if not web:
        return {"status": "not_applicable", "message": "[web] base_url yo'q"}
    http.check_host(web.base_url, ctx.config.allowed_hosts)
    node, module = shutil.which("node"), playwright_module()
    if not node or not module:
        return {"status": "error", "message": "Playwright kerak — `sinovchi tools install playwright`"}
    busy = os.getloadavg()[0] > (os.cpu_count() or 1) if hasattr(os, "getloadavg") else False
    with tempfile.TemporaryDirectory(prefix="sinovchi-perf-") as t:
        (Path(t) / "run.js").write_text(JS, encoding="utf-8")
        (Path(t) / "spec.json").write_text(json.dumps({"module": module, "url": web.base_url, "timeout": 60_000, "runs": RUNS, "net": NET, "cpu": CPU,
                                                        "proxy": browser_proxy(web.base_url)}), encoding="utf-8")
        try:
            p = subprocess.run([node, f"{t}/run.js", f"{t}/spec.json"], capture_output=True, text=True, timeout=300, cwd=t, stdin=subprocess.DEVNULL,
                               env=browser_env(module))
        except subprocess.TimeoutExpired:
            return {"status": "error", "message": "sahifa 5 daqiqada o'lchab bo'lmadi"}
    if p.returncode != 0:
        return {"status": "error", "message": browser_trouble(p.stderr)}
    cases, msg = analyse(json.loads(p.stdout), busy)
    return {"cases": cases, "message": f"{msg} (sekin 4G, {CPU}x sekin protsessor, {RUNS} marta)"}
