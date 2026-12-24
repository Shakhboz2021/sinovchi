"""Sinov obyekti: istalgan narsa — git URL, papka, arxiv, ilova (apk/aab/ipa/app), binary, web/API manzil, Docker image.

`classify(narsa)` turini aniqlaydi; `materialize` git va arxivni Sinovçi'ning o'z papkasiga ochadi
(`~/.local/share/sinovchi/sources/<loyiha>/<nom>`) — manba joyiga hech narsa yozilmaydi.
"""
import os
import re
import shutil
import subprocess
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from . import paths

KINDS = ("source", "git", "archive", "apk", "aab", "ipa", "ios-app", "binary", "file", "web", "api", "image")
SOURCE_LIKE = ("source", "git", "archive")      # natijada manba kodi papkasi
GIT_HOSTS = ("github.com", "gitlab.com", "bitbucket.org")
API_HINT = re.compile(r"(openapi|swagger|api-docs)[^/]*$|\.(json|ya?ml)$", re.I)
MAGIC = {b"\xcf\xfa\xed\xfe": "Mach-O", b"\xce\xfa\xed\xfe": "Mach-O", b"\xca\xfe\xba\xbe": "Mach-O (universal)",
         b"\x7fELF": "ELF", b"MZ": "PE"}
MAX_UNPACK = 4 * 1024 ** 3        # arxivdan ochiladigan umumiy hajm chegarasi
MAX_FILES = 200_000


class TargetError(Exception):
    pass


@dataclass
class Target:
    kind: str
    location: str            # foydalanuvchi bergan narsa (yo'l, URL, image)
    name: str                # konfiguratsiyadagi kalit
    detail: str = ""         # qanday aniqlandi


def _slug(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_-]+", "-", s).strip("-")
    return (s or "obyekt")[:40]


def _name_from(loc: str) -> str:
    base = loc.rstrip("/").split("/")[-1].split(":")[-1]
    for ext in (".git", ".tar.gz", ".tgz", ".tar", ".zip", ".apk", ".aab", ".ipa", ".app"):
        if base.lower().endswith(ext):
            base = base[: -len(ext)]
            break
    return _slug(base)


