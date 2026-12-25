"""PHP: PHPUnit yoki Pest (JUnit hisoboti), PHPStan va Laravel Pint/PHP_CodeSniffer. Laravel va Symfony ham shu yerda.

Hisobot `{out}` ga, ya'ni natija papkasiga yoziladi: repo'da iz qolmaydi.
"""
import json
from pathlib import Path

from ..redact import redact

OUT = "{out}"


def _json(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def detect(repo: Path) -> dict | None:
    pkg = _json(repo / "composer.json")
    if not pkg:
        return None
    deps = {k.lower() for key in ("require", "require-dev") if isinstance(pkg.get(key), dict) for k in pkg[key]}
    kinds, notes = {}, ["PHP: vendor/ bo'lmasa tur «error» (Sinovçi o'rnatmaydi: composer install)"]
    conf = any((repo / f).is_file() for f in ("phpunit.xml", "phpunit.xml.dist", "phpunit.dist.xml"))
    need = {"requires": ["vendor"]}
    if "pestphp/pest" in deps:
        kinds["be.unit"] = {"cmd": ["vendor/bin/pest", f"--log-junit={OUT}/junit.xml"], "reports": [f"{OUT}/junit.xml"], **need}
    elif "phpunit/phpunit" in deps or conf:
        exe = "bin/phpunit" if (repo / "bin/phpunit").is_file() else "vendor/bin/phpunit"      # Symfony: sozlangan o'z fayli
        kinds["be.unit"] = {"cmd": [exe, "--do-not-cache-result", f"--log-junit={OUT}/junit.xml"], "reports": [f"{OUT}/junit.xml"], **need}
    else:
        notes.append("PHP: PHPUnit yoki Pest topilmadi")
    if deps & {"phpstan/phpstan", "larastan/larastan", "nunomaduro/larastan"}:
        kinds["be.static"] = {"cmd": ["vendor/bin/phpstan", "analyse", "--error-format=json", "--no-progress", "--memory-limit=1G"],
                              "parser": "phpstan", **need}
    return {"kinds": kinds, "notes": notes}


def parse_phpstan(text: str, repo: Path) -> list | None:
    """`--error-format=json` → [(daraja, qoida, joy, xabar)]; JSON bo'lmasa None (PHPStan ishlamadi)."""
    dec = json.JSONDecoder()
    at = text.find('{"totals"')
    if at < 0:
        return None
    try:
        d, _ = dec.raw_decode(text, at)
    except ValueError:
        return None
    out = [("error", "phpstan", "", redact(str(e))) for e in d.get("errors") or []]
    files = d.get("files") or {}                           # bo'sh bo'lsa PHP uni ro'yxat qilib yozadi
    for name, f in files.items() if isinstance(files, dict) else ():
        where = name.split(" (in context of")[0]           # trait ichidagi xato
        for a, b in ((Path(where), repo), (Path(where), repo.resolve())):
            if a.is_relative_to(b):
                where = str(a.relative_to(b))
                break
        out += [("error", str(m.get("identifier") or "phpstan"), f"{where}:{m.get('line') or 0}", redact(str(m.get("message", ""))))
                for m in f.get("messages") or []]
    return out
