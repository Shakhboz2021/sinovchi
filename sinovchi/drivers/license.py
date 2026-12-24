"""Tashqi paketlar litsenziyasi (`src.license`) va SBOM (CycloneDX 1.6). Tarmoqqa chiqilmaydi.

Litsenziya qulf fayli yoki shu kompyuterdagi paket nusxasidan (node_modules, pub-cache, .m2, cargo, go mod …) olinadi; topilmasa «noma'lum».
Sozlash: `[kinds."src.license".options] deny = ["AGPL-*"], allow = ["MIT", "Apache-2.0"]`. Bu huquqiy xulosa emas.
"""
import json
import re
import tomllib
import xml.etree.ElementTree as ET
from collections import Counter
from fnmatch import fnmatch
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

from . import deps
from .anyinput import _each, is_sample

HOME = Path.home()
SBOM = "sbom.cdx.json"
STRONG = re.compile(r"^(?:A?GPL|SSPL|OSL|EUPL|CC-BY-SA|CC-BY-NC|RPL|Sleepycat)\b")
WEAK = re.compile(r"^(?:LGPL|MPL|EPL|CDDL|CPL|MS-RL|APSL)\b")
LINKING = re.compile(r"\bWITH\s+\S*(?:classpath|linking|gcc|bison|autoconf|libtool)\S*", re.I)
LEVEL = {"free": 0, "weak": 1, "unknown": 2, "strong": 3}
# litsenziya matnidagi o'ziga xos jumla → SPDX; tartib muhim: aniqrog'i oldin
TEXT = ((r"GNU AFFERO GENERAL PUBLIC LICENSE\s+Version 3", "AGPL-3.0-only"), (r"Server Side Public License", "SSPL-1.0"),
        (r"GNU LESSER GENERAL PUBLIC LICENSE\s+Version 3", "LGPL-3.0-only"), (r"GNU LESSER GENERAL PUBLIC LICENSE\s+Version 2\.1", "LGPL-2.1-only"),
        (r"GNU GENERAL PUBLIC LICENSE\s+Version 3", "GPL-3.0-only"), (r"GNU GENERAL PUBLIC LICENSE\s+Version 2", "GPL-2.0-only"),
        (r"Mozilla Public License,? (?:Version|v\.?) ?2\.0", "MPL-2.0"), (r"Eclipse Public License\s*-?\s*v(?:ersion)?\s*2\.0", "EPL-2.0"),
        (r"Apache License,?\s+Version 2\.0", "Apache-2.0"), (r"Boost Software License - Version 1\.0", "BSL-1.0"),
        (r"This is free and unencumbered software released into the public domain", "Unlicense"),
        (r"Permission is hereby granted, free of charge, to any person obtaining a copy", "MIT"),
        (r"Permission to use, copy, modify, and(?:/or)? distribute this software for any purpose with or without fee is hereby granted, provided", "ISC"),
        (r"Redistribution and use in source and binary forms(?=.*(?:Neither the name|may not be used to endorse|be used to endorse))", "BSD-3-Clause"),
        (r"Redistribution and use in source and binary forms", "BSD-2-Clause"),
        (r"This software is provided 'as-is', without any express or implied warranty", "Zlib"))
# manifestlardagi erkin yozuv → SPDX
LOOSE = ((r"affero", "AGPL-3.0-only"), (r"(?:lesser|library) general public|\blgpl", "LGPL-2.1-or-later"),
         (r"classpath", "GPL-2.0-only WITH Classpath-exception-2.0"), (r"general public licen[cs]e.*\bv?3|\bgpl\W*v?3", "GPL-3.0-only"),
         (r"general public licen[cs]e|\bgpl\b", "GPL-2.0-only"), (r"mozilla public|\bmpl\b", "MPL-2.0"),
         (r"eclipse public licen[cs]e.*1\.0|epl\W*1", "EPL-1.0"), (r"eclipse (?:public|distribution)|\bepl\b", "EPL-2.0"),
         (r"\bapache\b", "Apache-2.0"), (r"\bmit\b", "MIT"), (r"bsd.*\b2\b|simplified bsd|freebsd", "BSD-2-Clause"), (r"\bbsd\b", "BSD-3-Clause"),
         (r"\bisc\b", "ISC"), (r"python software foundation|\bpsf", "PSF-2.0"), (r"cddl|common development and distribution", "CDDL-1.1"), (r"unlicense", "Unlicense"))


