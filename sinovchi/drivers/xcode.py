"""Xcode loyihalari: sxemani aniqlash (loyiha ishga tushirilmaydi), bo'sh simulyatorni tanlash, `xcodebuild test` logidan natija."""
import json
import plistlib
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

from ..redact import redact
from ..results import MSG_LIMIT, Case
from .swift import rel_path

SIMULATOR = "{simulator}"            # buyruqda shu turadi, yugurishda haqiqiy qurilma bilan almashadi


def _schemes(top: Path) -> list:
    """[(nom, test bormi)] — umumiy (shared) sxemalar."""
    out = []
    for f in sorted(top.glob("xcshareddata/xcschemes/*.xcscheme")):
        try:
            t = ET.parse(f).getroot().find("TestAction")
        except (ET.ParseError, OSError):
            continue
        used = t is not None and (any(r.get("skipped") != "YES" for r in t.iter("TestableReference")) or t.find("TestPlans") is not None)
        out.append((f.stem, used))
    return out


def project(proj: Path) -> dict:
    """project.pbxproj dan: test target'i bormi, ilova nomlari, platforma. O'qilmasa — bo'sh."""
    try:
        raw = subprocess.run(["plutil", "-convert", "xml1", "-o", "-", str(proj / "project.pbxproj")], capture_output=True, timeout=60)
        objs = plistlib.loads(raw.stdout)["objects"].values() if raw.returncode == 0 else ()
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired, plistlib.InvalidFileException):
        objs = ()
    objs = [o for o in objs if isinstance(o, dict)]
    targets = [o for o in objs if o.get("isa") == "PBXNativeTarget"]
    sdk = " ".join(f"{b.get('SDKROOT', '')} {b.get('SUPPORTED_PLATFORMS', '')}" for o in objs if o.get("isa") == "XCBuildConfiguration"
                   for b in [o.get("buildSettings") or {}])
    return {"tests": any("unit-test" in str(t.get("productType")) for t in targets),
            "apps": [t["name"] for t in targets if str(t.get("productType")).endswith((".application", ".framework")) and t.get("name")],
            "ui": [t["name"] for t in targets if "ui-testing" in str(t.get("productType")) and t.get("name")],
            "ios": "iphone" in sdk or "auto" in sdk, "mac": "macosx" in sdk}


def detect(repo: Path) -> dict | None:
    spaces = [p for p in sorted(repo.glob("*.xcworkspace")) if p.is_dir()]
    projects = [p for p in sorted(repo.glob("*.xcodeproj")) if (p / "project.pbxproj").is_file()]
    if not projects:
        return None
    info = [project(p) for p in projects]
    ios, mac = any(i["ios"] for i in info), any(i["mac"] for i in info)
    schemes = [s for p in [*spaces, *projects] for s in _schemes(p)]
    name = next((n for n, tests in schemes if tests), None)
    if name is None and not schemes:                    # sxema fayli yo'q: Xcode target nomi bilan o'zi yaratadi
        name = next((i["apps"][0] for i in info if i["tests"] and i["apps"]), None)
    if name is None:
        return {"kinds": {}, "notes": ["Xcode: test yuritadigan sxema topilmadi (sxema «Shared» bo'lsin va unda testlar yoqilsin)"]}
    where = ["-workspace", spaces[0].name] if spaces else ["-project", projects[0].name]
    dest = f"id={SIMULATOR}" if ios or not mac else "platform=macOS"
    top = [*spaces, *(p / "project.xcworkspace" for p in projects)]
    pinned = ["-onlyUsePackageVersionsFromResolvedFile"] if any((p / "xcshareddata/swiftpm/Package.resolved").is_file() for p in top) else []
    ui = [n for i in info for n in i["ui"]]              # ilovani ochib tugmalarini bosadi: serverga yozishi mumkin, unit emas
    cmd = ["xcodebuild", "test", *where, "-scheme", name, "-destination", dest, "-parallel-testing-enabled", "NO", *pinned,
           *(f"-skip-testing:{n}" for n in ui), "COMPILER_INDEX_STORE_ENABLE=NO"]
    if dest == "platform=macOS":
        cmd.append("CODE_SIGNING_ALLOWED=NO")
    return {"kinds": {"mob.unit": {"cmd": cmd, "parser": "xcodebuild", "timeout": 3600}},
            "notes": [f"Xcode: sxema «{name}»" + ("; simulyator yugurishda tanlanadi" if SIMULATOR in dest else "")]
            + ([f"UI testlar yuritilmaydi (ilova haqiqiy serverga ulanishi mumkin): {', '.join(ui)}"] if ui else [])}