def has_credentials(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return bool(parts.password) or (parts.scheme in ("http", "https") and bool(parts.username))


def _zip_kind(p: Path) -> tuple:
    try:
        with zipfile.ZipFile(p) as z:
            names = z.namelist()
    except (zipfile.BadZipFile, OSError):
        return None, ""
    if any(re.match(r"^Payload/[^/]+\.app/Info\.plist$", n) for n in names):
        return "ipa", "ZIP ichida Payload/*.app"
    if "AndroidManifest.xml" in names:
        return "apk", "ZIP ichida AndroidManifest.xml"
    if any(n.startswith("base/manifest/") for n in names):
        return "aab", "ZIP ichida base/manifest/"
    if any(re.match(r"^[^/]+\.app/Info\.plist$", n) for n in names):
        return "ios-app", "ZIP ichida *.app (simulator yig'masi)"
    return "archive", "ZIP arxiv"


def classify(thing: str, as_kind: str | None = None) -> Target:
    """Narsaning turini aniqlaydi. `as_kind` — foydalanuvchi aniq aytgan tur."""
    thing = thing.strip()
    if not thing:
        raise TargetError("bo'sh qiymat")
    if "://" in thing and has_credentials(thing):
        raise TargetError("manzilda login/parol bor — sir konfiguratsiyaga yozilmaydi; tokenni git sozlamasi orqali bering")
    if as_kind:
        if as_kind not in KINDS:
            raise TargetError(f"--as: {', '.join(KINDS)} dan biri")
        loc = thing[len("docker://"):] if as_kind == "image" and thing.startswith("docker://") else thing
        if as_kind in ("source", "archive", "apk", "aab", "ipa", "ios-app", "binary", "file") and not Path(loc).expanduser().exists():
            raise TargetError(f"topilmadi: {loc}")
        return Target(as_kind, loc, _name_from(loc), "--as bilan")
    if thing.startswith("docker://"):
        img = thing[len("docker://"):]
        return Target("image", img, _slug(img.split("@")[0].split("/")[-1].split(":")[0]), "docker:// image")
    if thing.startswith(("git@", "ssh://")) or ("://" in thing and thing.endswith(".git")):
        return Target("git", thing, _name_from(thing), "git manzili")
    if re.match(r"^https?://", thing):
        u = urlsplit(thing)
        host = (u.hostname or "").lower()
        segs = [s for s in u.path.split("/") if s]
        known = host in GIT_HOSTS and len(segs) == 2
        selfhosted = host.startswith("git") and len(segs) >= 2 and not API_HINT.search(u.path)
        if known or selfhosted:
            return Target("git", thing, _name_from(thing), f"git xosting ({host})")
        if API_HINT.search(u.path):
            return Target("api", thing, _slug(host.split(".")[0] + "-api"), "OpenAPI manzili")
        return Target("web", thing, _slug(host.split(".")[0] or "web"), "web manzil")
    p = Path(thing).expanduser()
    if not p.exists():
        if re.match(r"^[a-z0-9][\w./-]*:[\w.-]+$", thing) and "/" in thing:
            raise TargetError(f"topilmadi: {thing} (Docker image bo'lsa — docker://{thing})")
        raise TargetError(f"topilmadi: {thing}")
    name = _name_from(str(p.resolve()))
    if p.name.endswith(".sinovchi"):
        raise TargetError(f"{p.name} — Sinovçi xaritasi, tekshiriladigan narsa emas; ko'rish: sinovchi map" + ("" if p.is_dir() else f" {p}"))
    if p.is_dir():
        if p.suffix == ".app" and (p / "Info.plist").is_file():
            return Target("ios-app", str(p.resolve()), name, ".app papka (simulator yig'masi)")
        if p.suffix == ".app" and (p / "Contents/Info.plist").is_file():
            return Target("binary", str(p.resolve()), name, "macOS ilovasi (.app)")
        return Target("source", str(p.resolve()), name, "papka")
    low = p.name.lower()
    if low.endswith((".tar.gz", ".tgz", ".tar")):
        return Target("archive", str(p.resolve()), name, "tar arxiv")
    if low.endswith((".zip", ".apk", ".aab", ".ipa")):
        kind, how = _zip_kind(p)
        if kind:
            return Target(kind, str(p.resolve()), name, how)
        return Target("file", str(p.resolve()), name, "kengaytmasi arxiv, lekin ZIP emas — formati tekshiriladi")
    try:
        head = p.read_bytes()[:4] if p.stat().st_size < 64 * 1024 ** 2 else p.open("rb").read(4)
    except OSError as e:
        raise TargetError(f"o'qib bo'lmadi: {e}") from None
    for magic, what in MAGIC.items():
        if head.startswith(magic):
            if magic == b"\xca\xfe\xba\xbe" and p.suffix == ".class":
                break                                    # Java class ham shu bilan boshlanadi
            return Target("binary", str(p.resolve()), name, f"bajariladigan fayl ({what})")
    if head.startswith(b"#!") and os.access(p, os.X_OK):
        return Target("binary", str(p.resolve()), name, "bajariladigan skript")
    return Target("file", str(p.resolve()), name, f"fayl ({p.suffix.lower() or 'kengaytmasiz'})")


# --- ochish ---

def sources_dir(project: str) -> Path:
    return paths.data_dir() / "sources" / project


def _git(*args, cwd=None, timeout=600):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}   # parol so'ramasin — foydalanuvchining git sozlamasi ishlatiladi
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env,
                       stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        msg = (p.stderr or p.stdout).strip()
        raise TargetError("git: " + (msg.splitlines()[-1][:300] if msg else f"{args[0]} xato ({p.returncode})"))
    return p.stdout


