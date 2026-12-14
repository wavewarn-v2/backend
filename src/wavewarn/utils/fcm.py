"""
Firebase Cloud Messaging (HTTP v1) sender.

Set FIREBASE_SERVICE_ACCOUNT_JSON to the service-account key JSON from the
Firebase console (Project settings > Service accounts > Generate new
private key). It can be the raw JSON or the same text base64-encoded (handy
for dashboards that dislike newlines). Never commit it.
"""

from __future__ import annotations

import base64
import json
import os
import threading
import time
from typing import Any, Dict, Optional

import httpx

SCOPE = "https://www.googleapis.com/auth/firebase.messaging"

_lock = threading.Lock()
_creds = None
_project_id: Optional[str] = None


class FCMNotConfigured(Exception):
    pass


def _service_account() -> Optional[Dict[str, Any]]:
    raw = (os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON") or "").strip()
    if not raw:
        return None
    if not raw.startswith("{"):
        try:
            raw = base64.b64decode(raw).decode("utf-8")
        except Exception:
            return None
    try:
        info = json.loads(raw)
    except ValueError:
        return None
    return info if info.get("client_email") and info.get("private_key") else None


def configured() -> bool:
    return _service_account() is not None


def _access_token() -> str:
    global _creds, _project_id
    with _lock:
        if _creds is None:
            info = _service_account()
            if info is None:
                raise FCMNotConfigured("FIREBASE_SERVICE_ACCOUNT_JSON is not set or invalid")
            from google.oauth2 import service_account

            _creds = service_account.Credentials.from_service_account_info(info, scopes=[SCOPE])
            _project_id = info.get("project_id")
        if not _creds.valid:
            from google.auth.transport.requests import Request

            _creds.refresh(Request())
        return _creds.token


def build_message(token: str, title: str, body: str, data: Dict[str, str],
                  high: bool = False) -> Dict[str, Any]:
    return {
        "message": {
            "token": token,
            "notification": {"title": title, "body": body},
            "data": {k: str(v) for k, v in data.items() if v is not None},
            "android": {
                "priority": "high",
                "notification": {
                    "channel_id": "heat_alerts",
                    "notification_priority": "PRIORITY_MAX" if high else "PRIORITY_HIGH",
                },
            },
            "apns": {
                "headers": {"apns-priority": "10"},
                "payload": {"aps": {"sound": "default",
                                    "interruption-level": "time-sensitive" if high else "active"}},
            },
        }
    }


def send(token: str, title: str, body: str, data: Dict[str, str], high: bool = False,
         client: Optional[httpx.Client] = None) -> str:
    """Returns "ok", "unregistered" (drop this token) or "error"."""
    access = _access_token()
    url = f"https://fcm.googleapis.com/v1/projects/{_project_id}/messages:send"
    msg = build_message(token, title, body, data, high)
    own = client is None
    c = client or httpx.Client(timeout=20.0)
    try:
        for attempt in range(2):
            r = c.post(url, json=msg, headers={"Authorization": f"Bearer {access}"})
            if r.status_code == 200:
                return "ok"
            if r.status_code in (404, 410):
                return "unregistered"
            if r.status_code == 400 and "registration" in r.text.lower():
                return "unregistered"
            if r.status_code in (429, 500, 502, 503) and attempt == 0:
                time.sleep(2)
                continue
            return "error"
        return "error"
    finally:
        if own:
            c.close()
