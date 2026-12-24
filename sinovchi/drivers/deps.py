"""Tashqi paketlardagi ma'lum zaifliklar (`sec.deps`): qulf fayllari → OSV (api.osv.dev).

Tashqariga faqat ekotizim, paket nomi va versiyasi ketadi. Ochiq reyestrdan olingani ma'lum bo'lmagan paket (ichki reyestr,
git, lokal papka, o'z guruhi) yuborilmaydi, soni xabarda aytiladi. Paket menejeri ishga tushirilmaydi.
Sozlash: `[kinds."sec.deps".options] private = ["uz.misol.*", "@misol/*"]`, `mirrors = ["nexus.misol.uz"]` (ochiq reyestr nusxasi).
"""
import json
import os
import re
import tomllib
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path
from urllib.parse import quote, urlsplit

from .. import http
from .anyinput import is_env, is_sample, list_files, rel, roots, to_cases

HOST = "api.osv.dev"
AGENT = {"User-Agent": "osv-client"}         # vosita va loyiha nomi yuborilmaydi
BATCH, LIMIT = 300, 50 * 1024 ** 2
SAFE = re.compile(r"^[\w@./:+~-]{1,200}$")
VER = re.compile(r"^[\w.+~!-]{1,100}$")
NPM = {"registry.npmjs.org", "registry.yarnpkg.com"}
PUB = {"pub.dev", "pub.dartlang.org"}
PYPI = {"pypi.org", "files.pythonhosted.org", "pypi.python.org"}
GO_HOSTS = {"github.com", "gitlab.com", "bitbucket.org", "golang.org", "google.golang.org", "gopkg.in", "go.uber.org", "k8s.io", "sigs.k8s.io",
            "go.opentelemetry.io", "cloud.google.com", "go.etcd.io", "gorm.io", "go.mongodb.org", "filippo.io", "modernc.org"}
SEV = {"CRITICAL": "error", "HIGH": "error", "MODERATE": "warning", "MEDIUM": "warning", "LOW": "warning"}
UNLOCKED = {"package.json": "npm", "pubspec.yaml": "pub", "pyproject.toml": "Python", "Cargo.toml": "Cargo", "composer.json": "Composer",
            "Gemfile": "Ruby", "build.gradle": "Gradle", "build.gradle.kts": "Gradle", "Podfile": "CocoaPods", "Package.swift": "Swift"}


class DepsError(Exception):
    pass


@dataclass
class Pkg:
    eco: str
    name: str
    version: str
    dev: bool = False
    needle: str = ""            # qatorni topish uchun
    where: str = ""
    sample: bool = False


@dataclass
class Bag:
    """Bitta manbadan yig'ilgani."""
    mirrors: set = field(default_factory=set)
    scopes: set = field(default_factory=set)      # .npmrc / .yarnrc.yml da boshqa reyestrga bog'langan @nom'lar, o'z @nom'i
    groups: set = field(default_factory=set)      # o'z Maven guruhi / Go tashkiloti
    pkgs: list = field(default_factory=list)
    private: int = 0
    inner: list = field(default_factory=list)     # ichki paketlar: hech qayerga yuborilmaydi, faqat mahalliy SBOM'ga yoziladi
    unknown: int = 0                              # versiyasi aniq emas
    vague: dict = field(default_factory=dict)     # fayl → shundaylar soni

    def add(self, public: bool, eco: str, name, version, dev=False, needle="") -> None:
        name, version = str(name or ""), str(version or "")
        if not public:
            self.private += 1
            self.inner.append(Pkg("", name, version, dev))
        elif not VER.match(version) or not SAFE.match(name):
            self.unknown += 1
        else:
            self.pkgs.append(Pkg(eco, name, version, dev, needle or name))

    def host(self, url: str, public: set) -> bool:
        return (urlsplit(str(url or "")).hostname or "").lower() in public | self.mirrors

    def npm(self, name: str, url: str | None) -> bool:
        if name.startswith("@") and name.split("/")[0] in self.scopes:
            return False
        return self.host(url, NPM) if url else "npm:*" not in self.scopes


# --- qulf fayllari ---

