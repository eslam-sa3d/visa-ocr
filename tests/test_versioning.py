"""The version in VERSION is the one the service reports and the newest one in the changelog."""
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

ROOT = Path(__file__).resolve().parent.parent


def test_version_is_semantic_and_reported_by_the_service():
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    assert app.version == version
    assert TestClient(app).get("/").json()["version"] == version
    assert app.openapi()["info"]["version"] == version       # what docs/openapi.json carries


def test_changelog_starts_with_the_current_version():
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    first = next(l for l in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines() if l.startswith("## "))
    assert first.startswith(f"## {version} ")