@lru_cache(maxsize=1)
def spdx() -> dict:
    lines = (Path(__file__).parent.parent / "spdx.txt").read_text(encoding="utf-8").splitlines()
    return {x.lower(): x for x in lines if x and not x.startswith("#")}


def from_text(text: str) -> str:
    t = re.sub(r"\s+", " ", text[:60_000])
    return next((i for pat, i in TEXT if re.search(pat, t, re.I)), "")


def normal(value) -> str:
    """Manifestdagi yozuv → SPDX ID yoki ifoda; aniqlanmasa bo'sh."""
    if isinstance(value, dict):
        value = value.get("type") or value.get("name")
    if isinstance(value, list):
        return " OR ".join(filter(None, (normal(v) for v in value)))
    v = re.sub(r"\s+", " ", str(value or "")).strip()
    if not v or len(v) > 300 or re.match(r"(?i)see licen[cs]e in|unlicensed$|proprietary|unknown$|none$", v):
        return ""
    if v.lower() in spdx():
        return spdx()[v.lower()]
    v = v.replace("/", " OR ") if all(x.strip().lower() in spdx() for x in v.split("/")) else v
    names = [x for x in re.split(r"\s+(?:OR|AND)\s+|[()]", v) if x.strip()]
    if names and all(x.split(" WITH ")[0].strip().rstrip("+").lower() in spdx() for x in names):
        return v
    return next((i for pat, i in LOOSE if re.search(pat, v, re.I)), "")


def level(expr: str) -> str:
    """OR — yumshog'ini tanlash mumkin, AND — qattig'i amal qiladi."""
    def one(x):
        x = x.strip(" ()")
        if not x:
            return "unknown"
        if LINKING.search(x):
            return "weak"
        return "strong" if STRONG.match(x) else "weak" if WEAK.match(x) else "free"
    alts = [max((one(x) for x in re.split(r"\s+AND\s+", a)), key=LEVEL.get) for a in re.split(r"\s+OR\s+", expr or "")]
    return min(alts, key=LEVEL.get)


def fits(expr: str, patterns: list) -> bool:
    """allow: ifodaning kamida bitta varianti to'liq ruxsat etilganmi."""
    return any(all(any(fnmatch(x.strip(" ()"), p) for p in patterns) for x in re.split(r"\s+AND\s+", a)) for a in re.split(r"\s+OR\s+", expr))


# --- paket nusxasini topish ---

def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace") if p.is_file() and p.stat().st_size < 2 * 1024 ** 2 else ""
    except OSError:
        return ""


def _file(d: Path) -> str:
    """Papkadagi LICENSE matni bo'yicha."""
    try:
        names = sorted(x for x in d.iterdir() if re.match(r"(?i)(?:licen[cs]e|copying|unlicense)", x.name) and x.is_file())
    except OSError:
        return ""
    return next(filter(None, (from_text(_read(x)) for x in names)), "")


