"""Server sozlamalari (`sec.infra`): Dockerfile, compose, Kubernetes, GitHub Actions. Hech narsa yurmaydi, fayl o'qiladi.

Raqamlar: CIS Docker Benchmark 1.6.0, CWE; Kubernetes uchun Pod Security Standards; Actions uchun GitHub'ning «Secure use» qo'llanmasi.
YAML to'liq tahlil qilinmaydi: qatorlar chekinishiga qarab yo'lga aylantiriladi (langar va shablonlar ochilmaydi). Sir qiymati yozilmaydi.
"""
import re
from pathlib import Path

from ..standards import INFRA
from .anyinput import TEXT_LIMIT, _each, is_env, is_sample, list_files, rel, to_cases

DOCKER = re.compile(r"^(?:Dockerfile|Containerfile)(?:\..+)?$|\.dockerfile$", re.I)
COMPOSE = re.compile(r"^(?:docker-)?compose(?:[.-].+)?\.ya?ml$", re.I)
SECRET_NAME = re.compile(r"(?:passw(?:or)?d|passwd|secret|token|api_?key|access_?key|private_?key|credentials?)(?!.*(?:_file|_path|_url|_name|_ttl|_expir\w*|_length)$)", re.I)
OPEN_NAME = re.compile(r"(?:type|provider|host(?:name)?|port|db|database|db_?name|scheme|region)", re.I)      # k8s Secret'da turadigan, lekin sir bo'lmagan maydonlar
CI_VALUE = re.compile(r"(?:postgres|password|passw?|root|test\w*|mysql|admin|secret|ci)", re.I)                   # CI'da bir martalik baza uchun odatiy qiymat
DATA_PORTS = {"5432": "PostgreSQL", "3306": "MySQL", "1433": "SQL Server", "1521": "Oracle", "27017": "MongoDB", "6379": "Redis", "9200": "Elasticsearch",
              "5672": "RabbitMQ", "9092": "Kafka", "11211": "Memcached", "2375": "Docker API"}
HOST_DIRS = {"/", "/boot", "/dev", "/etc", "/lib", "/proc", "/sys", "/usr"}                 # CIS 5.6 ro'yxati
CAPS = {"ALL": "error", "SYS_ADMIN": "error", "SYS_MODULE": "error", "NET_ADMIN": "warning", "SYS_PTRACE": "warning", "SYS_RAWIO": "warning", "DAC_READ_SEARCH": "warning"}
WORKLOADS = {"Pod", "Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job", "CronJob"}
# GitHub: hujumchi yozishi mumkin bo'lgan qiymatlar
UNTRUSTED = re.compile(r"\$\{\{[^}]*\bgithub\.(?:head_ref|event\.(?:issue\.(?:title|body)|pull_request\.(?:title|body|head\.(?:ref|label|repo\.default_branch))"
                       r"|(?:comment|review|review_comment|discussion)\.(?:title|body)|pages\b[^}]*page_name|head_commit\.(?:message|author\.(?:email|name))"
                       r"|commits\b[^}]*(?:message|author\.(?:email|name))|workflow_run\.(?:head_branch|head_commit\.message)))\b")
PIPE_SH = re.compile(r"\b(?:curl|wget)\b[^|;&]*\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b")


def _unquote(v: str) -> str:
    v = v.strip()
    return v[1:-1] if len(v) > 1 and v[0] == v[-1] and v[0] in "\"'" else v


def _literal(v: str) -> bool:
    """Haqiqiy qiymatmi: o'zgaruvchi, shablon yoki bo'sh emas."""
    v = _unquote(v)
    return bool(v) and not re.search(r"\$|\{\{|^<.*>$|^(?:true|false|null|~|\d{1,2})$", v)


