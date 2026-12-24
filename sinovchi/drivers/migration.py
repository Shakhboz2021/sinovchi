"""Baza migratsiyalari (`db.migration`): fayllar o'qiladi, bazaga ulanilmaydi.

SQL (Flyway, Prisma, golang-migrate, oddiy `migrations/`), Django, Alembic, Rails. Orqaga qaytarish (undo, down) qismi hisobga olinmaydi.
"""
import re
import subprocess
from pathlib import Path

from .anyinput import TEXT_LIMIT, _each, is_sample, list_files, rel

FLYWAY = re.compile(r"^V(\d+(?:[._]\d+)*)__.+\.sql$")
NUMBERED = re.compile(r"^(\d{3,})[_-].+\.sql$")
IN_DIR = re.compile(r"(^|/)(?:migrations?|db/migrate|changelogs?|flyway|alembic/versions|versions)/", re.I)
UNDO = re.compile(r"^U\d.*__|[._-](?:down|undo|rollback)\.sql$|^down\.sql$", re.I)
NAME = r"(?:IF\s+(?:NOT\s+)?EXISTS\s+)?(?:ONLY\s+)?[\"`\[]?([\w.$]+(?:[\"`\]]?\.[\"`\[]?[\w$]+)?)"
PG = re.compile(r"\b(?:jsonb|timestamptz|bigserial|serial|plpgsql|bytea|CONCURRENTLY)\b|::\w|\$\$", re.I)


def is_migration(r: str) -> bool:
    name = r.rsplit("/", 1)[-1]
    if name.endswith(".sql"):
        return not UNDO.search(name) and bool(FLYWAY.match(name) or IN_DIR.search(r))
    if name.endswith(".py"):
        return bool(re.search(r"(^|/)migrations/\d{4}_\w+\.py$|(^|/)(?:alembic|migrations)/versions/\w+\.py$", r))
    return bool(re.search(r"(^|/)db/migrate/\d+_\w+\.rb$", r))


def clean(text: str) -> str:
    """Izoh, matn va funksiya tanasi o'rniga bo'shliq: qator raqamlari saqlanadi."""
    pat = r"--[^\n]*|/\*.*?\*/|'(?:''|[^'])*'|(\$\w*\$).*?\1"
    return re.sub(pat, lambda m: re.sub(r"[^\n]", " ", m[0]) if m[0][0] != "'" else "'" + re.sub(r"[^\n]", " ", m[0][1:-1]) + "'", text, flags=re.S)


def _table(s: str) -> str:
    return re.sub(r"[\"`\[\]]", "", s).lower().rsplit(".", 1)[-1]


def _split(s: str) -> list:
    """Vergul bo'yicha, qavs ichidagisi hisobga olinmaydi."""
    depth, out = 0, [""]
    for ch in s:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            out.append("")
        else:
            out[-1] += ch
    return [x.strip() for x in out]


def _actions(s: str) -> list:
    """ALTER TABLE amallari; Oracle yozuvi `ADD (a INT, CONSTRAINT …)`, `DROP (a, b)` ham alohida amallarga ajraladi."""
    out = []
    for a in _split(s):
        m = re.match(r"(ADD|DROP)(?: COLUMNS?)? ?\((.*)\)$", a, re.I)
        out += [f"{m[1]} {x}" for x in _split(m[2])] if m else [a]
    return out


def sql(text: str, postgres: bool) -> list:
    out, made, pos, code = [], set(), 0, clean(text)
    for st in code.split(";"):
        line = code.count("\n", 0, pos + len(st) - len(st.lstrip())) + 1
        pos += len(st) + 1
        s = re.sub(r"\s+", " ", st).strip()

        def add(rule, msg):
            out.append(("warning", rule, line, msg))
        m = re.match(rf"CREATE (?:TEMP(?:ORARY)? |UNLOGGED |GLOBAL )*TABLE {NAME}", s, re.I)
        if m:
            made.add(_table(m[1]))
            continue
        m = re.match(rf"DROP TABLE {NAME}", s, re.I)
        if m and _table(m[1]) not in made:
            add("malumot-yoqoladi", f"DROP TABLE {m[1]}: jadval ma'lumoti bilan o'chadi. Avval zaxira nusxa oling")
        elif re.match(r"DROP (?:SCHEMA|DATABASE)\b", s, re.I):
            add("malumot-yoqoladi", "butun sxema yoki baza o'chiriladi")
        m = re.match(rf"TRUNCATE (?:TABLE )?{NAME}", s, re.I)
        if m and _table(m[1]) not in made:
            add("malumot-yoqoladi", f"TRUNCATE {m[1]}: jadval tozalanadi")
        m = re.match(rf"(DELETE FROM|UPDATE) {NAME}", s, re.I)
        if m and not re.search(r"\b(?:WHERE|JOIN|USING|LIMIT)\b", s, re.I) and _table(m[2]) not in made:
            add("shartsiz-ozgarish", f"{m[1].upper()} {m[2]}: WHERE yo'q, hamma yozuvga tegadi")
        m = re.match(rf"ALTER TABLE {NAME}(.*)", s, re.I)
        if m and _table(m[1]) not in made:
            for a in _actions(m[2]):
                if re.match(r"DROP (?:COLUMN\b|(?!CONSTRAINT|INDEX|KEY|PRIMARY|FOREIGN|DEFAULT|CHECK|PARTITION|NOT)[\"`\w])", a, re.I):
                    add("malumot-yoqoladi", f"{m[1]}: ustun ma'lumoti bilan o'chadi, eski versiyadagi kod ham yiqiladi")
                elif re.match(r"ADD (?!CONSTRAINT|INDEX|KEY|PRIMARY|FOREIGN|UNIQUE|CHECK|PARTITION)", a, re.I) and re.search(r"\bNOT NULL\b", a, re.I) \
                        and not re.search(r"\b(?:DEFAULT|GENERATED|IDENTITY|AUTO_INCREMENT|\w*SERIAL)\b", a, re.I):
                    add("bosh-qiymatsiz", f"{m[1]}: NOT NULL ustun DEFAULT'siz qo'shiladi, jadvalda yozuv bo'lsa migratsiya yiqiladi")
                elif postgres and re.match(r"ALTER (?:COLUMN )?\S+ (?:SET DATA )?TYPE\b", a, re.I):
                    add("jadval-qulfi", f"{m[1]}: ustun turi almashadi, jadval qayta yozilguncha qulflanishi mumkin")
        m = re.match(rf"CREATE (?:UNIQUE )?INDEX (?!CONCURRENTLY).*?\bON {NAME}", s, re.I)
        if m and postgres and _table(m[1]) not in made:
            add("jadval-qulfi", f"{m[1]}: indeks CONCURRENTLY'siz yaratiladi, tugaguncha jadvalga yozib bo'lmaydi")
    return out


