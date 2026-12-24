"""Qabul ssenariylarini yuritish: http (backend, replay HTML bilan) va web (Playwright, video bilan)."""
import json
import os
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .. import http, paths
from ..config import Config
from ..redact import redact
from ..scenario import Scenario, ScenarioError, json_path, render

SAFE = ("GET", "HEAD", "OPTIONS")
BODY_SHOW = 4000


class Outcome:
    """Bitta ssenariy natijasi: status (passed|failed|error), xabar, media (run_dir ga nisbiy), qadamlar jurnali."""

    def __init__(self):
        self.status = "passed"
        self.message = ""
        self.media = []
        self.events = []

    def fail(self, status, msg):
        self.status, self.message = status, msg
        return self


def _short(b: bytes | str) -> str:
    s = b.decode("utf-8", errors="replace") if isinstance(b, bytes) else b
    s = redact(s)
    return s if len(s) <= BODY_SHOW else s[:BODY_SHOW] + f"\n… ({len(s) - BODY_SHOW} belgi qisqartirildi)"


def _same(want, got) -> bool:
    if isinstance(want, float) or isinstance(got, float):
        try:
            return float(want) == float(got)
        except (TypeError, ValueError):
            return False
    return want == got


# --- http ---

def _token(cfg: Config, user: str | None):
    if not user:
        return None, ""
    sec = cfg.security
    if not sec or user not in sec.users:
        return None, f"foydalanuvchi '{user}' [security.users] da yo'q"
    env = sec.users[user].token_env
    if not env or not os.environ.get(env):
        return None, f"'{user}' tokeni yo'q (muhit o'zgaruvchisi {env or '—'})"
    return os.environ[env], ""


def run_http(sc: Scenario, cfg: Config) -> Outcome:
    out = Outcome()
    if not cfg.api:
        return out.fail("error", "bajarib bo'lmadi: [api] base_url sozlanmagan")
    variables = dict(sc.vars)
    t_start = time.time()
    for i, step in enumerate(sc.steps, 1):
        label = f"qadam {i}" + (f" «{step['name']}»" if step.get("name") else "")
        try:
            req = render(step["request"], variables)
            expect = render(step.get("expect", {}), variables)
        except ScenarioError as e:
            return out.fail("error", f"{label}: {e}")
        method = req["method"].upper()
        if method not in SAFE and not cfg.api.allow_writes:
            return out.fail("error", f"{label}: {method} — yozuvchi so'rov, [api] allow_writes = false (faqat dev stendda yoqing)")
        user = req.get("user", cfg.api.user)
        token, err = _token(cfg, user)
        if err:
            return out.fail("error", f"{label}: {err}")
        q = req.get("query") or {}
        url = cfg.api.base_url + req["path"] + ("?" + urllib.parse.urlencode(q, doseq=True) if q else "")
        headers = {**cfg.api.headers, **{k: str(v) for k, v in (req.get("headers") or {}).items()}}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        body = json.dumps(req["json"], ensure_ascii=False).encode() if "json" in req else None
        ev = {"i": i, "name": step.get("name", ""), "t": round(time.time() - t_start, 3), "method": method,
              "path": redact(req["path"] + ("?" + urllib.parse.urlencode(q, doseq=True) if q else "")),
              "user": user or "", "request": _short(body or b""), "checks": []}
        t0 = time.time()
        try:
            r = http.request(method, url, cfg.allowed_hosts, headers, body, cfg.api.timeout)
        except http.HostNotAllowed as e:
            ev["error"] = str(e)
            out.events.append(ev)
            return out.fail("error", f"{label}: {e}")
        ev["ms"] = round((time.time() - t0) * 1000)
        ev["status"] = r.status
        ev["response"] = _short(r.body)
        out.events.append(ev)
        if r.error:
            ev["error"] = r.error
            return out.fail("error", f"{label}: {r.error}")
        doc = None
        try:
            doc = json.loads(r.body) if r.body else None
        except ValueError:
            pass
        problems = []
        want = expect.get("status")
        if want is not None:
            ok = r.status in (want if isinstance(want, list) else [want])
            ev["checks"].append({"what": f"status {want}", "ok": ok, "got": str(r.status)})
            if not ok:
                problems.append(f"kutilgan status {want}, bo'ldi {r.status}")
        elif r.status >= 500:
            ev["checks"].append({"what": "status < 500", "ok": False, "got": str(r.status)})
            problems.append(f"server xatosi {r.status}")
        for p, v in (expect.get("json") or {}).items():
            try:
                got = json_path(doc, p)
                ok = _same(v, got)
                gtxt = json.dumps(got, ensure_ascii=False)
            except KeyError:
                ok, gtxt = False, "(yo'q)"
            ev["checks"].append({"what": f"{p} = {json.dumps(v, ensure_ascii=False)}", "ok": ok, "got": redact(gtxt)[:200]})
            if not ok:
                problems.append(f"{p}: kutilgan {json.dumps(v, ensure_ascii=False)}, bo'ldi {redact(gtxt)[:200]}")
        text = r.body.decode("utf-8", errors="replace")
        for s in expect.get("contains") or []:
            ok = s in text
            ev["checks"].append({"what": f"javobda «{s}»", "ok": ok})
            if not ok:
                problems.append(f"javobda «{s}» yo'q")
        for s in expect.get("absent") or []:
            ok = s not in text
            ev["checks"].append({"what": f"javobda «{s}» yo'q", "ok": ok})
            if not ok:
                problems.append(f"javobda «{s}» bo'lmasligi kerak edi")
        if problems:
            return out.fail("failed", f"{label}: {method} {ev['path']} → " + "; ".join(problems))
        for name, p in (step.get("save") or {}).items():
            try:
                variables[name] = json_path(doc, p)
            except KeyError:
                return out.fail("failed", f"{label}: saqlash uchun {p} javobda yo'q")
    return out


