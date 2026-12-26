"""Yagona natija modeli: Run → Suite (tur, repo) → Case. results.json shu modeldan yoziladi."""
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import __version__
from .jsonschema_lite import validate

SCHEMA_PATH = Path(__file__).parent / "schema" / "results.schema.json"
STATUSES = ("passed", "failed", "skipped", "error", "flaky", "not_applicable")
MSG_LIMIT = 2000


@dataclass
class Case:
    name: str
    status: str
    classname: str = ""
    duration: float = 0.0
    message: str = ""
    media: list = field(default_factory=list)
    dismissed: str = ""     # «xato emas» sababi
    was: str = ""           # belgilashdan oldingi holat
    refs: list = field(default_factory=list)      # standart raqamlari: CWE-295, A07:2025, MASVS-NETWORK-1, WCAG 1.4.3


@dataclass
class Suite:
    kind: str
    repo: str
    cmd: str
    status: str = "error"
    exit_code: int | None = None
    duration: float = 0.0
    message: str = ""
    log: str = ""
    reports: list = field(default_factory=list)
    repo_changes: list = field(default_factory=list)
    cases: list = field(default_factory=list)
    covers: list = field(default_factory=list)    # shu tekshiruv ko'rib chiqqan standart bandlari


@dataclass
class Run:
    project: str
    run_id: str
    started: str
    finished: str = ""
    duration: float = 0.0
    suites: list = field(default_factory=list)
    regression: dict | None = None
    gaps: list = field(default_factory=list)
    commit: dict | None = None                    # {sha, parent, subject} — toza nusxada tekshirilgan commit

    def summary(self) -> dict:
        """Regressiya suite'i hisobga olinmaydi — u boshqa suite'lardagi yiqilishlarni takrorlaydi."""
        own = [su for su in self.suites if su.kind != "regression"]
        s = {"suites": len(own), "cases": 0, "passed": 0, "failed": 0, "skipped": 0, "error": 0, "flaky": 0}
        for su in own:
            for c in su.cases:
                s["cases"] += 1
                if c.status in s:
                    s[c.status] += 1
        closed = sum(1 for su in own for c in su.cases if c.dismissed)
        if closed:
            s["dismissed"] = closed
        return s

    def status(self) -> str:
        sts = [s.status for s in self.suites]
        if not sts:
            return "not_applicable"
        if "failed" in sts:
            return "failed"
        if "error" in sts:
            return "error"
        if "flaky" in sts:
            return "flaky"
        if all(s in ("skipped", "not_applicable") for s in sts):
            return "skipped"
        return "passed"

    def to_dict(self) -> dict:
        return {
            "schema": 1, "tool": "sinovchi", "version": __version__,
            "project": self.project, "run_id": self.run_id,
            "started": self.started, "finished": self.finished, "duration": round(self.duration, 3),
            "status": self.status(), "summary": self.summary(),
            "suites": [_clean(asdict(s)) for s in self.suites],
            **({"regression": self.regression} if self.regression is not None else {}),
            "gaps": list(self.gaps),
            **({"commit": self.commit} if self.commit else {}),
        }


def _clean(d: dict) -> dict:
    d["duration"] = round(d.get("duration", 0.0), 3)
    for c in d.get("cases", []):
        c["duration"] = round(c.get("duration", 0.0), 3)
        for k in ("dismissed", "was", "refs"):
            if not c.get(k):
                c.pop(k, None)
    return d


def from_dict(data: dict) -> Run:
    return Run(project=data.get("project", ""), run_id=data.get("run_id", ""), started=data.get("started", ""), finished=data.get("finished", ""),
               duration=data.get("duration", 0.0), regression=data.get("regression"), gaps=list(data.get("gaps", [])), commit=data.get("commit"),
               suites=[Suite(**{**s, "cases": [Case(**c) for c in s["cases"]]}) for s in data["suites"]])


def suite_status(cases: list) -> str:
    """Case'lar holatidan suite holati."""
    sts = {c.status for c in cases}
    if not cases:
        return "error"
    if "error" in sts or "failed" in sts:
        return "failed"
    if sts <= {"skipped", "not_applicable"}:
        return "skipped"
    if "flaky" in sts:
        return "flaky"
    return "passed"


def schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def check(data: dict) -> list:
    return validate(data, schema())


def write(run: Run, path: Path) -> dict:
    data = run.to_dict()
    errs = check(data)
    if errs:
        raise ValueError("results.json sxemaga mos emas: " + "; ".join(errs[:5]))
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return data


def read(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