def walk(text: str):
    """YAML → (hujjat raqami, qator, yo'l, qiymat). Ro'yxat bandi yo'lda «-N» bo'lib turadi; blok matn (`|`, `>`) qatorma-qator keladi."""
    doc, stack, items, block = 0, [], {}, None
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.expandtabs(2)
        body = line.strip()
        ind = len(line) - len(line.lstrip())
        if block is not None:
            if not body or ind > block[0]:
                if body:
                    yield doc, n, block[1], body
                continue
            block = None
        if not body or body.startswith(("#", "{{", "%")):
            continue
        if re.match(r"---(\s|$)", line):
            doc, stack, items = doc + 1, [], {}
            continue
        while body.startswith("- ") or body == "-":
            while stack and (stack[-1][0] > ind or stack[-1][0] == ind and stack[-1][1].startswith("-")):
                stack.pop()
            key = (doc, ind, tuple(k for _, k in stack))
            items[key] = items.get(key, -1) + 1
            stack.append((ind, f"-{items[key]}"))
            rest = body[1:]
            ind += 1 + len(rest) - len(rest.lstrip())
            body = rest.strip()
        if not body:
            continue
        m = re.match(r"(\"[^\"]*\"|'[^']*'|[^\s:{\[\"'#][^:#]*?)\s*:(?:\s+(.*))?$", body)
        if m:
            while stack and stack[-1][0] >= ind:
                stack.pop()
            key, value = _unquote(m[1]), re.sub(r"\s+#.*$", "", m[2] or "")
            value = re.sub(r"^[&!]\S+\s*", "", value)
            path = tuple(k for _, k in stack) + (key,)
            if re.match(r"[|>][+-]?\d*$", value):
                block = (ind, path)
                continue
            stack.append((ind, key))
            yield doc, n, path, value
        else:
            yield doc, n, tuple(k for _, k in stack), re.sub(r"\s+#.*$", "", body)


def _flow(v: str) -> list:
    return [_unquote(x) for x in v.strip().strip("[]").split(",") if x.strip()]


def _loose_image(img: str) -> bool:
    """Teg yo'q yoki latest: ertaga boshqa narsa keladi."""
    img = _unquote(img)
    if not img or "@sha256:" in img or "$" in img or "{{" in img or img == "scratch":
        return False
    tag = img.rsplit("/", 1)[-1].partition(":")[2]
    return tag in ("", "latest")


# --- Dockerfile ---

def _instructions(text: str):
    """(qator, buyruq, argument) — davomli qatorlar birlashgan."""
    start, buf, heredoc = 0, "", None
    for n, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if heredoc:
            if s == heredoc:
                heredoc = None
                yield start, *_split(buf)
                buf = ""
            else:
                buf += "\n" + s
            continue
        if not s or s.startswith("#"):
            continue
        start = start if buf else n
        buf += (" " if buf else "") + s.removesuffix("\\").strip()
        h = re.search(r"<<-?[\"']?(\w+)", s)
        if h and re.match(r"(?i)(run|copy|add)\b", buf):
            heredoc = h[1]
        elif not s.endswith("\\"):
            yield start, *_split(buf)
            buf = ""
    if buf:
        yield start, *_split(buf)


def _split(s: str) -> tuple:
    a = s.split(None, 1)
    return a[0].upper(), a[1] if len(a) > 1 else ""


def dockerfile(text: str) -> list:
    out, stages, cur, args = [], {}, None, set()
    for n, op, arg in _instructions(text):
        if op == "ARG" and cur is None:
            args.add(arg.split("=")[0])
        if op == "FROM":
            words = [w for w in arg.split() if not w.startswith("--")]
            img = words[0] if words else ""
            parent = stages.get(img.lower())
            cur = {"line": n, "user": parent["user"] if parent else ("nonroot" if re.search(r":(?:.*-)?nonroot", img) else None), "image": img}
            stages[words[2].lower() if len(words) > 2 and words[1].lower() == "as" else f"#{n}"] = cur
            if not parent and _loose_image(img):
                out.append(("warning", "docker-teg", n, f"asos obraz aniq versiyasiz ({img}): teg yoki sha256 yozing"))
        elif op == "USER" and cur:
            cur["user"], cur["line"] = arg.split(":")[0].strip(), n
        elif op in ("ENV", "ARG"):
            pairs = re.findall(r"([\w.-]+)=(\"[^\"]*\"|'[^']*'|\S*)", arg) or ([tuple(arg.split(None, 1))] if op == "ENV" and len(arg.split(None, 1)) == 2 else [])
            for k, v in pairs:
                if SECRET_NAME.search(k) and _literal(v):
                    out.append(("error", "docker-sir", n, f"{op} {k}: maxfiy qiymat obraz ichida qoladi. Uni run'da bering yoki `RUN --mount=type=secret` ishlating"))
        elif op in ("ADD", "COPY"):
            src = [w for w in arg.split() if not w.startswith("--")][:-1]
            if any(is_env(Path(w)) for w in src):
                out.append(("error", "docker-sir", n, ".env fayli obrazga ko'chiriladi"))
            if op == "ADD" and src and "<<" not in arg:
                if any(re.match(r"https?://", w) for w in src):
                    if "--checksum" not in arg:
                        out.append(("warning", "docker-yuklama", n, "internetdan tekshiruvsiz fayl olinadi: `ADD --checksum=…` yozing"))
                elif not any(re.search(r"\.(?:tar|tgz|tbz2?|txz)(?:\.\w+)?$|^git@|\.git", w) or "$" in w for w in src):
                    out.append(("warning", "docker-add", n, "ADD o'rniga COPY yozing: ADD arxivni ochadi va URL'dan yuklaydi"))
        elif op == "RUN":
            if PIPE_SH.search(arg):
                out.append(("warning", "docker-yuklama", n, "yuklangan skript tekshirilmasdan yuritiladi (curl | sh)"))
            if re.search(r"\b(?:apt-get|apt)\s+(?:-\S+\s+)*update\b", arg) and not re.search(r"\b(?:apt-get|apt|aptitude)\s+(?:-\S+\s+)*(?:install|upgrade|dist-upgrade)\b", arg):
                out.append(("warning", "docker-update", n, "`update` alohida qatorda: kesh eskiradi, `install` bilan bitta RUN'ga yozing"))
        elif op == "EXPOSE" and re.search(r"(?:^|\s)22(?:/tcp)?(?:\s|$)", arg):
            out.append(("warning", "ssh-ichida", n, "konteynerda SSH porti ochiq"))
    if cur and (cur["user"] or "root") in ("root", "0"):
        out.append(("warning", "docker-root", cur["line"], "konteyner root nomidan yuradi: oxirgi bosqichga `USER <nom>` qo'shing"))
    return out