def simulator() -> tuple:
    """(udid, xato). Eng yangi iOS'dagi yopiq iPhone: ochiq turgan simulyatorda odam ishlayotgan bo'lishi mumkin."""
    try:
        p = subprocess.run(["xcrun", "simctl", "list", "devices", "available", "-j"], capture_output=True, timeout=120)
        data = json.loads(p.stdout)["devices"]
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return "", "Xcode simulyatorlari ro'yxati olinmadi (xcrun simctl)"
    found = []
    for runtime, devices in data.items():
        m = re.search(r"\.iOS-(\d+)-(\d+)", runtime)
        if m:
            found += [((int(m[1]), int(m[2])), d["name"], d["udid"], d.get("state")) for d in devices if d["name"].startswith("iPhone")]
    if not found:
        return "", "iPhone simulyatori o'rnatilmagan (Xcode → Settings → Components)"
    free = [d for d in found if d[3] == "Shutdown"]
    if not free:
        return "", "hamma iPhone simulyatori band — bittasini yoping, ochiq turganiga tegilmaydi"
    newest = max(d[0] for d in free)
    return min((d for d in free if d[0] == newest), key=lambda d: d[1])[2], ""


def close(udid: str) -> None:
    """Sinov ochgan simulyatorni yopadi. `simulator()` faqat yopiq turganini beradi, demak odamniki emas."""
    try:
        subprocess.run(["xcrun", "simctl", "shutdown", udid], capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        pass


_CASE = re.compile(r"^\s*Test Case '-\[(?P<cls>[\w.]+) (?P<name>\w+)\]' (?P<st>passed|failed|skipped) \((?P<sec>[\d.]+) seconds\)")
_CASE2 = re.compile(r"^\s*Test case '(?P<cls>[\w.]+)[./](?P<name>[\w ]+)(?:\(\))?' (?P<st>passed|failed|skipped) on '.*' \((?P<sec>[\d.]+) seconds\)")
_FAIL = re.compile(r"^(?P<file>/[^:]+):(?P<line>\d+): error: -\[(?P<cls>[\w.]+) (?P<name>\w+)\] : (?P<msg>.*)$")
_START = re.compile(r"^\s*Test Case '-\[([\w.]+) (\w+)\]' started")
# Swift Testing: «✔ Test "nom" passed after 0.001 seconds.» — belgi shriftga qarab har xil
_SWT = re.compile(r"^\W*Test (?P<name>\".+\"|[\w.]+\([^)]*\))(?: with \d+ test cases?)? (?P<st>passed|failed|skipped)(?: after (?P<sec>[\d.]+) seconds)?")
_SWT_ISSUE = re.compile(r"^\W*Test (?P<name>\".+?\"|[\w.]+\([^)]*\)) recorded an issue(?: with .*?)? at (?P<at>[^:]+:\d+):\d+: (?P<msg>.*)$")

_SWT_RUN = re.compile(r"^\W*Test run with (\d+) tests?\b.* (?:passed|failed) after")


def parse_log(text: str, repo: Path) -> list:
    cases, msgs, order, open_, told, seen = {}, {}, [], None, 0, 0
    for line in text.splitlines():
        m = _FAIL.match(line)
        if m:
            msgs.setdefault((m["cls"], m["name"]), []).append(f"{rel_path(m['file'], repo)}:{m['line']}: {m['msg']}")
            continue
        m = _SWT_RUN.match(line)
        if m:
            told += int(m[1])
            continue
        m = _SWT_ISSUE.match(line)
        if m:
            msgs.setdefault(("", _plain(m["name"])), []).append(f"{m['at']}: {m['msg']}")
            continue
        m = _START.match(line)
        if m:
            open_ = (m[1], m[2])
            continue
        m = _CASE.match(line) or _CASE2.match(line) or _SWT.match(line)
        if m:
            key = (m.groupdict().get("cls") or "", _plain(m["name"]))
            why = msgs.pop(key, [])                      # sababi natija qatoridan oldin yoziladi
            if not key[0]:                               # logda to'plam nomi yo'q: bir xil nomli testlar bir-birini yopmasin
                seen += 1
                name, n = key[1], 2
                while key in cases:
                    key, n = ("", f"{name} ({n})"), n + 1
            if key == open_:
                open_ = None
            if key not in cases:
                order.append(key)
            cases[key] = Case(name=key[1], classname=key[0], status=m["st"], duration=float(m["sec"] or 0),
                              message=redact("\n".join(why))[:MSG_LIMIT] if m["st"] == "failed" else "")
    out = [cases[k] for k in order]
    if open_ and open_ not in cases:                     # ilova test o'rtasida yiqilgan
        out.append(Case(name=open_[1], classname=open_[0], status="error", message="test tugamadi: ilova yiqilgan yoki to'xtatilgan"))
    if told > seen > 0:
        out.append(Case(name=f"Xcode {told} ta test yurdi deydi, logdan {seen} tasi o'qildi", classname=ENV, status="error"))
    return out or _build(text, repo)


def _plain(name: str) -> str:
    return name[1:-1] if name.startswith('"') else name


ENV = "muhit"                        # classname: kod emas, kompyuter sozlamasi — run.py uni testlarga qo'shmaydi
_COMPILE = re.compile(r"^(?P<file>/[^:]+):(?P<line>\d+)(?::\d+)?: (?:fatal )?error: (?P<msg>.*)$")
_TROUBLE = ((re.compile(r"missing Metal Toolchain"), "Xcode'ning Metal komponenti o'rnatilmagan — `xcodebuild -downloadComponent MetalToolchain`"),
            (re.compile(r"Failed to clone repository ([^\s]+?):?\s*$"), "paket yuklab olinmadi: {0} — login, kirish huquqi yoki tarmoqni tekshiring"),
            (re.compile(r"No space left on device"), "diskda joy qolmagan"))


def _build(text: str, repo: Path) -> list:
    """Test yurmagan: koddagi xato (fayl va qatori bilan) va kompyuter sozlamasi alohida."""
    code, env, rest = {}, {}, {}
    for line in text.splitlines():
        m = _COMPILE.match(line)
        if m:
            code.setdefault(f"{rel_path(m['file'], repo)}:{m['line']}", {})[m["msg"]] = 1
            continue
        hit = next(((s, m) for rx, s in _TROUBLE for m in [rx.search(line)] if m), None)
        if hit:
            env[hit[0].format(*hit[1].groups())] = 1
        elif re.match(r"^(?:xcodebuild: )?error: ", line.strip()):
            rest[line.strip()] = 1
    out = [Case(name=f"yig'ilmadi: {at}", status="failed", message=redact("\n".join(msgs))[:MSG_LIMIT]) for at, msgs in list(code.items())[:50]]
    out += [Case(name=x, classname=ENV, status="error") for x in env]
    if not out and rest:
        out.append(Case(name="yig'ish", status="error", message=redact("\n".join(list(rest)[:10]))[:MSG_LIMIT]))
    return out
