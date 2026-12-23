"""Binary auditi (`bin.audit`): Mach-O, ELF, PE va skriptlar — ishga tushirmasdan, faylning o'zini o'qib.

Arxitektura, himoya bayroqlari (PIE, NX, RELRO, ASLR), imzo (macOS'da codesign), kutubxonalar va ichidagi token naqshlari.
"""
import plistlib
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

from .anyinput import human, scan_line, to_cases

READ_LIMIT = 400 * 1024 ** 2
CPU = {0x01000007: "x86_64", 0x0100000C: "arm64", 7: "i386", 12: "arm", 0x0200000C: "arm64_32"}
ELF_CPU = {3: "i386", 40: "arm", 62: "x86_64", 183: "arm64", 243: "riscv"}
PE_CPU = {0x14C: "i386", 0x8664: "x86_64", 0xAA64: "arm64"}


class BinError(Exception):
    pass


def _macho(b: bytes, off: int) -> dict:
    magic = struct.unpack_from("<I", b, off)[0]
    if magic not in (0xFEEDFACF, 0xFEEDFACE):
        raise BinError("Mach-O sarlavhasi noto'g'ri")
    cpu, _sub, ftype, ncmds, _size, flags = struct.unpack_from("<IIIIII", b, off + 4)
    p = off + (32 if magic == 0xFEEDFACF else 28)
    d = {"arch": CPU.get(cpu, hex(cpu)), "type": ftype, "pie": bool(flags & 0x200000), "execstack": bool(flags & 0x20000),
         "libs": [], "rpaths": [], "signed": False}
    for _ in range(min(ncmds, 10_000)):
        cmd, size = struct.unpack_from("<II", b, p)
        if size < 8:
            break
        c = cmd & 0x7FFFFFFF
        if c in (0xC, 0x18, 0x1F, 0x1C):                 # LOAD_DYLIB, WEAK, REEXPORT, RPATH
            s = p + struct.unpack_from("<I", b, p + 8)[0]
            name = b[s:p + size].split(b"\0")[0].decode("utf-8", "replace")
            d["rpaths" if c == 0x1C else "libs"].append(name)
        elif c == 0x1D:
            d["signed"] = True
        p += size
    return d


def macho(b: bytes) -> list:
    if b[:4] == b"\xca\xfe\xba\xbe":
        n = struct.unpack_from(">I", b, 4)[0]
        if n > 20:
            raise BinError("Java class fayli (Mach-O emas)")
        return [_macho(b, struct.unpack_from(">5I", b, 8 + i * 20)[2]) for i in range(n)]
    return [_macho(b, 0)]


def elf(b: bytes) -> dict:
    is64, en = b[4] == 2, "<" if b[5] == 1 else ">"
    etype, machine = struct.unpack_from(en + "HH", b, 16)
    if is64:
        phoff, (phsize, phnum) = struct.unpack_from(en + "Q", b, 32)[0], struct.unpack_from(en + "HH", b, 54)
    else:
        phoff, (phsize, phnum) = struct.unpack_from(en + "I", b, 28)[0], struct.unpack_from(en + "HH", b, 42)
    d = {"arch": ELF_CPU.get(machine, str(machine)), "pie": etype == 3, "relro": False, "stack": None, "dynamic": False}
    for i in range(phnum):
        o = phoff + i * phsize
        t = struct.unpack_from(en + "I", b, o)[0]
        if t == 0x6474E551:
            d["stack"] = bool(struct.unpack_from(en + "I", b, o + (4 if is64 else 24))[0] & 1)
        elif t == 0x6474E552:
            d["relro"] = True
        elif t == 2:
            d["dynamic"] = True
    return d


def pe(b: bytes) -> dict:
    o = struct.unpack_from("<I", b, 0x3C)[0]
    if b[o:o + 4] != b"PE\0\0":
        raise BinError("PE sarlavhasi yo'q (eski DOS dasturi yoki buzuq fayl)")
    machine = struct.unpack_from("<H", b, o + 4)[0]
    opt = o + 24
    plus = struct.unpack_from("<H", b, opt)[0] == 0x20B
    ch = struct.unpack_from("<H", b, opt + 70)[0]
    sec = opt + (112 if plus else 96) + 4 * 8
    signed = struct.unpack_from("<II", b, sec)[1] > 0
    return {"arch": PE_CPU.get(machine, hex(machine)), "aslr": bool(ch & 0x40), "nx": bool(ch & 0x100),
            "cfg": bool(ch & 0x4000), "signed": signed}


def strings_scan(b: bytes) -> list:
    rules, paths = set(), 0
    for m in re.finditer(rb"[\x20-\x7e]{16,4096}", b):
        s = m.group(0).decode("ascii")
        rules |= {r for _, r in scan_line(s, generic=False)}
        paths += "/Users/" in s or "/home/" in s
    # «BEGIN PRIVATE KEY» matni kripto-kutubxonalarda (PEM o'quvchi kodida) ham bo'ladi — ogohlantirish
    out = [("warning" if r == "maxfiy-kalit" else "error", f"ichida-{r}", "(matnlar)",
            "binary ichida sirga o'xshash qiymat bor — uni istalgan odam ajratib olishi mumkin") for r in sorted(rules)]
    if paths:
        out.append(("info", "yig'ish-yo'li", "(matnlar)", f"yig'ilgan kompyuterdagi shaxsiy papka yo'llari: {paths} ta"))
    return out


