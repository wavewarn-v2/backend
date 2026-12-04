# src/wavewarn/utils/admin_auth.py
"""
Simple shared-secret protection for /admin/* routes.

Behaviour:
- ADMIN_TOKEN not set  -> admin routes are DISABLED (503). Safe by default.
- ADMIN_TOKEN set      -> caller must send header:  X-Admin-Token: <token>
"""
import os
import secrets
from typing import Optional

from fastapi import Header, HTTPException


def require_admin(
    x_admin_token: Optional[str] = Header(default=None),
) -> None:
    expected = os.getenv("ADMIN_TOKEN", "").strip()

    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Admin API is disabled (ADMIN_TOKEN is not configured).",
        )

    if not x_admin_token or not secrets.compare_digest(
        x_admin_token.encode("utf-8"),
        expected.encode("utf-8"),
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing admin token.",
        )