# --- compose va Kubernetes ---

def _mount(n, src: str) -> list:
    src = _unquote(src).rstrip("/") or ("/" if src.strip("\"' ") else "")
    if src.endswith("docker.sock"):
        return [("error", "docker-socket", n, "Docker soketi konteynerga berilgan: ichidagi kod butun serverni boshqara oladi")]
    if src in HOST_DIRS:
        return [("error" if src == "/" else "warning", "server-papkasi", n, f"serverning {src} papkasi konteynerga ulangan")]
    return []


def _caps(n, values) -> list:
    return [(CAPS[c], "ortiqcha-huquq", n, f"konteynerga {c} huquqi berilgan") for c in (v.upper().removeprefix("CAP_") for v in values) if c in CAPS]


def compose(text: str) -> list:
    rows = [(n, p, v) for _, n, p, v in walk(text) if len(p) >= 3 and p[0] == "services" or len(p) == 2 and p[0] == "services"]
    built = {p[1] for _, p, _ in rows if len(p) > 2 and p[2] == "build"}
    out = []
    for n, p, v in rows:
        if len(p) < 3:
            continue
        key, val = p[2], _unquote(v)
        if key == "privileged" and val == "true":
            out.append(("error", "imtiyozli", n, "privileged: konteyner serverda deyarli root huquqiga ega"))
        elif key in ("network_mode", "pid", "ipc", "uts", "userns_mode") and val == "host":
            out.append(("warning", f"host-{key.split('_')[0]}", n, f"{key}: host — konteyner serverdan ajratilmagan"))
        elif key == "cap_add":
            out += _caps(n, _flow(v))
        elif key == "security_opt" and "unconfined" in v:
            out.append(("warning", "himoya-ochirilgan", n, "seccomp yoki AppArmor himoyasi o'chirilgan (unconfined)"))
        elif key == "volumes":
            if len(p) == 4 and p[3].startswith("-") and ":" in val:
                out += _mount(n, val.split(":")[0])
            elif p[-1] == "source":
                out += _mount(n, val)
        elif key == "ports" and len(p) == 4 and p[3].startswith("-"):
            parts = val.split("/")[0].split(":")
            if len(parts) == 2 and parts[1] in DATA_PORTS:
                out.append(("warning", "ochiq-baza", n, f"{DATA_PORTS[parts[1]]} porti hamma tarmoqqa ochiq: `127.0.0.1:{val}` yozing yoki portni olib tashlang"))
        elif key == "environment" and len(p) == 4:
            k, x = (val.split("=", 1) + [""])[:2] if p[3].startswith("-") else (p[3], v)
            if SECRET_NAME.search(k) and _literal(x):
                out.append(("warning", "ochiq-sir", n, f"{k} qiymati faylda ochiq yozilgan: o'zgaruvchi yoki `secrets` ishlating"))
        elif key == "image" and len(p) == 3 and p[1] not in built and _loose_image(v):
            out.append(("warning", "docker-teg", n, f"obraz aniq versiyasiz ({val})"))
    return out


