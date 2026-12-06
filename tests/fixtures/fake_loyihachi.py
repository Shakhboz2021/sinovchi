"""Soxta `loyihachi` CLI: argv'ni FAKE_LOYIHACHI_LOG fayliga yozadi va platformaning --json javobini qaytaradi.
FAKE_LOYIHACHI_FAIL=spec|backlog — shu buyruq exit 1 bilan yiqiladi."""
import json
import os
import sys
from pathlib import Path

argv = sys.argv[1:]
log = Path(os.environ["FAKE_LOYIHACHI_LOG"])
with log.open("a", encoding="utf-8") as f:
    f.write(json.dumps({"argv": argv, "cwd": os.getcwd()}) + "\n")
fail = os.environ.get("FAKE_LOYIHACHI_FAIL", "")
if argv[:1] == [fail]:
    print("xato: sinov uchun yiqildi", file=sys.stderr)
    sys.exit(1)
if argv[:3] == ["spec", "results", "set"]:
    print(json.dumps({"file": f"docs/specs/{argv[3]}-x.md", "action": "updated", "row": "|…|"}))
elif argv[:2] == ["backlog", "add"]:
    n = sum(1 for _ in log.open(encoding="utf-8"))
    print(json.dumps({"id": f"M{n}", "created": True}))
else:
    print("noma'lum buyruq", file=sys.stderr)
    sys.exit(2)
