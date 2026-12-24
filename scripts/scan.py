"""Push oldidan izlar skaneri: repo fayllarida va commit xabarlarida avtomatik yozuv izlari, sirlar
va shaxsiy ma'lumot qolmaganini tekshiradi. Topilma bo'lsa chiqish kodi 1.

Ishlatish: python3 scripts/scan.py [repo]
Testlardagi sintetik qiymatlar «sintetik» izohi bor qatorlarda yoki fixtures/ ichida ruxsat etiladi.
"""
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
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


def _near_synthetic(lines, n, span=12):
    """Test faylida «sintetik» izohi yaqin (yuqorida) bo'lsa — sintetik qiymatlar bloki."""
    lo = max(0, n - 1 - span)
    return any("sintetik" in x.lower() for x in lines[lo:n])


if __name__ == "__main__":
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    found = scan(root)
    print(*found, sep="\n") if found else print("izlar skaneri: 0 topilma")
    sys.exit(1 if found else 0)
