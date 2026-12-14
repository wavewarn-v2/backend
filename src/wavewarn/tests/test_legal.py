from fastapi.testclient import TestClient

from wavewarn.main import app
from wavewarn.middleware.access import OPEN_PATHS


def test_privacy_and_delete_pages(monkeypatch):
    monkeypatch.setenv("WAVEWARN_CONTACT_EMAIL", "help@example.org")
    c = TestClient(app)
    p = c.get("/privacy")
    assert p.status_code == 200 and p.headers["content-type"].startswith("text/html")
    assert "Privacy policy" in p.text and "Firebase" in p.text and "help@example.org" in p.text
    d = c.get("/delete-account")
    assert d.status_code == 200 and "Delete Account" in d.text


def test_pages_need_no_key():
    assert {"/privacy", "/delete-account"} <= OPEN_PATHS


def test_no_contact_section_without_email(monkeypatch):
    monkeypatch.delenv("WAVEWARN_CONTACT_EMAIL", raising=False)
    assert "Contact" not in TestClient(app).get("/privacy").text
