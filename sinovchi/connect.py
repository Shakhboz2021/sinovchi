"""Yordamchiga ulash yo'riqnomasi: `assistants.toml` dan aniq buyruq yoki sozlama. Begona sozlama fayliga hech narsa yozilmaydi."""
import json
import shlex
import shutil
import tomllib
from pathlib import Path

from . import mcp


def load() -> list:
    return tomllib.loads((Path(__file__).parent / "assistants.toml").read_text(encoding="utf-8"))["assistant"]


def server() -> list:
    return [*mcp.command(), "mcp"]


def snippet() -> str:
    cmd = server()
    return json.dumps({"mcpServers": {"sinovchi": {"type": "stdio", "command": cmd[0], "args": cmd[1:]}}}, ensure_ascii=False, indent=2)


def table() -> list:
    """[{id, name, local, installed, command | file + config | via}] — ilova va skriptlar uchun ham."""
    out = []
    for a in load():
        x = {"id": a["id"], "name": a["name"], "local": a.get("local", False), "installed": bool(shutil.which(a["bin"])), "doc": a["doc"]}
        if "add" in a:
            x["command"] = shlex.join([*a["add"], *server()])
        elif "file" in a:
            x["file"], x["config"] = a["file"], snippet()
        else:
            x["via"] = {i: a["launch"].format(id=i) for i in a["via"]}
            x["pipe"] = f"sinovchi brief -p <loyiha> | {a['pipe']}"
        x.update({k: a[k] for k in ("check", "note") if k in a})
        out.append(x)
    return out


def text(x: dict) -> str:
    L = [f"{x['name']}" + (" (lokal model)" if x["local"] else "") + ("" if x["installed"] else " — bu kompyuterda topilmadi")]
    if "command" in x:
        L += ["  Terminalda bir marta:", f"    {x['command']}"]
    elif "config" in x:
        L += [f"  Shu joyga qo'shing: {x['file']}  (ichida boshqa server bo'lsa, faqat «sinovchi» bo'limini)"] + ["    " + s for s in x["config"].splitlines()]
    else:
        L += ["  Shulardan biriga ulang, keyin modelni o'sha orqali oching:"] + [f"    {i}: {c}" for i, c in x["via"].items()]
        L += ["  Asbob chaqira olmaydigan model uchun qisqa matn:", f"    {x['pipe']}"]
    if "check" in x:
        L.append(f"  Tekshirish: {x['check']}")
    if "note" in x:
        L.append(f"  Eslatma: {x['note']}")
    return "\n".join(L + [f"  Hujjat: {x['doc']}"])
