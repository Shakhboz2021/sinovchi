"""Deno: `deno lint --json` natijasi. Testlar JUnit hisobotidan o'qiladi (`--junit-path`)."""
import json
from pathlib import Path
from urllib.parse import unquote, urlsplit

from ..redact import redact


def parse_lint(text: str, repo: Path) -> list | None:
    """→ [(daraja, qoida, joy, xabar)]; JSON bo'lmasa None (deno ishlamadi)."""
    dec = json.JSONDecoder()
    for at in (i for i, ch in enumerate(text) if ch == "{" and (i == 0 or text[i - 1] == "\n")):
        try:
            d, _ = dec.raw_decode(text, at)
        except ValueError:
            continue
        if "diagnostics" not in d:
            continue
        out = []
        for x in d["diagnostics"]:
            where = unquote(urlsplit(str(x.get("filename", ""))).path)
            for root in (repo, repo.resolve()):
                where = where.removeprefix(f"{root}/")
            line = ((x.get("range") or {}).get("start") or {}).get("line", 0)
            out.append(("error", str(x.get("code")), f"{where}:{line}", redact(str(x.get("message", "")))))
        return out + [("error", "deno", str(e.get("file_path", "")), redact(str(e.get("message", "")))) for e in d.get("errors") or []]
    return None