def package_lock(text: str, bag: Bag) -> None:
    data = json.loads(text)
    if "packages" in data:
        for key, p in data["packages"].items():
            if "node_modules/" not in key or p.get("link"):
                continue
            name = p.get("name") or key.rsplit("node_modules/", 1)[1]
            bag.add(bag.npm(name, p.get("resolved")), "npm", name, p.get("version"), bool(p.get("dev")), f'"{key}"')
        return

    def walk(deps):
        for name, p in (deps or {}).items():
            v = str(p.get("version", ""))
            bag.add(bag.npm(name, p.get("resolved") or (v if ":" in v else None)), "npm", name, v, bool(p.get("dev")), f'"{name}"')
            walk(p.get("dependencies"))
    walk(data.get("dependencies"))


def yarn_lock(text: str, bag: Bag) -> None:
    for block in re.split(r"\n(?=\S)", text):
        head = block.lstrip("\n").split("\n", 1)[0]
        ver = re.search(r'^  version:? "?([^"\n]+)"?', block, re.M)
        if not ver or head.startswith(("#", "__metadata")):
            continue
        res = re.search(r'^  resolution: "(@?[^@"]+)@([a-z]+):', block, re.M)          # berry
        url = re.search(r'^  resolved "([^"]+)"', block, re.M)
        alias = re.search(r"@npm:(@?[^@\",\s]+)@", head)
        name = res[1] if res else alias[1] if alias and url else re.match(r'"?(@?[^@"]+)@', head)[1]
        public = bag.npm(name, None) and res[2] == "npm" if res else bag.npm(name, url[1] if url else "yoq:")
        bag.add(public, "npm", name, ver[1], needle=head)


def pnpm_lock(text: str, bag: Bag) -> None:
    part = re.search(r"^packages:\n(.*?)(?=^\S|\Z)", text, re.M | re.S)
    for block in re.split(r"\n(?=  \S)", "\n" + part[1]) if part else []:
        m = re.match(r"\n?  '?/?(@?[^@'\s(:]+?)[@/](\d[^'(:\s_]*)", block)
        if not m:
            if re.match(r"\n?  \S", block):
                bag.private += 1                     # git, fayl yoki tarball
            continue
        url = re.search(r"tarball: ([^,}\s]+)", block)
        bag.add(bag.npm(m[1], url[1] if url else None), "npm", m[1], m[2], bool(re.search(r"^    dev: true", block, re.M)), m[0].strip())


def pubspec_lock(text: str, bag: Bag) -> None:
    for m in re.finditer(r"^  ([\w]+):\n((?:    .*\n?)+)", text, re.M):
        src = re.search(r"^    source: (\w+)", m[2], re.M)
        if not src or src[1] == "sdk":
            continue
        url = re.search(r'^      url: "?([^"\s]+)', m[2], re.M)
        ver = re.search(r'^    version: "?([^"\s]+)', m[2], re.M)
        bag.add(src[1] == "hosted" and bag.host(url and url[1], PUB), "Pub", m[1], ver and ver[1],
                '"direct dev"' in m[2], f"  {m[1]}:")


def poetry_lock(text: str, bag: Bag) -> None:          # poetry.lock, pdm.lock
    for p in tomllib.loads(text).get("package", []):
        src = p.get("source") or {}
        public = not src or src.get("type") == "legacy" and bag.host(src.get("url"), PYPI)
        if any(k in p for k in ("path", "git", "url")):
            public = False
        bag.add(public, "PyPI", p.get("name"), p.get("version"), p.get("category") == "dev" or p.get("groups") == ["dev"], f'name = "{p.get("name")}"')


def uv_lock(text: str, bag: Bag) -> None:
    for p in tomllib.loads(text).get("package", []):
        src = p.get("source") or {}
        if "virtual" in src or "editable" in src:
            continue
        bag.add(bag.host(src.get("registry"), PYPI), "PyPI", p.get("name"), p.get("version"), needle=f'name = "{p.get("name")}"')


def pipfile_lock(text: str, bag: Bag) -> None:
    data = json.loads(text)
    ok = all(bag.host(s.get("url"), PYPI) for s in data.get("_meta", {}).get("sources", []))
    for part in ("default", "develop"):
        for name, p in data.get(part, {}).items():
            bag.add(ok and str(p.get("version", "")).startswith("=="), "PyPI", name, str(p.get("version", ""))[2:], part == "develop", f'"{name}"')


