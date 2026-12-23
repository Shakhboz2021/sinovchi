"""Go: `go test -json ./...` chiqishidan Case'lar (test2json formati, Go 1.24+ build-output hodisalari bilan)."""
import json

from ..redact import redact
from ..results import MSG_LIMIT, Case

_FINAL = {"pass": "passed", "fail": "failed", "skip": "skipped"}
_NOISE = ("=== RUN", "=== PAUSE", "=== CONT", "--- PASS", "--- FAIL", "--- SKIP", "# ", "FAIL\t")  # sarlavha qatorlari


def detect(repo) -> dict | None:
    if not (repo / "go.mod").is_file():
        return None
    return {"kinds": {"be.unit": {"cmd": ["go", "test", "-json", "./..."], "parser": "go-test"},
                      "be.static": {"cmd": ["go", "vet", "./..."], "parser": "exit"}},
            "notes": []}


def _text(lines) -> str:
    keep = [ln for ln in lines if not ln.lstrip().startswith(_NOISE)]
    return redact("".join(keep)).strip()[-MSG_LIMIT:]


def parse_go_test(text: str) -> list:
    tests, order, out = {}, [], {}            # (paket, test) → holat; chiqishlar
    pkg_fail, pkg_out, builds = {}, {}, {}    # paket darajasidagi yiqilish, chiqish; build xatolari
    for line in text.splitlines():
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        act = ev.get("Action")
        if act in ("build-output", "build-fail"):
            ip = str(ev.get("ImportPath", "")).split(" ", 1)[0]
            lines = builds.setdefault(ip, [])
            if act == "build-output":
                lines.append(ev.get("Output", ""))
            continue
        pkg, test = ev.get("Package", ""), ev.get("Test")
        if not test:
            if act == "output":
                pkg_out.setdefault(pkg, []).append(ev.get("Output", ""))
            elif act == "fail":
                pkg_fail[pkg] = ev
            continue
        key = (pkg, test)
        if key not in tests:
            tests[key] = None
            order.append(key)
        if act == "output":
            out.setdefault(key, []).append(ev.get("Output", ""))
        elif act in _FINAL:
            tests[key] = (_FINAL[act], ev.get("Elapsed") or 0.0)
    cases = []
    for key in order:
        res = tests[key]
        if res is None:   # yakuniy hodisa yo'q — panic yoki vaqt tugashi
            cases.append(Case(name=key[1], classname=key[0], status="error",
                              message=_text(out.get(key, [])) or "test tugallanmadi"))
            continue
        st, dur = res
        cases.append(Case(name=key[1], classname=key[0], status=st, duration=round(float(dur), 3),
                          message=_text(out.get(key, [])) if st == "failed" else ""))
    seen = {c.classname for c in cases}
    for pkg, ev in pkg_fail.items():
        if pkg in seen:
            continue
        lines = builds.get(pkg, []) + pkg_out.get(pkg, [])
        name = "kompilyatsiya" if ev.get("FailedBuild") or pkg in builds else "paket"
        cases.append(Case(name=name, classname=pkg, status="error", message=_text(lines) or "paket yiqildi"))
    return cases