# --- web ---

WEB_JS = r"""
const [,, specFile] = process.argv;
const spec = JSON.parse(require('fs').readFileSync(specFile, 'utf8'));
const { chromium } = require(spec.module);
const emit = (o) => process.stdout.write(JSON.stringify(o) + '\n');
(async () => {
  const browser = await chromium.launch({ headless: spec.headless, proxy: spec.proxy || undefined });
  const ctx = await browser.newContext({ viewport: spec.viewport, recordVideo: { dir: spec.videoDir, size: spec.viewport } });
  const page = await ctx.newPage();
  const t0 = Date.now();
  for (const [i, s] of spec.steps.entries()) {
    const to = (s.timeout || spec.timeout) * 1000;
    const started = Date.now();
    try {
      if (s.goto !== undefined) await page.goto(spec.base + s.goto, { timeout: to });
      else if (s.click !== undefined) await page.click(s.click, { timeout: to });
      else if (s.fill !== undefined) await page.fill(s.fill.selector, s.fill.value, { timeout: to });
      else if (s.press !== undefined) await page.press(s.press.selector, s.press.key, { timeout: to });
      else if (s.expect_text !== undefined) await page.waitForSelector('text=' + s.expect_text, { timeout: to });
      else if (s.expect_url !== undefined) await page.waitForURL((u) => String(u).includes(s.expect_url), { timeout: to });
      else if (s.wait !== undefined) await page.waitForTimeout(s.wait);
      const shot = `${spec.shotDir}/${String(i + 1).padStart(2, '0')}.png`;
      await page.screenshot({ path: shot });
      emit({ i: i + 1, ok: true, t: (started - t0) / 1000, ms: Date.now() - started, shot, url: page.url() });
    } catch (e) {
      const shot = `${spec.shotDir}/${String(i + 1).padStart(2, '0')}-xato.png`;
      try { await page.screenshot({ path: shot }); } catch (_) {}
      emit({ i: i + 1, ok: false, t: (started - t0) / 1000, ms: Date.now() - started, shot, url: page.url(),
             error: String(e && e.message || e).split('\n')[0] });
      break;
    }
  }
  const video = page.video();
  await ctx.close();
  if (video) emit({ video: await video.path() });
  await browser.close();
})().catch((e) => { emit({ fatal: String(e && e.message || e).split('\n')[0] }); process.exit(1); });
"""


def playwright_module() -> str | None:
    """Playwright moduli: SINOVCHI_PLAYWRIGHT yoki Sinovçi'ning o'z papkasi (`sinovchi tools install playwright`)."""
    env = os.environ.get("SINOVCHI_PLAYWRIGHT")
    if env:
        return env if Path(env).exists() else None
    p = tools_dir() / "node_modules" / "playwright"
    return str(p) if p.is_dir() else None


def browser_env(module: str) -> dict:
    """Brauzer Sinovçi papkasida (`tools/browsers`): tizim keshi tozalansa ham o'chib ketmaydi. Eski o'rnatishda — Playwright keshi."""
    own = Path(module).parent.parent / "browsers"
    return {**({"PLAYWRIGHT_BROWSERS_PATH": str(own)} if own.is_dir() else {}), **os.environ}


def browser_trouble(text: str) -> str:
    if "Executable doesn't exist" in text:
        return "brauzer o'chib ketgan yoki o'rnatilmagan — `sinovchi tools install playwright`"
    return "brauzer ishga tushmadi: " + redact(text.strip()[-300:])