def requirements(text: str, bag: Bag) -> None:
    text = text.replace("\\\n", " ")
    ok = all(bag.host(u, PYPI) for u in re.findall(r"^\s*(?:--(?:extra-)?index-url|-i)[ =]+(\S+)", text, re.M))
    for line in text.splitlines():
        line = line.split(" #")[0].strip()
        m = re.match(r"([A-Za-z0-9][\w.-]*)(?:\[[^\]]*\])?\s*(.*)$", line)
        if not m or line.startswith(("#", "-")):
            continue
        if "://" in line or " @ " in line or re.match(r"[./]", line):
            bag.private += 1
            continue
        v = re.match(r"={2,3}\s*([^\s;,]+)", m[2])
        bag.add(ok, "PyPI", m[1], v[1] if v and "*" not in v[1] else "", needle=m[1])


def cargo_lock(text: str, bag: Bag) -> None:
    for p in tomllib.loads(text).get("package", []):
        src = p.get("source")
        if src:                                        # manbasi yo'q — o'z crate'i
            bag.add("github.com/rust-lang/crates.io-index" in src or "index.crates.io" in src, "crates.io", p["name"], p["version"],
                    needle=f'name = "{p["name"]}"')


def go_mod(text: str, bag: Bag) -> None:
    local = set(re.findall(r"^\s*(?:replace\s+)?(\S+)(?:\s+v\S+)?\s+=>", text, re.M))
    for m in re.finditer(r"^\s*(?:require\s+)?([\w.-]+\.[a-z]+/\S+|gorm\.io\S*)\s+v([\w.+-]+)", text, re.M):
        name = m[1]
        own = "/".join(name.split("/")[:2]) in bag.groups
        bag.add(name.split("/")[0] in GO_HOSTS and not own and name not in local, "Go", name, m[2].removesuffix("+incompatible"), needle=name + " ")


def composer_lock(text: str, bag: Bag) -> None:
    data = json.loads(text)
    for part in ("packages", "packages-dev"):
        for p in data.get(part) or []:
            bag.add(bag.host(p.get("notification-url"), {"packagist.org", "repo.packagist.org"}), "Packagist", p.get("name"),
                    str(p.get("version", "")).removeprefix("v"), part.endswith("dev"), f'"name": "{p.get("name")}"')


def gemfile_lock(text: str, bag: Bag) -> None:
    for block in re.split(r"\n(?=[A-Z])", text):
        remotes = re.findall(r"^  remote: (\S+)", block, re.M)
        public = block.startswith("GEM") and bool(remotes) and all(bag.host(r, {"rubygems.org"}) for r in remotes)
        if block.startswith(("GEM", "GIT", "PATH")):
            for m in re.finditer(r"^    (\S+) \(([^)\s]+)\)", block, re.M):
                bag.add(public, "RubyGems", m[1], re.sub(r"-(?:x86|arm|aarch|java|universal).*", "", m[2]), needle=m[0].strip())


def nuget_lock(text: str, bag: Bag) -> None:
    for deps in json.loads(text).get("dependencies", {}).values():
        for name, p in deps.items():
            if p.get("type") != "Project":
                bag.add("nuget:*" not in bag.scopes, "NuGet", name, p.get("resolved"), needle=f'"{name}"')


def _maven(bag: Bag, group: str, art: str, version: str, needle="") -> None:
    own = any(group == g or group.startswith(g + ".") for g in bag.groups)
    bag.add(not own, "Maven", f"{group}:{art}", "" if "$" in str(version) else version, needle=needle or art)


def gradle_lock(text: str, bag: Bag) -> None:
    for m in re.finditer(r"^([\w.-]+):([\w.-]+):([^=\s]+)=(.*)$", text, re.M):
        _maven(bag, m[1], m[2], m[3], m[0].split("=")[0])


def gradle_build(text: str, bag: Bag) -> None:
    for m in re.finditer(r"""(\w*)\s*\(?\s*['"]([\w.-]+):([\w.-]+):([\w.+${}-]+)['"]""", text):
        if not text[text.rfind("\n", 0, m.start()) + 1:m.start()].lstrip().startswith("//"):
            _maven(bag, m[2], m[3], m[4], f"{m[2]}:{m[3]}:")


