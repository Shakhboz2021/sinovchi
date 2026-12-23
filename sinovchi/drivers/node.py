"""Node/TypeScript: aniqlash, jest/vitest JSON va eslint JSON chiqishidan natija.

Hisobot fayli yozdirilmaydi (repo'da iz qolmasin) — natija logdan o'qiladi. Bog'liqliklar o'rnatilmaydi:
`node_modules` yo'q bo'lsa tur «error» bo'ladi (`requires = ["node_modules"]`).
"""
import json
import re
from pathlib import Path

from ..redact import redact
from ..results import MSG_LIMIT, Case

WEB_DEPS = {"react", "react-dom", "vue", "svelte", "@sveltejs/kit", "@angular/core", "next", "nuxt", "solid-js",
            "preact", "astro", "vite"}
ESLINT_CONFIGS = ("eslint.config.js", "eslint.config.mjs", "eslint.config.cjs", "eslint.config.ts", ".eslintrc",
                  ".eslintrc.js", ".eslintrc.cjs", ".eslintrc.json", ".eslintrc.yml", ".eslintrc.yaml")
PLACEHOLDER_TEST = "no test specified"   # `npm init` qo'yadigan soxta skript
ENV = {"CI": "1", "NO_COLOR": "1", "FORCE_COLOR": "0"}
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_STATUS = {"passed": "passed", "failed": "failed", "pending": "skipped", "skipped": "skipped", "todo": "skipped",
           "disabled": "skipped", "focused": "passed"}


def package(repo: Path) -> dict | None:
    try:
        data = json.loads((repo / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _deps(pkg: dict) -> set:
    out = set()
    for key in ("dependencies", "devDependencies", "peerDependencies"):
        v = pkg.get(key)
        if isinstance(v, dict):
            out |= set(v)
    return out


def manager(repo: Path) -> tuple:
    """(nom, bin ishga tushirish prefiksi)."""
    if (repo / "pnpm-lock.yaml").is_file():
        return "pnpm", ["pnpm", "exec"]
    if (repo / "yarn.lock").is_file():
        return "yarn", ["yarn"]
    return "npm", ["npx", "--no-install"]   # --no-install: internetdan hech narsa yuklanmaydi


def detect(repo: Path) -> dict | None:
    """{'kinds', 'notes'} yoki None (Node loyihasi emas)."""
    pkg = package(repo)
    if pkg is None:
        return None
    deps = _deps(pkg)
    scripts = pkg.get("scripts") if isinstance(pkg.get("scripts"), dict) else {}
    test_script = str(scripts.get("test", ""))
    area = "web" if deps & WEB_DEPS else "be"
    pm, run = manager(repo)
    kinds, notes = {}, [f"Node: paket menejeri {pm}; node_modules bo'lmasa tur «error» (Sinovçi o'rnatmaydi)"]
    common = {"env": dict(ENV), "requires": ["node_modules"]}
    if "vitest" in deps or "vitest" in test_script:
        kinds[f"{area}.unit"] = {"cmd": run + ["vitest", "run", "--reporter=json"], "parser": "jest-json", **common}
    elif "jest" in deps or re.search(r"\bjest\b", test_script):
        kinds[f"{area}.unit"] = {"cmd": run + ["jest", "--json", "--ci"], "parser": "jest-json", **common}
    elif test_script and PLACEHOLDER_TEST not in test_script:
        kinds[f"{area}.unit"] = {"cmd": [pm, "test"], "parser": "exit", **common}
    else:
        notes.append("Node: test skripti yoki vitest/jest topilmadi")
    if "eslint" in deps or any((repo / f).is_file() for f in ESLINT_CONFIGS):
        kinds[f"{area}.static"] = {"cmd": run + ["eslint", "-f", "json", "."], "parser": "eslint", **common}
    if (repo / "tsconfig.json").is_file():
        notes.append("TypeScript: tsc --noEmit tekshiruvi hali qo'shilmaydi")
    return {"kinds": kinds, "notes": notes}


def has_modules(repo: Path) -> bool:
    """node_modules repo'da yoki yuqoridagi papkalarda (workspace ildizi) — git ildizigacha."""
    for d in (repo, *repo.parents):
        if (d / "node_modules").is_dir():
            return True
        if (d / ".git").exists():
            break
    return False


def _json_values(text: str, opener: str):
    """Log ichidagi JSON qiymatlar: qator boshida `opener` bilan boshlanadiganlari."""
    dec = json.JSONDecoder()
    for m in re.finditer(r"(?m)^[ \t]*" + re.escape(opener), text):
        try:
            val, _ = dec.raw_decode(text, m.end() - 1)
        except ValueError:
            continue
        yield val


def _rel(name: str, repo: Path) -> str:
    """Repo'ga nisbiy yo'l (symlink'lar — masalan macOS'da /var → /private/var — hisobga olinadi)."""
    for a, b in ((Path(name), repo), (Path(name).resolve(), repo.resolve())):
        try:
            return str(a.relative_to(b))
        except ValueError:
            continue
    return name


def _msg(s: str) -> str:
    return redact(_ANSI.sub("", s)).strip()[:MSG_LIMIT]


def parse_jest_json(text: str, repo: Path) -> list:
    """jest `--json` va vitest `--reporter=json` (bir xil format) → Case'lar."""
    data = next((v for v in _json_values(text, "{") if isinstance(v, dict) and "testResults" in v), None)
    if data is None:
        return []
    cases = []
    for f in data.get("testResults") or []:
        if not isinstance(f, dict):
            continue
        file = _rel(str(f.get("name", "")), repo)
        items = f.get("assertionResults") or []
        for a in items:
            name = " › ".join([*(a.get("ancestorTitles") or []), str(a.get("title", ""))]).strip() or "?"
            st = _STATUS.get(a.get("status"), "error")
            dur = a.get("duration")
            cases.append(Case(name=redact(name), classname=file, status=st,
                              duration=round(dur / 1000, 3) if isinstance(dur, (int, float)) else 0.0,
                              message=_msg("\n".join(a.get("failureMessages") or [])) if st != "passed" else ""))
        if not items and f.get("status") == "failed":
            cases.append(Case(name=f"yuklanish: {Path(file).name}", classname=file, status="error",
                              message=_msg(str(f.get("message") or "test fayli ishga tushmadi"))))
    return cases


def parse_eslint(text: str, repo: Path) -> list | None:
    """eslint `-f json` → [(daraja, qoida, joy, xabar)]; JSON topilmasa None (eslint ishlamadi)."""
    data = next((v for v in _json_values(text, "[") if isinstance(v, list)
                 and all(isinstance(x, dict) and "filePath" in x for x in v)), None)
    if data is None:
        return None
    out = []
    for f in data:
        file = _rel(str(f["filePath"]), repo)
        for m in f.get("messages") or []:
            sev = {2: "error", 1: "warning"}.get(m.get("severity"), "info")
            out.append((sev, m.get("ruleId") or "parse", f"{file}:{m.get('line', 0)}", str(m.get("message", ""))))
    return out