def codesign(path: Path) -> list:
    if sys.platform != "darwin" or not shutil.which("codesign"):
        return []
    v = subprocess.run(["codesign", "--verify", "--strict", str(path)], capture_output=True, text=True, timeout=120)
    if v.returncode != 0:
        if "not signed" in v.stderr:
            return [("warning", "imzosiz", path.name, "imzo yo'q — Gatekeeper boshqa Mac'da ochirmaydi")]
        return [("error", "imzo-buzuq", path.name, v.stderr.replace(str(path), path.name).strip()[:400])]
    i = subprocess.run(["codesign", "-dvv", str(path)], capture_output=True, text=True, timeout=60).stderr
    if "Signature=adhoc" in i:
        return [("warning", "adhoc-imzo", path.name, "faqat shu kompyuter uchun imzo (ad-hoc) — tarqatishga Developer ID kerak")]
    if not re.search(r"flags=0x[0-9a-f]+\([^)]*runtime", i):
        return [("info", "hardened-runtime", path.name, "hardened runtime yoqilmagan (notarizatsiya uchun kerak)")]
    return []


def main_binary(path: Path) -> Path:
    """macOS .app papkasi → ichidagi asosiy dastur."""
    if not path.is_dir():
        return path
    try:
        info = plistlib.loads((path / "Contents/Info.plist").read_bytes())
        exe = path / "Contents/MacOS" / info["CFBundleExecutable"]
    except (OSError, KeyError, plistlib.InvalidFileException, ValueError) as e:
        raise BinError(f".app ichida asosiy dastur topilmadi: {e}") from None
    if not exe.is_file() or not exe.resolve().is_relative_to(path.resolve()):
        raise BinError(".app ichida asosiy dastur topilmadi")
    return exe


def audit(path: Path) -> tuple:
    exe = main_binary(path)
    if exe.stat().st_size > READ_LIMIT:
        raise BinError(f"fayl juda katta ({human(exe.stat().st_size)})")
    b, w = exe.read_bytes(), exe.name
    found, info = [], [f"fayl: {path.name}, hajm: {human(len(b))}"]
    if b[:2] == b"#!":
        info.append("skript: " + b.split(b"\n", 1)[0].decode("utf-8", "replace")[2:].strip())
        return found, "\n".join(info)                    # sirlar — src.secrets, sintaksis — src.formats
    try:
        if b[:4] == b"\x7fELF":
            d = elf(b)
            info.append(f"ELF {d['arch']}; PIE: {_yn(d['pie'])}, RELRO: {_yn(d['relro'])}")
            if d["dynamic"] and not d["pie"]:
                found.append(("warning", "pie-yo'q", w, "PIE'siz yig'ilgan — ASLR to'liq ishlamaydi (-fPIE -pie)"))
            if d["stack"]:
                found.append(("error", "bajariladigan-stek", w, "stek bajariladigan (GNU_STACK RWX) — -z noexecstack"))
            if d["dynamic"] and not d["relro"]:
                found.append(("warning", "relro-yo'q", w, "RELRO yo'q (-Wl,-z,relro,-z,now)"))
        elif b[:2] == b"MZ":
            d = pe(b)
            info.append(f"PE {d['arch']}; ASLR: {_yn(d['aslr'])}, NX: {_yn(d['nx'])}, CFG: {_yn(d['cfg'])}, imzo: {_yn(d['signed'])}")
            for key, rule, msg in (("aslr", "aslr-yo'q", "ASLR o'chirilgan (/DYNAMICBASE)"),
                                   ("nx", "nx-yo'q", "DEP/NX o'chirilgan (/NXCOMPAT)"),
                                   ("signed", "imzosiz", "Authenticode imzosi yo'q — SmartScreen ogohlantiradi")):
                if not d[key]:
                    found.append(("warning", rule, w, msg))
        else:
            slices = macho(b)
            libs = sorted({x for s in slices for x in s["libs"]})
            info.append(f"Mach-O {', '.join(s['arch'] for s in slices)}; PIE: {_yn(all(s['pie'] for s in slices))}; "
                        f"kutubxonalar: {len(libs)}")
            for s in slices:
                if s["type"] == 2 and not s["pie"]:
                    found.append(("warning", "pie-yo'q", f"{w} ({s['arch']})", "PIE'siz yig'ilgan — ASLR ishlamaydi"))
                if s["execstack"]:
                    found.append(("error", "bajariladigan-stek", f"{w} ({s['arch']})", "stek bajariladigan qilib belgilangan"))
            local = [x for x in libs + [r for s in slices for r in s["rpaths"]]
                     if x.startswith(("/Users/", "/home/", "/opt/homebrew/", "/usr/local/", "/tmp/"))]
            if local:
                found.append(("warning", "mahalliy-kutubxona", w, "boshqa kompyuterda bo'lmaydigan yo'llar: "
                              + ", ".join(sorted({Path(x).name for x in local})[:10])))
            found += codesign(path)
    except (struct.error, IndexError) as e:
        raise BinError(f"sarlavha buzuq yoki fayl chala: {e}") from None
    return found + strings_scan(b), "\n".join(info)


def _yn(v) -> str:
    return "ha" if v else "yo'q"


def check(ctx):
    names = [ctx.repo] if ctx.repo else [n for n, t in ctx.targets.items() if t["kind"] == "binary"]
    if not names:
        return [], "[targets] da binary yo'q"
    found, infos = [], []
    for n in names:
        try:
            got, info = audit(Path(ctx.targets[n]["location"]).expanduser())
            ctx.covers.append("CWE-798")
        except (BinError, OSError, subprocess.TimeoutExpired) as e:
            got, info = [("error", "o'qilmadi", n, str(e))], n
        found += got
        infos.append(info)
    return to_cases(found, "\n".join(infos), ctx.fail_on)