def kubernetes(text: str) -> list:
    docs = {}
    for d, n, p, v in walk(text):
        docs.setdefault(d, []).append((n, p, v))
    parts, out = re.split(r"(?m)^---.*$", text), []
    for d, rows in docs.items():
        kind = next((_unquote(v) for _, p, v in rows if p == ("kind",)), "")
        if not any(p == ("apiVersion",) for _, p, _ in rows):
            continue
        templated = "{{" in (parts[d] if d < len(parts) else text)
        if kind == "Secret":
            sealed = any("sops" == p[0] for _, p, _ in rows)
            out += [("error", "ochiq-sir", n, f"Secret ichidagi {p[1]} faylda turibdi: base64 shifrlash emas. Tashqi sir ombori yoki SealedSecret ishlating")
                    for n, p, v in rows if not sealed and len(p) == 2 and p[0] in ("data", "stringData") and _literal(v) and not OPEN_NAME.fullmatch(p[1])]
        if kind in ("Role", "ClusterRole"):
            for n, p, v in rows:
                if p[0] == "rules" and "verbs" in p and "*" in _flow(v):
                    res = [x for _, q, w in rows if q[:2] == p[:2] and "resources" in q for x in _flow(w)]
                    if "*" in res:
                        out.append(("warning", "k8s-hamma-huquq", n, "rolga hamma obyekt ustida hamma amal berilgan (*)"))
        if kind not in WORKLOADS:
            continue
        safe = False
        for n, p, v in rows:
            key, val = p[-1], _unquote(v)
            real = [x for x in p if not re.match(r"-\d+$", x)]
            if key == "privileged" and val == "true":
                out.append(("error", "imtiyozli", n, "privileged: konteyner serverda deyarli root huquqiga ega (Pod Security Standards: Baseline taqiqlaydi)"))
            elif key in ("hostNetwork", "hostPID", "hostIPC") and val == "true":
                out.append(("warning", {"hostNetwork": "host-network", "hostPID": "host-pid", "hostIPC": "host-ipc"}[key], n,
                            f"{key}: pod serverdan ajratilmagan (Pod Security Standards: Baseline taqiqlaydi)"))
            elif key == "allowPrivilegeEscalation" and val == "true":
                out.append(("warning", "huquq-oshirish", n, "jarayon o'z huquqini oshira oladi (Pod Security Standards: Restricted taqiqlaydi)"))
            elif key == "runAsNonRoot":
                safe |= val == "true"
            elif key == "runAsUser":
                safe |= val != "0"
            elif real[-2:] == ["capabilities", "add"]:
                out += _caps(n, _flow(v))
            elif real[-2:] == ["hostPath", "path"]:
                out += _mount(n, v)
            elif key == "type" and "seccompProfile" in p and val == "Unconfined":
                out.append(("warning", "himoya-ochirilgan", n, "seccomp himoyasi o'chirilgan (Unconfined)"))
            elif key == "image" and real[-2:-1] and real[-2] in ("containers", "initContainers") and _loose_image(v):
                out.append(("warning", "docker-teg", n, f"obraz aniq versiyasiz ({val})"))
            elif key == "value" and "env" in p:
                name = next((_unquote(w) for _, q, w in rows if q == (*p[:-1], "name")), "")
                if SECRET_NAME.search(name) and _literal(v):
                    out.append(("error", "ochiq-sir", n, f"{name} qiymati faylda ochiq yozilgan: `secretKeyRef` ishlating"))
        first = next((n for n, p, _ in rows if p[-1] == "containers"), None)
        if first and not templated:
            if not safe:
                out.append(("warning", "k8s-root", first, "root taqiqlanmagan: `runAsNonRoot: true` yozing (Pod Security Standards: Restricted)"))
            if not any("limits" in p and p[-1] == "memory" for _, p, _ in rows):
                out.append(("warning", "xotira-chegarasiz", first, "xotira chegarasi yo'q: bitta pod butun serverni band qilishi mumkin"))
    return out


# --- GitHub Actions ---

