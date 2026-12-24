"""Konfiguratsiya va natijalar papkalari. Hammasi foydalanuvchi papkasida; tekshirilayotgan loyihada faqat `.sinovchi` (atlas.py)."""
import os
from pathlib import Path

APP = "sinovchi"


def config_dir() -> Path:
    if os.environ.get("SINOVCHI_CONFIG_DIR"):
        return Path(os.environ["SINOVCHI_CONFIG_DIR"]).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    return Path(base).expanduser() / APP


def data_dir() -> Path:
    if os.environ.get("SINOVCHI_DATA_DIR"):
        return Path(os.environ["SINOVCHI_DATA_DIR"]).expanduser()
    base = os.environ.get("XDG_DATA_HOME") or "~/.local/share"
    return Path(base).expanduser() / APP


def projects_dir() -> Path:
    return config_dir() / "projects"


def project_config(name: str) -> Path:
    return projects_dir() / f"{name}.toml"


def runs_dir(project: str) -> Path:
    return data_dir() / "runs" / project