def browser_proxy(url: str) -> dict | None:
    """Muhitdagi proxy (HTTPS_PROXY/HTTP_PROXY, NO_PROXY) — Playwright uni o'zi olmaydi."""
    u = urllib.parse.urlsplit(url)
    host = u.hostname or ""
    if host in ("localhost", "127.0.0.1", "::1") or urllib.request.proxy_bypass_environment(host):
        return None
    proxy = urllib.request.getproxies_environment().get(u.scheme)
    if not proxy:
        return None
    p = urllib.parse.urlsplit(proxy if "://" in proxy else "http://" + proxy)
    out = {"server": f"{p.scheme}://{p.hostname}" + (f":{p.port}" if p.port else "")}
    if p.username:
        out["username"] = urllib.parse.unquote(p.username)
        out["password"] = urllib.parse.unquote(p.password or "")
    return out


def tools_dir() -> Path:
    return paths.data_dir() / "tools"


def run_web(sc: Scenario, cfg: Config, media_dir: Path, run_dir: Path) -> Outcome:
    out = Outcome()
    if not cfg.web:
        return out.fail("error", "bajarib bo'lmadi: [web] base_url sozlanmagan")
    node = shutil.which("node")
    module = playwright_module()
    if not node:
        return out.fail("error", "bajarib bo'lmadi: node topilmadi")
    if not module:
        return out.fail("error", "bajarib bo'lmadi: Playwright o'rnatilmagan — `sinovchi tools install playwright`")
    try:
        http.check_host(cfg.web.base_url, cfg.allowed_hosts)
        steps = [render(s, dict(sc.vars)) for s in sc.steps]
    except (http.HostNotAllowed, ScenarioError) as e:
        return out.fail("error", f"bajarib bo'lmadi: {e}")
    work = media_dir / f"{sc.ac}.tmp"
    shots = media_dir / sc.ac
    for d in (work, shots):
        d.mkdir(parents=True, exist_ok=True)
    spec = {"module": module, "headless": cfg.web.headless, "viewport": {"width": cfg.web.viewport[0],
            "height": cfg.web.viewport[1]}, "videoDir": str(work), "shotDir": str(shots), "base": cfg.web.base_url,
            "timeout": cfg.web.timeout, "steps": steps, "proxy": browser_proxy(cfg.web.base_url)}
    (work / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    (work / "run.js").write_text(WEB_JS, encoding="utf-8")
    limit = sum((s.get("timeout") or cfg.web.timeout) + 2 for s in steps) + 60
    try:
        p = subprocess.run([node, str(work / "run.js"), str(work / "spec.json")], capture_output=True, text=True,
                           timeout=limit, stdin=subprocess.DEVNULL, cwd=work, env=browser_env(module))
        lines, stderr = p.stdout.splitlines(), p.stderr
    except subprocess.TimeoutExpired:
        lines, stderr = [], f"vaqt tugadi ({limit} s)"
    video, failed, fatal = None, None, None
    for ln in lines:
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if "video" in e:
            video = e["video"]
        elif "fatal" in e:
            fatal = e["fatal"]
        else:
            s = steps[e["i"] - 1]
            act = next(a for a in s if a not in ("name", "timeout"))
            ev = {"i": e["i"], "name": s.get("name", ""), "t": e.get("t", 0), "ms": e.get("ms", 0),
                  "action": act, "arg": redact(json.dumps(s[act], ensure_ascii=False)), "ok": e["ok"],
                  "url": redact(e.get("url", ""))}
            if e.get("shot") and Path(e["shot"]).is_file():
                ev["shot"] = str(Path(e["shot"]).relative_to(run_dir))
                out.media.append(ev["shot"])
            if not e["ok"]:
                ev["error"] = redact(e.get("error", ""))
                failed = ev
            out.events.append(ev)
    if video and Path(video).is_file():
        dest = media_dir / f"{sc.ac}.webm"
        shutil.move(video, dest)
        out.media.insert(0, str(dest.relative_to(run_dir)))
    shutil.rmtree(work, ignore_errors=True)
    if "Executable doesn't exist" in (fatal or stderr):
        return out.fail("error", "bajarib bo'lmadi: " + browser_trouble(fatal or stderr))
    if fatal or (not out.events and not failed):
        return out.fail("error", "bajarib bo'lmadi: " + redact(fatal or stderr.strip()[-300:] or "brauzer ishga tushmadi"))
    if failed:
        lbl = f"qadam {failed['i']}" + (f" «{failed['name']}»" if failed["name"] else "")
        return out.fail("failed", f"{lbl}: {failed['action']} {failed['arg']} — {failed['error']}")
    if len(out.events) < len(steps):
        return out.fail("error", f"bajarib bo'lmadi: {len(out.events)}/{len(steps)} qadam bajarildi")
    return out