def version_catalog(text: str, bag: Bag) -> None:
    data = tomllib.loads(text)
    vers = data.get("versions", {})
    for alias, p in data.get("libraries", {}).items():
        if isinstance(p, str):
            p = dict(zip(("group", "name", "version"), p.split(":")))
        group, _, art = p["module"].partition(":") if "module" in p else (p.get("group", ""), "", p.get("name", ""))
        v = p.get("version", "")
        v = vers.get(v["ref"], "") if isinstance(v, dict) and "ref" in v else v
        _maven(bag, group, art, v if isinstance(v, str) else "", art)


def pom(text: str, bag: Bag) -> None:
    root = ET.fromstring(text)
    for e in root.iter():
        e.tag = e.tag.split("}")[-1] if isinstance(e.tag, str) else ""
    props = {p.tag: (p.text or "").strip() for p in root.find("properties") if p.tag} if root.find("properties") is not None else {}
    for d in [*root.iter("dependency"), *root.findall("parent")]:
        g, a, v = ((d.findtext(k) or "").strip() for k in ("groupId", "artifactId", "version"))
        m = re.fullmatch(r"\$\{(.+)}", v)
        _maven(bag, g, a, props.get(m[1], "") if m else v, f"<artifactId>{a}<")


def swift_resolved(text: str, bag: Bag) -> None:
    data = json.loads(text)
    for p in data.get("pins") or (data.get("object") or {}).get("pins") or []:
        url, state = str(p.get("location") or p.get("repositoryURL") or ""), p.get("state") or {}
        name = re.sub(r"^(?:https?://|ssh://)?(?:[^@/]+@)?", "", url).replace(":", "/", 1).removesuffix("/").removesuffix(".git")
        public = p.get("kind", "remoteSourceControl") == "remoteSourceControl" and url.startswith("https://") and bag.host(url, {"github.com"})
        bag.add(public, "SwiftURL", name, state.get("version"), needle=url)


FILES = {"package-lock.json": package_lock, "npm-shrinkwrap.json": package_lock, "yarn.lock": yarn_lock, "pnpm-lock.yaml": pnpm_lock,
         "pubspec.lock": pubspec_lock, "poetry.lock": poetry_lock, "pdm.lock": poetry_lock, "uv.lock": uv_lock, "Pipfile.lock": pipfile_lock,
         "Cargo.lock": cargo_lock, "go.mod": go_mod, "composer.lock": composer_lock, "Gemfile.lock": gemfile_lock,
         "packages.lock.json": nuget_lock, "gradle.lockfile": gradle_lock, "Package.resolved": swift_resolved, "libs.versions.toml": version_catalog, "pom.xml": pom,
         "build.gradle": gradle_build, "build.gradle.kts": gradle_build}
FULL = {k for k in FILES if k not in ("libs.versions.toml", "pom.xml", "build.gradle", "build.gradle.kts")}   # bilvosita paketlar ham bor
LOCKS_OF = {"npm": ("package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml"), "pub": ("pubspec.lock",),
            "Python": ("poetry.lock", "pdm.lock", "uv.lock", "Pipfile.lock"), "Cargo": ("Cargo.lock",), "Composer": ("composer.lock",),
            "Ruby": ("Gemfile.lock",), "Gradle": ("gradle.lockfile",), "Swift": ("Package.resolved",)}


def _parser(name: str):
    return FILES.get(name) or (requirements if re.fullmatch(r"requirements[\w.-]*\.txt", name) else None)


def _text(p: Path) -> str:
    return p.read_text(encoding="utf-8-sig", errors="replace") if p.is_file() and p.stat().st_size <= LIMIT else ""


