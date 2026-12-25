"""C/C++: CMake loyihasi natija papkasida build bo'ladi, testlarni CTest yuritadi va JUnit yozadi (`--output-junit`, CMake 3.21+)."""
import re
from pathlib import Path

TESTS = re.compile(r"^\s*(?:enable_testing|add_test|include\s*\(\s*CTest|gtest_discover_tests|catch_discover_tests)\b", re.I | re.M)
# --parallel sonsiz bo'lsa make cheksiz jarayon ochadi va xotira tugaydi
RUN = 'cmake -S . -B "$0/build" && cmake --build "$0/build" --parallel "$(getconf _NPROCESSORS_ONLN)" && ctest --test-dir "$0/build" --output-on-failure --output-junit "$0/junit.xml"'


def detect(repo: Path) -> dict | None:
    files = [repo / "CMakeLists.txt", *(repo / d / "CMakeLists.txt" for d in ("test", "tests"))]
    texts = []
    for f in files:
        try:
            texts.append(f.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    if not texts or not re.search(r"^\s*project\s*\(", texts[0], re.I | re.M):      # ichki modul yoki toolchain fayli
        return None
    if not any(TESTS.search(t) for t in texts):
        return {"kinds": {}, "notes": ["CMake: CTest testlari topilmadi (enable_testing, add_test)"]}
    return {"kinds": {"be.unit": {"cmd": ["sh", "-c", RUN, "{out}"], "reports": ["{out}/junit.xml"], "timeout": 3600}},
            "notes": ["CMake: build natija papkasida bo'ladi va run'dan keyin o'chadi"]}
