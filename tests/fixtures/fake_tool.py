"""Soxta vosita (npx jest, go test, eslint …): fixture faylini stdout'ga chiqaradi va berilgan kod bilan tugaydi."""
import argparse
import sys
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--print", dest="file")
ap.add_argument("--exit", type=int, default=0)
a = ap.parse_args()
if a.file:
    sys.stdout.write(Path(a.file).read_text(encoding="utf-8"))
sys.exit(a.exit)
