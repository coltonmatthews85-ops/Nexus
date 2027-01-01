from pathlib import Path

from fastapi.testclient import TestClient

from bot import main

SITE = Path(__file__).resolve().parent.parent / "website"


def test_community_page_is_served_and_linked():
    assert TestClient(main.app).get("/community").status_code == 200
    assert 'href: "/community"' in (SITE / "index.html").read_text(encoding="utf-8")
    assert '"/community": "/community.html"' in (SITE / "worker.js").read_text(encoding="utf-8")
    assert 'path === "/community"' not in (SITE / "worker.js").read_text(encoding="utf-8")
