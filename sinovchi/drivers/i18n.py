"""Ko'p tillilik: ARB fayllar (Flutter gen-l10n) va kodda qattiq yozilgan matn.

Tekshiruvlar: kalitlar tengligi (yetishmagan / ortiqcha), bo'sh qiymat, tarjima qilinmagan (asl tildagi bilan bir xil),
placeholder mosligi, `lib/**/*.dart` da Text('…') va hintText/labelText/… ga yozilgan matn.
Qatorda `i18n-ignore` izohi bo'lsa — o'tkazib yuboriladi.
"""
import fnmatch
import json
import re
from pathlib import Path

from ..redact import redact
from ..results import MSG_LIMIT, Case

_PLACEHOLDER = re.compile(r"\{(\w+)\s*[,}]")
_LETTER = re.compile(r"[^\W\d_]")
_TEXT = re.compile(r"""\bText\(\s*(['"])((?:\\.|(?!\1).)*)\1""")
_NAMED = re.compile(r"""\b(hintText|labelText|helperText|errorText|tooltip|semanticsLabel|counterText|prefixText|suffixText)\s*:\s*(['"])((?:\\.|(?!\2).)*)\2""")
_GENERATED = ("*.g.dart", "*.freezed.dart", "*.gr.dart", "app_localizations*.dart", "*.mocks.dart")


def _yaml_simple(path: Path) -> dict:
    out = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*?)\s*$", line)
            if m and not line.startswith(" "):
                out[m.group(1)] = m.group(2).strip("'\"")
    except OSError:
        pass
    return out


def _locale(path: Path, data: dict) -> str:
    if isinstance(data.get("@@locale"), str):
        return data["@@locale"]
    stem = path.stem
    return stem.split("_", 1)[1] if "_" in stem else stem


def _messages(data: dict) -> dict:
    return {k: v for k, v in data.items() if not k.startswith("@")}


def _case(name, problems, limit=15):
    if not problems:
        return Case(name=name, status="passed")
    more = f"\n… yana {len(problems) - limit} ta" if len(problems) > limit else ""
    return Case(name=name, status="failed", message=redact("\n".join(problems[:limit]) + more)[:MSG_LIMIT])


def check_arb(repo: Path, options: dict) -> tuple:
    """(cases, xabar)."""
    l10n = _yaml_simple(repo / "l10n.yaml")
    arb_dir = repo / options.get("arb_dir", l10n.get("arb-dir", "lib/l10n"))
    if not arb_dir.is_dir():
        return [], f"ARB papkasi topilmadi: {arb_dir.relative_to(repo) if arb_dir.is_relative_to(repo) else arb_dir}"
    files = sorted(arb_dir.glob("*.arb"))
    if not files:
        return [], "ARB fayllari yo'q"
    data, cases = {}, []
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(d, dict):
                raise ValueError("obyekt emas")
            data[f] = d
        except (OSError, ValueError) as e:
            cases.append(Case(name=f"ARB o'qilmadi · {f.name}", status="error", message=str(e)[:MSG_LIMIT]))
    if not data:
        return cases, ""
    tname = options.get("template", l10n.get("template-arb-file"))
    template = next((f for f in data if f.name == tname), None) if tname else None
    if template is None:
        template = max(data, key=lambda f: len(_messages(data[f])))
    base = _messages(data[template])
    allow_same = set(options.get("allow_same", []))
    base_loc = _locale(template, data[template])
    for f, d in data.items():
        loc = _locale(f, d)
        msgs = _messages(d)
        if f is not template:
            missing = sorted(set(base) - set(msgs))
            extra = sorted(set(msgs) - set(base))
            cases.append(_case(f"i18n · {loc}: yetishmagan kalitlar", [f"{k} ({base_loc} da bor)" for k in missing]))
            cases.append(_case(f"i18n · {loc}: ortiqcha kalitlar", [f"{k} (asl {template.name} da yo'q)" for k in extra]))
            same = [k for k in sorted(set(base) & set(msgs)) if k not in allow_same and isinstance(msgs[k], str)
                    and msgs[k] == base[k] and len(_LETTER.findall(msgs[k])) > 3]
            cases.append(_case(f"i18n · {loc}: tarjima qilinmagan", [f"{k}: «{msgs[k][:60]}» — {base_loc} bilan bir xil"
                                                                   for k in same]))
            ph = []
            for k in sorted(set(base) & set(msgs)):
                if isinstance(base[k], str) and isinstance(msgs[k], str):
                    a, b = set(_PLACEHOLDER.findall(base[k])), set(_PLACEHOLDER.findall(msgs[k]))
                    if a != b:
                        ph.append(f"{k}: {base_loc} {sorted(a)} ≠ {loc} {sorted(b)}")
            cases.append(_case(f"i18n · {loc}: placeholder'lar", ph))
        empty = [k for k, v in msgs.items() if not isinstance(v, str) or not v.strip()]
        cases.append(_case(f"i18n · {loc}: bo'sh qiymatlar", empty))
    locs = ", ".join(sorted(_locale(f, d) for f, d in data.items()))
    return cases, f"tillar: {locs}; asl: {template.name} ({len(base)} kalit)"


def _ignored(rel: str, patterns) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(name, g) for g in _GENERATED) or any(fnmatch.fnmatch(rel, g) for g in patterns)


def hardcoded(repo: Path, options: dict) -> list:
    """[(fayl, qator, matn)]"""
    lib = repo / "lib"
    if not lib.is_dir():
        return []
    l10n = _yaml_simple(repo / "l10n.yaml")
    arb_dir = (repo / options.get("arb_dir", l10n.get("arb-dir", "lib/l10n"))).resolve()
    exclude = options.get("exclude", [])
    out = []
    for f in sorted(lib.rglob("*.dart")):
        rel = str(f.relative_to(repo))
        if _ignored(rel, exclude) or f.resolve().is_relative_to(arb_dir):
            continue
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for n, line in enumerate(lines, 1):
            if "i18n-ignore" in line or line.lstrip().startswith("//"):
                continue
            for m in list(_TEXT.finditer(line)) + list(_NAMED.finditer(line)):
                val = m.group(2) if m.re is _TEXT else m.group(3)
                plain = re.sub(r"\$\{[^}]*\}|\$\w+", "", val)
                if len(_LETTER.findall(plain)) >= 2:
                    out.append((rel, n, val))
    return out


def run(repo: Path, options: dict) -> tuple:
    cases, msg = check_arb(repo, options)
    hits = hardcoded(repo, options)
    by_file = {}
    for f, n, val in hits:
        by_file.setdefault(f, []).append(f"{n}: «{val[:80]}»")
    if by_file:
        for f, items in by_file.items():
            cases.append(_case(f"i18n · kodda qattiq matn · {f}", items))
    elif (repo / "lib").is_dir():
        cases.append(Case(name="i18n · kodda qattiq matn", status="passed"))
    if hits:
        msg = "; ".join(filter(None, [msg, f"qattiq matn: {len(hits)} ta, {len(by_file)} faylda"]))
    return cases, msg