def clone(url: str, dest: Path, ref: str | None = None) -> Path:
    """Sayoz (depth 1) klon; bor bo'lsa — yangilaydi. Faqat Sinovçi papkasida."""
    if has_credentials(url):
        raise TargetError("manzilda login/parol bor")
    if (dest / ".git").is_dir():
        return refresh(dest, ref)
    if dest.exists():
        raise TargetError(f"{dest} bor, lekin git klon emas")
    dest.parent.mkdir(parents=True, exist_ok=True)
    args = ["clone", "--depth", "1", "--quiet"] + (["--branch", ref] if ref else []) + [url, str(dest)]
    _git(*args)
    return dest


def refresh(dest: Path, ref: str | None = None) -> Path:
    _git("fetch", "--depth", "1", "--quiet", "origin", ref or "HEAD", cwd=dest)
    _git("reset", "--hard", "--quiet", "FETCH_HEAD", cwd=dest)
    _git("clean", "-fdq", cwd=dest)
    return dest


def _safe(dest: Path, name: str) -> Path:
    out = (dest / name).resolve()
    if not out.is_relative_to(dest.resolve()):
        raise TargetError(f"arxivda xavfli yo'l: {name}")
    return out


def unpack(archive: Path, dest: Path) -> Path:
    """ZIP/tar'ni xavfsiz ochadi (yo'l chiqib ketishi, symlink, hajm chegarasi). Arxivda bitta ildiz papka bo'lsa,
    uning ichidagisi dest'ga ko'tariladi — natija doim dest."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    total = 0
    low = archive.name.lower()
    if low.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            infos = z.infolist()
            if len(infos) > MAX_FILES:
                raise TargetError(f"arxivda {len(infos)} fayl — chegaradan ko'p")
            for i in infos:
                _safe(dest, i.filename)
                if (i.external_attr >> 16) & 0o170000 == 0o120000:
                    raise TargetError(f"arxivda symlink: {i.filename}")
                total += i.file_size
                if total > MAX_UNPACK:
                    raise TargetError("arxiv ochilganda juda katta")
            z.extractall(dest)
    else:
        with tarfile.open(archive) as t:
            members = t.getmembers()
            if len(members) > MAX_FILES:
                raise TargetError(f"arxivda {len(members)} fayl — chegaradan ko'p")
            for m in members:
                _safe(dest, m.name)
                if m.issym() or m.islnk() or m.isdev():
                    raise TargetError(f"arxivda symlink yoki maxsus fayl: {m.name}")
                total += m.size
                if total > MAX_UNPACK:
                    raise TargetError("arxiv ochilganda juda katta")
            t.extractall(dest, filter="data")
    junk = dest / "__MACOSX"
    if junk.is_dir():
        shutil.rmtree(junk)
    entries = list(dest.iterdir())
    if len(entries) == 1 and entries[0].is_dir():
        root = entries[0].rename(dest / (".ildiz-" + entries[0].name))
        for e in root.iterdir():
            e.rename(dest / e.name)
        root.rmdir()
    return dest


def materialize(t: Target, project: str, ref: str | None = None) -> Path | None:
    """Manba kodi papkasi: source — o'zi, git — klon, archive — ochilgan nusxa; boshqalar — None."""
    if t.kind == "source":
        return Path(t.location)
    if t.kind == "git":
        return clone(t.location, sources_dir(project) / t.name, ref)
    if t.kind == "archive":
        return unpack(Path(t.location), sources_dir(project) / t.name)
    return None


def ensure(repo, project: str) -> str:
    """Konfiguratsiyadagi git/arxiv manba papkasi yo'q bo'lsa — qayta oladi. Xato matni yoki ""."""
    if not repo.origin_kind or Path(repo.path).is_dir():
        return ""
    try:
        if repo.origin_kind == "git":
            clone(repo.origin, Path(repo.path), repo.ref or None)
        else:
            unpack(Path(repo.origin).expanduser(), Path(repo.path))
    except (TargetError, OSError) as e:
        return str(e)
    return ""
