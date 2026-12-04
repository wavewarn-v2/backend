import pytest
from fastapi import HTTPException

from wavewarn.utils.admin_auth import require_admin


def test_disabled_when_token_not_configured(monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    with pytest.raises(HTTPException) as exc:
        require_admin("anything")
    assert exc.value.status_code == 503


def test_rejects_missing_or_wrong_token(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    for bad in (None, "", "wrong"):
        with pytest.raises(HTTPException) as exc:
            require_admin(bad)
        assert exc.value.status_code == 401


def test_accepts_correct_token(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    assert require_admin("s3cret") is None
