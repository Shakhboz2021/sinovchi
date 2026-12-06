"""Soxta `flutter test --machine`: haqiqiy Flutter chiqishidan yozib olingan hodisalarni (flutter_machine.jsonl)
joriy papka yo'li bilan qaytaradi va golden testdagidek test/failures/*.png qoldiradi."""
import os
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
text = (here / "flutter_machine.jsonl").read_text(encoding="utf-8").replace("/repo", os.getcwd())
sys.stdout.write(text)
fails = Path("test/failures")
fails.mkdir(parents=True, exist_ok=True)
(fails / "greeting_testImage.png").write_bytes(b"\x89PNG\r\n\x1a\n")
sys.exit(1)
