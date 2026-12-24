import re
from pathlib import Path

from fastapi.testclient import TestClient

from bot import main

SITE = Path(__file__).resolve().parent.parent / "website"


def test_guide_is_served_and_only_names_real_commands():
    assert TestClient(main.app).get("/guide").status_code == 200
    known = {c.name for module in ("server_management", "games", "community", "archives") for c in main.hub.templates_for(module)}
    known |= {"nexus"}
    text = (SITE / "guide-data.js").read_text(encoding="utf-8")
    assert set(re.findall(r'(?<![\w<])/([a-z][a-z-]+)', text)) <= known
