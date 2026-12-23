"""Rust: `cargo test` (libtest matn chiqishi) va `cargo clippy --message-format=json` natijasi logdan o'qiladi.

libtest'ning JSON formati faqat nightly'da — shuning uchun barqaror matn formati o'qiladi.
"""
import json
import re

from ..redact import redact
from ..results import MSG_LIMIT, Case

_RUNNING = re.compile(r"^\s+Running (?:unittests )?(\S+)")
_DOC = re.compile(r"^\s+Doc-tests (\S+)")
_TEST = re.compile(r"^test (.+?)(?: - should panic)? \.\.\. (ok|FAILED|ignored)(?:, (.*))?$")
_FAIL_HEAD = re.compile(r"^---- (.+?) stdout ----$")
_NOT_COMPILED = re.compile(r"^error: could not compile `([^`]+)`")
_STATUS = {"ok": "passed", "FAILED": "failed", "ignored": "skipped"}


def detect(repo) -> dict | None:
    if not (repo / "Cargo.toml").is_file():
        return None
    notes = []
    if not (repo / "Cargo.lock").is_file():
        notes.append("Rust: Cargo.lock yo'q — cargo uni yaratadi; .gitignore'da bo'lmasa natija «error» (repo'da iz)")
    return {"kinds": {"be.unit": {"cmd": ["cargo", "test", "--no-fail-fast"], "parser": "cargo"},
                      "be.static": {"cmd": ["cargo", "clippy", "--all-targets", "--message-format=json"],
                                    "parser": "clippy"}},
            "notes": notes}


def _msg(lines) -> str:
    return redact("\n".join(lines).strip())[:MSG_LIMIT]


def parse_cargo(text: str, repo=None) -> list:
    cases, by_key = [], {}
    target = ""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = _RUNNING.match(line) or _DOC.match(line)
        if m:
            target = m.group(1) if _RUNNING.match(line) else f"doc-tests {m.group(1)}"
            continue
        m = _TEST.match(line)
        if m:
            st = _STATUS[m.group(2)]
            c = Case(name=m.group(1), classname=target, status=st,
                     message=redact(m.group(3) or "") if st == "skipped" else "")
            cases.append(c)
            by_key[(target, c.name)] = c
            continue
        m = _FAIL_HEAD.match(line)
        if m:
            detail = by_key.get((target, m.group(1)))
            if detail is not None:
                body = []
                for nxt in lines[i + 1:]:
                    if _FAIL_HEAD.match(nxt) or nxt == "failures:" or nxt.startswith("note: run with `RUST_BACKTRACE"):
                        break
                    body.append(nxt)
                detail.message = _msg(body)
            continue
        m = _NOT_COMPILED.match(line)
        if m:   # kompilyatsiya xatosi: oldingi «error[...]» bloklari xabarga
            block, j = [], i - 1
            while j >= 0 and not lines[j].lstrip().startswith(("Compiling", "Running", "Finished", "test result:")):
                block.insert(0, lines[j])
                j -= 1
            cases.append(Case(name="kompilyatsiya", classname=m.group(1), status="error",
                              message=_msg(block) or redact(line)))
    return cases


def parse_clippy(text: str, repo=None) -> list | None:
    """→ [(daraja, qoida, joy, xabar)]; cargo JSON xabarlari umuman bo'lmasa None (clippy ishlamadi)."""
    out, seen, any_json = [], set(), False
    for line in text.splitlines():
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict) or "reason" not in ev:
            continue
        any_json = True
        if ev["reason"] != "compiler-message":
            continue
        m = ev.get("message") or {}
        span = next((s for s in m.get("spans") or [] if s.get("is_primary")), None)
        if span is None:      # «aborting due to …» kabi umumiy xabarlar
            continue
        sev = {"error": "error", "warning": "warning"}.get(m.get("level"), "info")
        rule = ((m.get("code") or {}).get("code")) or m.get("level", "?")
        f = (sev, rule, f"{span.get('file_name')}:{span.get('line_start', 0)}", str(m.get("message", "")))
        if f not in seen:     # bir xil xabar lib va test target'lari uchun takrorlanadi
            seen.add(f)
            out.append(f)
    return out if any_json else None
