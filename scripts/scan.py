"""Push oldidan izlar skaneri: repo fayllarida va commit xabarlarida avtomatik yozuv izlari, sirlar
va shaxsiy ma'lumot qolmaganini tekshiradi. Topilma bo'lsa chiqish kodi 1.

Tekshirilgan loyihalar ma'lumoti ham qidiriladi: nomlar shu kompyuterdagi Sinovçi sozlamasidan olinadi, repo'da saqlanmaydi. Hali
yuborilmagan har commit'ning o'zi ham qaraladi — keyingi commit'da o'chirilgan nom tarixda qolib ketmasin.

Ishlatish: python3 scripts/scan.py [repo] [--projects]      (--projects — faqat loyiha ma'lumoti)
Push oldidan o'zi yurishi uchun: git config core.hooksPath scripts/hooks
Testlardagi sintetik qiymatlar «sintetik» izohi bor qatorlarda yoki fixtures/ ichida ruxsat etiladi.
"""
import re
import subprocess
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sinovchi import paths  # noqa: E402
from sinovchi.redact import findings  # noqa: E402

# So'zlar bo'lak-bo'lak yozilgan — skaner o'zini topmasin.
_WORDS = ["cl" + "aude", "anth" + "ropic", "co-author" + "ed-by", "chat" + "gpt", "open" + "a" + "i",
          "generated " + "by", "copi" + "lot"]
TRACE_RX = re.compile(r"(?i)\b(" + "|".join(re.escape(w) for w in _WORDS) + r")\b|(?-i:\bA" + r"I\b)")
# Ulash ro'yxatida mahsulot nomi bo'lmasa iloji yo'q: faqat shu faylda va faqat nomlar. Mualliflik iborasi u yerda ham topiladi.
NAMES_OK = "sinovchi/assistants.toml"
AUTHOR_RX = re.compile(r"(?i)\b(" + "|".join(re.escape(w) for w in _WORDS if "-" in w or " " in w) + r")\b")
SKIP_SUFFIX = {".png", ".jpg", ".jpeg", ".gif", ".mp4", ".webm", ".ico", ".pdf", ".zip"}


def tracked_files(repo: Path) -> list:
    p = subprocess.run(["git", "-C", str(repo), "ls-files", "-co", "--exclude-standard", "-z"],
                       capture_output=True, check=True)
    return [repo / f for f in p.stdout.decode().split("\0") if f]


def scan(repo: Path) -> list:
    hits = []
    for f in tracked_files(repo):
        if f.suffix in SKIP_SUFFIX or not f.is_file():
            continue
        rel = f.relative_to(repo)
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        synthetic_ok = "fixtures" in rel.parts or rel.parts[0] == "tests"
        for n, line in enumerate(lines, 1):
            if (AUTHOR_RX if rel.as_posix() == NAMES_OK else TRACE_RX).search(line):
                hits.append(f"{rel}:{n}: iz so'zi")
            kinds = findings(line)
            if kinds and not (synthetic_ok and ("sintetik" in line.lower() or "fixtures" in rel.parts
                                               or _near_synthetic(lines, n))):
                hits.append(f"{rel}:{n}: shaxsiy ma'lumot/sir naqshi ({', '.join(kinds)})")
    log = subprocess.run(["git", "-C", str(repo), "log", "--format=%H%n%an <%ae>%n%B%n--"],
                         capture_output=True, text=True)
    if log.returncode == 0:
        for block in log.stdout.split("\n--\n"):
            if TRACE_RX.search(block):
                hits.append(f"commit {block[:10]}: iz so'zi")
    return hits


# Yo'l va modul nomida ko'p uchraydigan umumiy so'zlar: loyihani tanitmaydi
COMMON = set("dev src app apps mobile android ios web api backend frontend server client core common shared features feature platform desktop desktop_macos "
             "projects project repos repo work workspace test tests lib libs modules module services service main master code documents desktop downloads".split())


def project_terms(repo: Path) -> set:
    """Shu kompyuterda ulangan begona loyihalarni tanitadigan nomlar: loyiha, repo va papka nomlari."""
    out, own = set(), repo.resolve()
    home = Path.home().parts
    for f in sorted((paths.config_dir() / "projects").glob("*.toml")):
        try:
            d = tomllib.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        repos = d.get("repos", {})
        dirs = [Path(str(r.get("path", ""))) for r in repos.values() if isinstance(r, dict)]
        if any(p == own or own in p.parents or p in own.parents for p in (d.resolve() for d in dirs)):
            continue                                              # Sinovçi'ning o'zi
        names = {f.stem, str(d.get("project", {}).get("name", "")), *repos}
        for key in repos:
            names.update(x for x in re.split(r"[-_ ]", key) if x.isupper())
        for p in dirs:
            names.update(p.parts[len(home):] if p.parts[:len(home)] == home else p.parts[1:])
        out.update(n for n in names if len(n) > 2 and not n.isdigit() and n.lower() not in COMMON)
    ours = {own.name.lower(), own.parent.name.lower()} | {p.name.lower() for p in (Path(__file__).resolve().parent.parent / "adapters").glob("*") if p.is_dir()}      # o'z nomi va plaginlar
    return {n for n in out if n.lower() not in ours}


def project_hits(repo: Path, authors: bool = True) -> list:
    terms = project_terms(repo)
    if not terms:
        return []
    rx = re.compile(r"(?i)(?<![^\W_])(?:" + "|".join(r"[-_ ]?".join(map(re.escape, re.split(r"[-_ ]", t))) for t in sorted(terms, key=len, reverse=True)) + r")(?![^\W_])")
    hits = []
    for f in tracked_files(repo):
        rel = f.relative_to(repo).as_posix()
        if rx.search(rel):
            hits.append(f"{rel}: fayl nomida tekshirilgan loyiha nomi")
        if f.suffix in SKIP_SUFFIX or not f.is_file():
            continue
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        hits += [f"{rel}:{n}: tekshirilgan loyiha nomi ({m[0]})" for n, line in enumerate(lines, 1) if (m := rx.search(line))]
    log = subprocess.run(["git", "-C", str(repo), "log", "HEAD", "--not", "--remotes", "-p", "--no-color", "--format=\x01%h%n" + ("%ae%n" if authors else "") + "%B"],
                         capture_output=True, text=True, errors="replace")
    for block in log.stdout.split("\x01")[1:] if log.returncode == 0 else []:
        sha, _, body = block.partition("\n")
        if m := next((m for x in body.splitlines() if not x.startswith("-") and (m := rx.search(x))), None):
            hits.append(f"commit {sha}: yuborilmagan commit ichida tekshirilgan loyiha nomi ({m[0]})")
    return hits


def _near_synthetic(lines, n, span=12):
    """Test faylida «sintetik» izohi yaqin (yuqorida) bo'lsa — sintetik qiymatlar bloki."""
    lo = max(0, n - 1 - span)
    return any("sintetik" in x.lower() for x in lines[lo:n])


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--projects"]
    root = Path(args[0] if args else ".").resolve()
    only = "--projects" in sys.argv
    found = ([] if only else scan(root)) + project_hits(root, authors=not only)
    print(*found, sep="\n") if found else print("izlar skaneri: 0 topilma")
    sys.exit(1 if found else 0)
