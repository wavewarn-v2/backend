"""Shared back-off for Open-Meteo.

On shared hosts (Render's free plan) Open-Meteo often answers 429 to every
request for a while. Asking again on each user request only adds seconds of
waiting before the fallback source is used, so after a 429 all Open-Meteo
calls (forecast, air, archive) are skipped for BLOCK_S seconds.
"""
from __future__ import annotations

import os
import threading
import time

BLOCK_S = float(os.getenv("OPEN_METEO_BLOCK_SECONDS", "900"))
_lock = threading.Lock()
_blocked_until = 0.0
_last_reason = ""


def blocked() -> bool:
    return time.monotonic() < _blocked_until


def note_rate_limited(reason: str = "HTTP 429", seconds: float | None = None) -> None:
    global _blocked_until, _last_reason
    with _lock:
        _blocked_until = max(_blocked_until, time.monotonic() + (seconds or BLOCK_S))
        _last_reason = reason


def status() -> dict:
    left = max(0.0, _blocked_until - time.monotonic())
    return {"blocked": left > 0, "seconds_left": round(left), "reason": _last_reason or None}


def reset() -> None:  # tests
    global _blocked_until, _last_reason
    with _lock:
        _blocked_until = 0.0
        _last_reason = ""
