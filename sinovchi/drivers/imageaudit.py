"""Docker image auditi (`image.audit`): sozlamasi va tarixi o'qiladi. Konteyner ishga tushirilmaydi."""
import json
import re
import shutil
import subprocess

from .anyinput import PLACEHOLDER, human, scan_line, to_cases

SECRET_NAME = re.compile(r"(?i)(password|passwd|secret|token|api_?key|access_?key|private_?key)")
PORTS = {"22": "SSH", "23": "Telnet", "2375": "Docker API (shifrsiz)", "3306": "MySQL", "5432": "PostgreSQL", "6379": "Redis",
         "27017": "MongoDB"}


def _docker(*args, timeout=60):
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", f"vaqt tugadi ({timeout} s)")


def analyse(name: str, d: dict, history: list) -> tuple:
    c = d.get("Config") or {}
    found = []
    user = (c.get("User") or "").split(":")[0]
    if user in ("", "0", "root"):
        found.append(("warning", "root", name, "jarayon root nomidan ishlaydi — Dockerfile'ga USER qo'shing"))
    for e in c.get("Env") or []:
        k, _, v = e.partition("=")
        if v and (scan_line(v, generic=False) or (SECRET_NAME.search(k) and len(v) >= 6 and not PLACEHOLDER.search(v)
                                                  and not v.startswith("/"))):
            found.append(("error", "env-sir", f"{name} ENV {k}", "sir image ichiga yozilgan — image'ni olgan har kim ko'radi"))
    for i, h in enumerate(history, 1):
        if scan_line(h, generic=False):
            found.append(("error", "tarixda-sir", f"{name} qatlam {i}", "docker history'da token ko'rinadi — BuildKit secret ishlating"))
    for p in c.get("ExposedPorts") or {}:
        num = p.split("/")[0]
        if num in PORTS:
            found.append(("warning", "port", f"{name}:{num}", f"{PORTS[num]} porti ochiq deb e'lon qilingan"))
    if not c.get("Healthcheck"):
        found.append(("info", "healthcheck", name, "HEALTHCHECK yo'q"))
    if ":" not in name.split("/")[-1] or name.endswith(":latest"):
        found.append(("warning", "latest", name, "versiyasi qadalmagan — natija takrorlanmaydi"))
    size = d.get("Size") or 0
    if size > 1024 ** 3:
        found.append(("warning", "hajm", name, f"{human(size)} — 1 GB dan katta"))
    info = (f"{name}: {d.get('Os')}/{d.get('Architecture')}, {human(size)}, qatlamlar: "
            f"{len((d.get('RootFS') or {}).get('Layers') or [])}, yaratilgan: {(d.get('Created') or '')[:10]}")
    return found, info


def check(ctx):
    names = [ctx.repo] if ctx.repo else [n for n, t in ctx.targets.items() if t["kind"] == "image"]
    if not names:
        return [], "[targets] da Docker image yo'q"
    if not shutil.which("docker"):
        return {"status": "not_applicable", "message": "docker topilmadi — image tekshirilmadi"}
    if _docker("info", timeout=20).returncode != 0:
        return {"status": "not_applicable", "message": "Docker ishlamayapti (daemon) — image tekshirilmadi"}
    found, infos = [], []
    for n in names:
        img = ctx.targets[n]["location"]
        if img.startswith("-"):
            found.append(("error", "nom", n, "image nomi noto'g'ri"))
            continue
        p = _docker("image", "inspect", img)
        if p.returncode != 0:
            pull = _docker("pull", "--quiet", img, timeout=900)
            if pull.returncode != 0:
                found.append(("error", "olinmadi", img, (pull.stderr.strip().splitlines() or ["docker pull xato"])[-1]))
                continue
            p = _docker("image", "inspect", img)
        h = _docker("history", "--no-trunc", "--format", "{{.CreatedBy}}", img)
        got, info = analyse(img, json.loads(p.stdout)[0], h.stdout.splitlines())
        ctx.covers += ["CWE-250", "CWE-526"] + (["CWE-538"] if h.returncode == 0 else [])
        found += got
        infos.append(info)
    return to_cases(found, "\n".join(infos), ctx.fail_on)