CODE = {".py": ((r"\b(?:migrations\.(?:DeleteModel|RemoveField)|op\.drop_(?:table|column))\s*\(", "malumot-yoqoladi", "jadval yoki ustun ma'lumoti bilan o'chadi"),),
        ".rb": ((r"^\s*(?:drop_table|remove_columns?)\b", "malumot-yoqoladi", "jadval yoki ustun ma'lumoti bilan o'chadi"),)}


def script(text: str, ext: str) -> list:
    text = re.split(r"(?m)^\s*def (?:downgrade|down)\b", text)[0]
    return [("warning", rule, n, msg) for n, x in enumerate(text.splitlines(), 1) if not x.lstrip().startswith("#") for pat, rule, msg in CODE[ext] if re.search(pat, x)]


def _git(root: Path, *args) -> str:
    p = subprocess.run(["git", "-C", str(root), "-c", "core.quotepath=false", *args], capture_output=True, text=True, errors="replace")
    return p.stdout if p.returncode == 0 else ""


def edited(root: Path, files: list) -> dict:
    """Qo'shilganidan keyin tahrirlangan versiyali migratsiyalar: {fayl: marta}. Bunday vosita checksum'ni solishtiradi."""
    names = {r for r in files if FLYWAY.match(r.rsplit("/", 1)[-1]) or r.endswith("/migration.sql")}
    if not names:
        return {}
    out = {}
    log = _git(root, "log", "--no-merges", "--diff-filter=M", "--relative", "--name-only", "--format=", "--", ".") + _git(root, "diff", "--relative", "--name-only", "--diff-filter=M", "HEAD")
    for r in log.splitlines():
        if r in names:
            out[r] = out.get(r, 0) + 1
    return out


def check(ctx):
    total = 0

    def one(root: Path):
        nonlocal total
        files = [f for f in list_files(root)[0] if f.is_file()]
        mine = {rel(f, root): f for f in files if is_migration(rel(f, root)) and not is_sample(rel(f, root)) and f.stat().st_size <= TEXT_LIMIT}
        texts = {r: f.read_text(encoding="utf-8", errors="replace") for r, f in mine.items()}
        build = [f for f in files if f.name in ("pom.xml", "build.gradle", "build.gradle.kts", "libs.versions.toml", "schema.prisma", "package.json", "go.mod", "pyproject.toml", "requirements.txt")]
        postgres = any(PG.search(t) for r, t in texts.items() if r.endswith(".sql")) \
            or any(re.search(r"postgres|\bpgx\b|psycopg|asyncpg", f.read_text(encoding="utf-8", errors="replace"), re.I) for f in build if f.stat().st_size <= TEXT_LIMIT)
        found, versions = [], {}
        for r, t in texts.items():
            ext = Path(r).suffix
            found += [(s, rule, f"{r}:{n}", msg) for s, rule, n, msg in (sql(t, postgres) if ext == ".sql" else script(t, ext))]
            d, _, name = r.rpartition("/")
            m = FLYWAY.match(name) or NUMBERED.match(name)
            if m:
                v = ".".join(str(int(x)) for x in re.split(r"[._]", m[1]))
                versions.setdefault((d, v), []).append(r)
        for (_, v), rs in versions.items():
            if len(rs) > 1:
                found.append(("error" if FLYWAY.match(rs[0].rsplit("/", 1)[-1]) else "warning", "takror-versiya", rs[1], f"{v}-versiya ikki faylda: {', '.join(rs)}"))
        for r, n in edited(root, list(texts)).items():
            found.append(("warning", "eski-ozgargan", r, f"qo'shilganidan keyin {n} marta tahrirlangan: qo'llangan bazada checksum mos kelmaydi. O'zgarishni yangi migratsiyaga yozing"))
        total += len(mine)
        return found, f"migratsiya {len(mine)}" + (", PostgreSQL" if postgres and mine else ""), len(mine)
    cases, msg = _each(ctx, one)
    if not total:
        return {"status": "not_applicable", "message": "migratsiya fayli topilmadi"}
    return cases, f"migratsiya {total}; {msg}"