def _wants(f: Path, eco: str) -> bool:
    """Manifestda tashqi paket yozilganmi. Bilib bo'lmasa — ha: qulf fayli yo'qligi aytilaveradi."""
    try:
        if eco == "Python":
            data = tomllib.loads(_text(f))
            p = data.get("project")
            tool = data.get("tool") or {}                    # [tool.setuptools], [tool.ruff] paket emas
            return not p or bool(p.get("dependencies") or p.get("optional-dependencies") or "dependencies" in p.get("dynamic", ())
                                 or data.get("dependency-groups") or any("dependencies" in k or k == "group" for n in ("poetry", "pdm", "uv") for k in tool.get(n) or {}))
        if eco == "npm":
            data = json.loads(_text(f))
            return any(data.get(k) for k in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"))
        return eco != "Swift" or ".package(" in _text(f)
    except (ValueError, AttributeError, OSError):
        return True


def _own(files: list, bag: Bag) -> None:
    """Ichki nomlar belgisi. `.npmrc` dan faqat reyestr manzili olinadi, token o'qib saqlanmaydi."""
    for f in files:
        n = f.name
        if n in (".npmrc", ".yarnrc.yml", "package.json", "go.mod", "pom.xml", "build.gradle", "build.gradle.kts", "gradle.properties") \
                or n.lower() == "nuget.config":
            text = _text(f)
        else:
            continue
        if n == ".npmrc":
            for scope, url in re.findall(r"^\s*(?:(@[\w.-]+):)?registry\s*=\s*(\S+)", text, re.M):
                if not bag.host(url, NPM):
                    bag.scopes.add(scope or "npm:*")
        elif n == ".yarnrc.yml":
            bag.scopes |= {"@" + s for s in re.findall(r"^  [\"']?([\w.-]+)[\"']?:\s*$", text.partition("npmScopes:")[2], re.M)}
            m = re.search(r"^npmRegistryServer:\s*[\"']?([^\"'\s]+)", text, re.M)
            if m and not bag.host(m[1], NPM):
                bag.scopes.add("npm:*")
        elif n == "package.json":
            m = re.search(r'"name"\s*:\s*"(@[\w.-]+)/', text)
            if m and "/node_modules/" not in f.as_posix():
                bag.scopes.add(m[1])
        elif n.lower() == "nuget.config":
            if any(not bag.host(u, {"api.nuget.org", "www.nuget.org"}) for u in re.findall(r'<add[^>]+value="(https?://[^"]+)"', text)):
                bag.scopes.add("nuget:*")
        elif n == "go.mod":
            m = re.search(r"^module\s+([^/\s]+/[^/\s]+)", text, re.M)
            if m:
                bag.groups.add(m[1])
        else:
            m = re.search(r"^\s*<groupId>([\w.-]+)</groupId>", re.sub(r"(?s)<(parent|dependencies|dependencyManagement|build|profiles)>.*?</\1>", "", text), re.M) \
                if n == "pom.xml" else re.search(r"^\s*group\s*=?\s*['\"]?([\w.-]+)", text, re.M)
            if m:
                bag.groups.add(".".join(m[1].split(".")[:2]))


def collect(root: Path, options: dict | None = None) -> tuple:
    """(Bag, o'qilgan fayllar, qulfsiz manifestlar, o'qib bo'lmaganlar)."""
    options = options or {}
    files = [f for f in list_files(root)[0] if not is_env(f)]
    bag = Bag(mirrors={str(m).lower() for m in options.get("mirrors", [])})
    _own(files, bag)
    hide = [str(x) for x in options.get("private", [])]
    read, broken, loose = [], [], []
    have = {f for f in files}
    for f in files:
        r, parse = rel(f, root), _parser(f.name)
        if parse:
            start, vague = len(bag.pkgs), bag.unknown
            try:
                text = _text(f)
                if f.name.startswith("build.gradle") and f.parent / "gradle.lockfile" in have:
                    continue
                parse(text, bag)
            except (ValueError, KeyError, TypeError, AttributeError, OSError, ET.ParseError) as e:
                broken.append(f"{r}: {type(e).__name__}")
                continue
            new = []
            for p in bag.pkgs[start:]:
                if any(fnmatch(p.name, h) for h in hide):
                    bag.private += 1
                    bag.inner.append(Pkg("", p.name, p.version, p.dev))
                    continue
                p.where, p.sample = r, is_sample(r)
                new.append(p)
            bag.pkgs[start:] = new
            if bag.unknown > vague:
                bag.vague[r] = bag.unknown - vague
            if new or f.name in FULL:
                read.append(r)
        eco = UNLOCKED.get(f.name)
        if eco:
            up = [f.parent, *[d for d in f.parents if d.is_relative_to(root)]]
            if not any(d / n in have or (d / n).is_file() for d in up for n in LOCKS_OF.get(eco, ())) \
                    and not (eco == "Python" and any(x.parent == f.parent and _parser(x.name) is requirements for x in files)) \
                    and _wants(f, eco):
                loose.append(r)
    return bag, read, loose, broken


# --- OSV ---

def _call(method: str, path: str, body=None) -> dict:
    for _ in range(2):
        r = http.request(method, f"https://{HOST}{path}", [HOST], headers=AGENT, timeout=30,
                         body=json.dumps(body).encode() if body is not None else None)
        if r.status == 200 and isinstance(r.json(), dict):
            return r.json()
    raise DepsError(f"OSV javob bermadi ({r.error or r.status}) — paketlar tekshirilmadi")


def lookup(keys: list) -> dict:
    """[(ekotizim, nom, versiya)] → {kalit: [zaiflik ID]}."""
    out, todo = {}, [(k, None) for k in keys]
    while todo:
        part, todo = todo[:BATCH], todo[BATCH:]
        got = _call("POST", "/v1/querybatch", {"queries": [
            {"package": {"ecosystem": k[0], "name": k[1]}, "version": k[2], **({"page_token": t} if t else {})} for k, t in part]}).get("results") or []
        if len(got) != len(part):
            raise DepsError("OSV javobi to'liq emas — paketlar tekshirilmadi")
        for (k, _), res in zip(part, got):
            out.setdefault(k, []).extend(v["id"] for v in (res or {}).get("vulns") or [])
            if (res or {}).get("next_page_token"):
                todo.append((k, res["next_page_token"]))
    return {k: v for k, v in out.items() if v}


def details(ids) -> dict:
    ids = sorted(ids)
    with ThreadPoolExecutor(8) as ex:
        return dict(zip(ids, ex.map(lambda i: _call("GET", f"/v1/vulns/{quote(i, safe='')}"), ids)))


def _key(v: str) -> tuple:
    main = re.split(r"[-+]", v, maxsplit=1)
    return tuple(int(x) for x in re.findall(r"\d+", main[0])), len(main) == 1 or "+" in v


def fixed(vuln: dict, key: tuple) -> str:
    """Shu versiyadan keyingi eng yaqin tuzatilgan versiya."""
    eco, name, ver = key
    out = []
    for a in vuln.get("affected") or []:
        p = a.get("package") or {}
        if p.get("ecosystem", "").split(":")[0] == eco and p.get("name", "").lower() == name.lower():
            out += [e["fixed"] for r in a.get("ranges") or [] if r.get("type") != "GIT" for e in r.get("events") or [] if e.get("fixed")]
    return min((f for f in out if _key(f) > _key(ver)), key=_key, default="")


def merge(ids: list, info: dict) -> list:
    """Bir zaiflikning turli bazadagi yozuvlari bitta: [(ko'rsatiladigan ID, daraja, zararlimi, [yozuv])]."""
    groups = []
    for i in dict.fromkeys(ids):
        v = info[i]
        if v.get("withdrawn"):
            continue
        names = {i, *(v.get("aliases") or [])}
        same = [g for g in groups if g[0] & names]
        groups = [g for g in groups if g not in same]
        groups.append((names.union(*(g[0] for g in same)), [v, *(x for g in same for x in g[1])]))
    out = []
    for names, vs in groups:
        sev = next((s for s in ("CRITICAL", "HIGH", "MODERATE", "MEDIUM", "LOW")
                    if any(str((v.get("database_specific") or {}).get("severity", "")).upper() == s for v in vs)), "")
        cve = sorted(n for n in names if n.startswith("CVE-"))
        out.append((cve[0] if cve else sorted(names)[0], sev, any(n.startswith("MAL-") for n in names), sorted(vs, key=lambda v: v["id"])))
    rank = ["CRITICAL", "HIGH", "MODERATE", "MEDIUM", "LOW", ""]
    return sorted(out, key=lambda x: (not x[2], rank.index(x[1]), x[0]))


def findings(pkgs: list, hits: dict, info: dict, lines) -> list:
    out, seen = [], set()
    for p in pkgs:
        key = (p.eco, p.name, p.version)
        if key not in hits or (key, p.where) in seen:
            continue
        seen.add((key, p.where))
        vs = merge(hits[key], info)
        if not vs:
            continue
        bad = any(mal for _, _, mal, _ in vs)
        sev = "error" if bad or any(SEV.get(s) == "error" for _, s, _, _ in vs) else "warning"
        dev = all(q.dev or q.sample for q in pkgs if (q.eco, q.name, q.version) == key and q.where == p.where)
        if dev and not bad:
            sev = "warning" if sev == "error" else "info"
        rows = [f"{i} ({'ZARARLI PAKET' if mal else s or 'daraja berilmagan'}): "
                + (next((v["summary"] for v in rec if v.get("summary")), "") or "tavsifi OSV'da")[:160] for i, s, mal, rec in vs]
        fixes = [next((f for f in (fixed(v, key) for v in rec) if f), "") for _, _, _, rec in vs]
        fix = "paketni olib tashlang" if bad else f"tuzatilgan versiya: {max(fixes, key=_key)}" if all(fixes) else \
            f"bir qismi tuzatilgan: {max(filter(None, fixes), key=_key)}" if any(fixes) else "tuzatilgan versiya hali yo'q"
        text = "\n".join([f"{p.eco}: {fix}" + (" (faqat ishlab chiqishda)" if dev else ""), *rows[:8]] + ([f"yana {len(rows) - 8} ta"] if len(rows) > 8 else []))
        out.append((sev, f"{p.name} {p.version}", f"{p.where}:{lines(p)}", text))
    return out


def check(ctx) -> dict | tuple:
    if os.environ.get("SINOVCHI_OFFLINE"):
        return {"status": "not_applicable", "message": "SINOVCHI_OFFLINE yoqilgan — paketlar tekshirilmadi"}
    pkgs, read, loose, broken, private, unknown, texts, vague = [], [], [], [], 0, 0, {}, {}
    items = [(n, r) for n, r in roots(ctx) if r.exists()]
    for name, root in items:
        bag, got, free, bad = collect(root, ctx.options)
        pre = f"{name}/" if len(items) > 1 else ""
        for p in bag.pkgs:
            texts[pre + p.where] = root if root.is_file() else root / p.where
            p.where = pre + p.where
        pkgs += bag.pkgs
        read, loose, broken = read + [pre + x for x in got], loose + [pre + x for x in free], broken + [pre + x for x in bad]
        vague.update({pre + k: v for k, v in bag.vague.items()})
        private, unknown = private + bag.private, unknown + bag.unknown
    keys = list(dict.fromkeys((p.eco, p.name, p.version) for p in pkgs))
    notes = [f"paketlar: {len(keys)}, fayllar: {', '.join(read[:5])}{f' va yana {len(read) - 5} ta' if len(read) > 5 else ''}"]
    if private:
        notes.append(f"ichki, git yoki lokal: {private} ta — yuborilmadi, tekshirilmadi")
    if unknown:
        notes.append(f"aniq versiyasi yozilmagan: {unknown} ta — tekshirilmadi")
    if loose:
        notes.append(f"qulf fayli yo'q, bilvosita paketlar ko'rinmaydi: {', '.join(loose[:5])}{' …' if len(loose) > 5 else ''}")
    if broken:
        notes.append(f"o'qilmadi: {', '.join(broken[:5])}")
    if not keys:
        return {"status": "error" if broken else "not_applicable", "message": "; ".join(notes[1:]) or "paketlar ro'yxati (qulf fayli) topilmadi"}
    try:
        hits = lookup(keys)
        info = details({i for v in hits.values() for i in v})
    except DepsError as e:
        return {"status": "error", "message": str(e)}

    def line(p) -> int:
        return _text(texts[p.where]).partition(p.needle)[0].count("\n") + 1

    found = findings(pkgs, hits, info, line)
    found += [("warning", "o'qilmadi", b.rsplit(":", 1)[0], "qulf fayli buzuq — paketlari tekshirilmadi") for b in broken]
    if vague:                                     # ko'pi ko'rilmagan bo'lsa ham «o'tdi» bo'lib qolmasin
        found.append(("warning", "versiyasi-noma'lum", max(vague, key=vague.get),
                      f"{unknown} ta paketning aniq versiyasi yozilmagan, ular tekshirilmadi (versiyani BOM boshqaradi yoki qadalmagan). "
                      f"Tekshirilgani: {len(keys)} ta. Fayllar: {', '.join(list(vague)[:8])}"))
    ctx.covers.append("CWE-1395")
    cases, msg = to_cases(found, "\n".join(notes), ctx.fail_on)
    return {"cases": cases, "message": f"{msg}; " + "; ".join(notes)}