def workflow(text: str) -> list:
    rows, out = [(n, p, v) for _, n, p, v in walk(text)], []
    risky = any(p[0] in ("on", "true") and re.search(r"\b(?:pull_request_target|workflow_run)\b", " ".join(p) + " " + v) for _, p, v in rows)
    for n, p, v in rows:
        key = p[-1]
        if (key == "run" or key == "script" and "with" in p) and "steps" in p:
            if UNTRUSTED.search(v):
                out.append(("error", "actions-inyeksiya", n, "begona odam yozgan matn (sarlavha, izoh, branch nomi) buyruqqa qo'yilgan: qiymatni `env:` orqali bering"))
            if PIPE_SH.search(v):
                out.append(("warning", "docker-yuklama", n, "yuklangan skript tekshirilmasdan yuritiladi (curl | sh)"))
        elif key == "ref" and "with" in p and risky and re.search(r"head\.(?:sha|ref)|head_ref|head_sha|head_branch|refs/pull/", v):
            out.append(("error", "actions-begona-kod", n, "maxfiy qiymatlarga ega ish begona pull request kodini oladi (pull_request_target yoki workflow_run)"))
        elif key == "uses" and "@" in v:
            name, _, ref = _unquote(v).partition("@")
            if not name.startswith(("./", "docker://")) and name.split("/")[0] not in ("actions", "github") and not re.fullmatch(r"[0-9a-f]{40}", ref.split()[0] if ref else ""):
                out.append(("warning", "actions-versiya", n, f"{name}@{ref}: tegni egasi almashtira oladi, to'liq commit SHA yozing"))
        elif key == "permissions" and _unquote(v) == "write-all":
            out.append(("warning", "actions-huquq", n, "permissions: write-all — ishga kerakli huquqlarnigina bering"))
        elif len(p) >= 2 and p[-2] == "env" and SECRET_NAME.search(key) and _literal(v) and _unquote(v).lower() not in ("yes", "no"):
            out.append(("info" if "services" in p and CI_VALUE.fullmatch(_unquote(v)) else "error", "ochiq-sir", n, f"{key} qiymati faylda ochiq yozilgan: `secrets` ishlating"))
    if rows and not any("permissions" in p for _, p, _ in rows):
        out.append(("info", "actions-huquq", 1, "`permissions` yozilmagan: huquqlar repo sozlamasidan olinadi"))
    return out


def kind_of(r: str, text) -> tuple:
    """(nomi, tekshiruvchi) yoki (None, None). text — matnni o'qiydi."""
    name = r.rsplit("/", 1)[-1]
    if DOCKER.search(name) and not name.lower().endswith((".md", ".dockerignore")):
        return "Dockerfile", dockerfile
    if not name.endswith((".yml", ".yaml")):
        return None, None
    if re.search(r"(^|/)\.github/workflows/[^/]+$", r):
        return "GitHub Actions", workflow
    if COMPOSE.match(name):
        return "compose", compose
    t = text()
    if re.search(r"(?m)^apiVersion:", t) and re.search(r"(?m)^kind:", t):
        return "Kubernetes", kubernetes
    return None, None


FAMILY = {"Dockerfile": ("docker-",), "compose": ("imtiyozli", "docker-socket", "host-", "ochiq-", "ortiqcha-huquq", "server-papkasi", "docker-teg"),
          "Kubernetes": ("imtiyozli", "docker-socket", "host-network", "host-pid", "host-ipc", "ochiq-sir", "k8s-", "xotira", "huquq-", "ortiqcha-huquq", "server-papkasi"),
          "GitHub Actions": ("actions-", "ochiq-sir")}


def check(ctx):
    seen = {}

    def one(root: Path):
        found, count = [], {}
        files, _ = list_files(root)
        for f in files:
            r = rel(f, root)
            if is_env(f) or not f.is_file() or f.stat().st_size > TEXT_LIMIT:
                continue
            name, fn = kind_of(r, lambda f=f: f.read_text(encoding="utf-8", errors="replace"))
            if not fn:
                continue
            count[name] = count.get(name, 0) + 1
            down = {"error": "warning", "warning": "info", "info": "info"} if is_sample(r) else {}
            found += [(down.get(s, s), rule, f"{r}:{n}", msg) for s, rule, n, msg in fn(f.read_text(encoding="utf-8", errors="replace"))]
        for k, v in count.items():
            seen[k] = seen.get(k, 0) + v
        return found, ", ".join(f"{k} {v}" for k, v in count.items()) or "sozlama fayli yo'q", sum(count.values())
    cases, msg = _each(ctx, one)
    if not seen:
        return {"status": "not_applicable", "message": "Dockerfile, compose, Kubernetes yoki GitHub Actions fayli yo'q"}
    ctx.covers += [x for k in seen for rule, refs in INFRA.items() if rule.startswith(FAMILY[k]) for x in refs]
    return cases, ", ".join(f"{k} {v}" for k, v in seen.items()) + f"; {msg}"