def _json(p: Path) -> dict:
    try:
        d = json.loads(_read(p) or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _pom(p: Path) -> str:
    try:
        root = ET.fromstring(re.sub(r"\sxmlns=\"[^\"]*\"", "", _read(p), count=1) or "<x/>")
    except ET.ParseError:
        return ""
    return normal([x.findtext("name") for x in root.iterfind("licenses/license")])


class Finder:
    """Bitta loyiha uchun: qulf fayli yonidagi va umumiy keshdagi nusxalar."""

    def __init__(self, root: Path, home: Path | None = None):
        self.root, self.home, self.locks = root, home or HOME, {}

    def _lock(self, where: str) -> dict:
        """Litsenziyani qulf faylining o'zi yozgan holatlar: npm va Composer."""
        if where not in self.locks:
            d, out = _json(self.root / where), {}
            for key, p in (d.get("packages") or {}).items() if isinstance(d.get("packages"), dict) else ():
                if "node_modules/" in key and p.get("license"):
                    out[(p.get("name") or key.rsplit("node_modules/", 1)[1], p.get("version"))] = p["license"]
            for p in [*(d.get("packages") if isinstance(d.get("packages"), list) else []), *(d.get("packages-dev") or [])]:
                out[(p.get("name"), str(p.get("version")).removeprefix("v"))] = p.get("license")
            self.locks[where] = out
        return self.locks[where]

    def find(self, p) -> str:
        fn = getattr(self, "_" + re.sub(r"\W", "", p.eco).lower(), None)
        return fn(p, (self.root / p.where).parent) if fn else ""

    def _npm(self, p, base):
        got = normal(self._lock(p.where).get((p.name, p.version))) if p.where.endswith(".json") else ""
        for d in [base, *[x for x in base.parents if x.is_relative_to(self.root)]] if not got else ():
            m = _json(d / "node_modules" / p.name / "package.json")
            if m.get("version") == p.version:
                return normal(m.get("license") or m.get("licenses")) or _file(d / "node_modules" / p.name)
        return got

    def _pub(self, p, base):
        for x in _json(base / ".dart_tool" / "package_config.json").get("packages") or []:
            if x.get("name") == p.name and str(x.get("rootUri", "")).startswith("file:"):
                return _file(Path(unquote(urlparse(x["rootUri"]).path)))
        return _file(self.home / ".pub-cache" / "hosted" / "pub.dev" / f"{p.name}-{p.version}")

    def _pypi(self, p, base):
        name = re.sub(r"[-_.]+", "_", p.name)
        for f in (f for v in (".venv", "venv") for f in (base / v).glob(f"lib/python*/site-packages/*-{p.version}.dist-info/METADATA")):
            if re.sub(r"[-_.]+", "_", f.parent.name.rsplit("-", 1)[0]).lower() == name.lower():
                head = _read(f).split("\n\n")[0]
                for pat in (r"^License-Expression: (.+)$", r"^Classifier: License :: (?:OSI Approved :: )?(.+)$", r"^License: (.+)$"):
                    got = normal(re.findall(pat, head, re.M))
                    if got:
                        return got
                return _file(f.parent) or _file(f.parent / "licenses")
        return ""

    def _cratesio(self, p, base):
        for f in (self.home / ".cargo/registry/src").glob(f"*/{p.name}-{p.version}/Cargo.toml"):
            try:
                return normal(tomllib.loads(_read(f)).get("package", {}).get("license")) or _file(f.parent)
            except tomllib.TOMLDecodeError:
                return _file(f.parent)
        return ""

    def _go(self, p, base):
        path = re.sub(r"[A-Z]", lambda m: "!" + m[0].lower(), p.name)
        v = p.version if p.version.startswith("v") else "v" + p.version
        return next(filter(None, (_file(self.home / "go/pkg/mod" / f"{path}@{x}") for x in (v, v + "+incompatible"))), "") or _file(base / "vendor" / p.name)

    def _packagist(self, p, base):
        return normal(self._lock(p.where).get((p.name, p.version.removeprefix("v"))))

    def _nuget(self, p, base):
        d = self.home / ".nuget/packages" / p.name.lower() / p.version.lower()
        m = re.search(r"<license type=\"expression\">([^<]+)</license>", _read(d / f"{p.name.lower()}.nuspec"))
        return normal(m[1]) if m else _file(d)

    def _maven(self, p, base):
        g, a = p.name.split(":", 1)
        files = [self.home / ".m2/repository" / g.replace(".", "/") / a / p.version / f"{a}-{p.version}.pom",
                 *(self.home / ".gradle/caches/modules-2/files-2.1" / g / a / p.version).glob("*/*.pom")]
        return next(filter(None, map(_pom, files)), "")

    def _swifturl(self, p, base):
        for d in [base, *[x for x in base.parents if x.is_relative_to(self.root)]]:
            got = _file(d / ".build/checkouts" / p.name.rsplit("/", 1)[-1])
            if got:
                return got
        return ""


# --- SBOM ---

PURL = {"npm": "npm", "Pub": "pub", "PyPI": "pypi", "crates.io": "cargo", "Go": "golang", "Packagist": "composer", "RubyGems": "gem", "NuGet": "nuget",
        "Maven": "maven", "SwiftURL": "swift"}


def purl(p) -> str:
    name = p.name.replace(":", "/") if p.eco == "Maven" else re.sub(r"[-_.]+", "-", p.name).lower() if p.eco == "PyPI" else p.name
    return f"pkg:{PURL[p.eco]}/{'/'.join(quote(x, safe='') for x in name.split('/'))}@{quote(p.version, safe='')}"


def sbom(project: str, pkgs: list, inner: list, licenses: dict) -> dict:
    parts, seen = [], set()
    for p in [*pkgs, *inner]:
        ref = purl(p) if p.eco else f"ichki:{p.name}@{p.version}"
        if ref in seen or not p.name:
            continue
        seen.add(ref)
        c = {"type": "library", "bom-ref": ref, "name": p.name}
        if p.version:
            c["version"] = p.version
        if p.dev:
            c["scope"] = "excluded"                          # standart: dastur ishlashi uchun kerak emas
        lic = licenses.get(ref)
        if lic:
            c["licenses"] = [{"license": {"id": lic}} if lic.lower() in spdx() else {"expression": lic}]
        if p.eco:
            c["purl"] = ref
        parts.append(c)
    return {"bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1,
            "metadata": {"component": {"type": "application", "bom-ref": "loyiha", "name": project}},
            "components": sorted(parts, key=lambda c: c["bom-ref"])}


def check(ctx):
    allow, deny = ctx.options.get("allow") or [], ctx.options.get("deny") or []
    everything, inner, licenses, tally = [], [], {}, Counter()

    def one(root: Path):
        if not root.is_dir():
            return [], "papka emas", 0
        bag, read, _, broken = deps.collect(root, {})
        own, finder, found, unknown, done = level(_file(root)), Finder(root), [("warning", "o'qilmadi", b, "qulf fayli o'qilmadi") for b in broken], [], set()
        for p in bag.pkgs:
            ref = purl(p)
            if ref in done:
                continue
            done.add(ref)
            lic = licenses.get(ref) or finder.find(p)
            licenses[ref] = lic
            tally[lic or "noma'lum"] += 1
            where, name = f"{p.where} · {p.name} {p.version}", lic or "noma'lum"
            if not lic:
                unknown.append(p.name)
                if allow and not p.dev:
                    found.append(("warning", "litsenziya-noma'lum", where, "litsenziyasi aniqlanmadi, ruxsat ro'yxati bilan solishtirib bo'lmadi"))
            elif deny and all(any(fnmatch(x.strip(" ()"), d) for d in deny for x in re.split(r"\s+AND\s+", a)) for a in re.split(r"\s+OR\s+", lic)):
                found.append(("error", "litsenziya-taqiqlangan", where, f"{name}: loyiha sozlamasida taqiqlangan"))
            elif allow and not fits(lic, allow) and not p.dev:
                found.append(("error", "litsenziya-ruxsatsiz", where, f"{name}: ruxsat etilganlar ro'yxatida yo'q"))
            elif level(lic) == "strong" and own != "strong" and not allow:
                found.append(("info" if p.dev or is_sample(p.where) else "warning", "litsenziya-copyleft", where,
                              f"{name}: tarqatilsa, dastur kodini ham shu shart bilan ochishni talab qilishi mumkin. Yurist bilan ko'ring"))
        if unknown:
            found.append(("info", "litsenziya-noma'lum", f"{len(unknown)} paket", ", ".join(sorted(set(unknown))[:30])))
        everything.extend(bag.pkgs)
        inner.extend(bag.inner)
        return found, f"paket {len(done)}, ichki {len({(p.name, p.version) for p in bag.inner})}, qulf fayli {len(read)}", len(done) + len(bag.inner)
    cases, msg = _each(ctx, one)
    if not everything and not inner:
        return {"status": "not_applicable", "message": "paketlar ro'yxati (qulf fayli) topilmadi"}
    ctx.run_dir.mkdir(parents=True, exist_ok=True)
    doc = sbom(ctx.project, everything, inner, licenses)
    (ctx.run_dir / SBOM).write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    top = ", ".join(f"{k} {v}" for k, v in tally.most_common(6))
    cases[-1].message = f"{cases[-1].message}\nLitsenziyalar: {', '.join(f'{k} {v}' for k, v in tally.most_common(40))}\nSBOM (CycloneDX 1.6): {ctx.run_dir / SBOM}"[:4000]
    return cases, f"{top or 'ochiq paket yo`q'}; SBOM: {SBOM}, {len(doc['components'])} paket; {msg}"
