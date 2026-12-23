import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
os.environ.setdefault("SINOVCHI_OFFLINE", "1")      # testlar OSV'ga chiqmaydi
FAKE = str(FIXTURES / "fake_build.py")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(FIXTURES))


def git_repo(path: Path, ignore=("build/",)) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    (path / ".gitignore").write_text("\n".join(ignore) + "\n", encoding="utf-8")
    (path / "README.md").write_text("demo\n", encoding="utf-8")
    # sintetik muallif (example.invalid — mavjud bo'lmagan domen)
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    subprocess.run(["git", "-C", str(path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-q", "-m", "init"], check=True, env=env)
    return path


class TmpHome(unittest.TestCase):
    """Har test uchun alohida konfiguratsiya va natija papkasi."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sinovchi-test-"))
        self._env = {k: os.environ.get(k) for k in ("SINOVCHI_CONFIG_DIR", "SINOVCHI_DATA_DIR")}
        os.environ["SINOVCHI_CONFIG_DIR"] = str(self.tmp / "config")
        os.environ["SINOVCHI_DATA_DIR"] = str(self.tmp / "data")

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)
