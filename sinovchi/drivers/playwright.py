"""Playwright (web E2E) loyihasini aniqlash. MVP'dan keyin — tur o'chirilgan holda qo'shiladi."""
from pathlib import Path


def detect(repo: Path):
    if not any(repo.glob("playwright.config.*")):
        return None
    res = {"kinds": {}, "notes": []}
    res["kinds"]["web.e2e"] = {"cmd": ["npx", "playwright", "test", "--reporter=junit"],
                               "reports": ["test-results/junit.xml"],
                               "env": {"PLAYWRIGHT_JUNIT_OUTPUT_NAME": "test-results/junit.xml"},
                               "enabled": False}
    res["notes"].append("Playwright bor — web E2E MVP'dan keyin; o'chirilgan holda qo'shildi")
    return res
