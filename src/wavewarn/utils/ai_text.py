"""
AI wording for the app's one-line guidance, with backups.

The rules in heatwave/briefing.py always write a line first. This module asks
an AI to say the same facts more naturally. It tries each provider in order
and uses the first good answer:

    1. Claude   (ANTHROPIC_API_KEY)
    2. Gemini   (GEMINI_API_KEY)
    3. ChatGPT  (OPENAI_API_KEY)
    4. the rule-based line (always works)

A provider without a key is skipped. Order can be changed with
AI_PROVIDERS="claude,gemini,openai". AI_TEXT_ENABLED=false turns AI off.

Every answer is cached per facts (place, hour, persona, numbers), so one
place costs at most one AI call per hour. A provider that fails is rested
for a few minutes so a dead key does not slow every request.

Keys live only on the server (Render). The app never sees them.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

from .cache import TTLCache

log = logging.getLogger(__name__)

DEFAULT_ORDER = ("claude", "gemini", "openai")
TIMEOUT_S = float(os.getenv("AI_TIMEOUT_SECONDS", "8"))
REST_AFTER_FAIL_S = 300
MAX_CHARS = 180

SYSTEM = (
    "You write one-line weather safety guidance for WaveWarn, a heat and cold "
    "warning app used in India and elsewhere. Write ONE sentence of at most 22 "
    "words, in plain, friendly English, for the person described. Use only the "
    "facts given; never invent numbers, places or warnings. Say what matters "
    "most today and one thing to do. No emojis, no hashtags, no quotes, no "
    "medical claims. On a cold day (day_type cold) talk about staying warm "
    "(layers, covering head and hands, a warm room at night), never about heat "
    "or drinking water for heat; on a hot day talk about heat. Reply with the "
    "sentence only."
)

_cache = TTLCache(ttl_seconds=3600, max_items=2048)
_rest_until: Dict[str, float] = {}
_last_error: Dict[str, str] = {}
_lock = threading.Lock()


# ---------------------------------------------------------------- settings

def enabled() -> bool:
    return os.getenv("AI_TEXT_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")


def _order() -> List[str]:
    raw = os.getenv("AI_PROVIDERS", "")
    names = [n.strip().lower() for n in raw.split(",") if n.strip()] or list(DEFAULT_ORDER)
    return [n for n in names if n in PROVIDERS]


def _key(name: str) -> str:
    env = {"claude": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY"}[name]
    return (os.getenv(env) or "").strip()


def status() -> Dict[str, Any]:
    """Which providers are set up (never the keys themselves)."""
    now = time.time()
    return {
        "enabled": enabled(),
        "order": _order(),
        "providers": {
            n: {"configured": bool(_key(n)), "model": _model(n),
                "resting": _rest_until.get(n, 0) > now,
                "last_error": _last_error.get(n)}
            for n in PROVIDERS
        },
        "cache": _cache.stats(),
    }


def _model(name: str) -> str:
    if name == "claude":
        return os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5")
    if name == "gemini":
        return os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    return os.getenv("OPENAI_MODEL", "gpt-4.1-mini")


# ---------------------------------------------------------------- providers

def _claude(prompt: str) -> Optional[str]:
    import anthropic  # imported here so the app still starts without the package

    client = anthropic.Anthropic(api_key=_key("claude"), timeout=TIMEOUT_S, max_retries=1)
    resp = client.beta.messages.create(
        model=_model("claude"),
        max_tokens=1024,
        system=SYSTEM,
        output_config={"effort": "low"},
        # If Claude declines for a safety reason, the API retries on a
        # fallback Claude model inside the same call.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{"role": "user", "content": prompt}],
    )
    if resp.stop_reason == "refusal":
        return None
    return "".join(b.text for b in resp.content if b.type == "text")


def _gemini(prompt: str) -> Optional[str]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{_model('gemini')}:generateContent"
    r = httpx.post(
        url,
        headers={"x-goog-api-key": _key("gemini")},
        json={
            "systemInstruction": {"parts": [{"text": SYSTEM}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": 1024, "temperature": 0.4},
        },
        timeout=TIMEOUT_S,
    )
    r.raise_for_status()
    cands = r.json().get("candidates") or []
    if not cands:
        return None
    parts = (cands[0].get("content") or {}).get("parts") or []
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def _openai(prompt: str) -> Optional[str]:
    r = httpx.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {_key('openai')}"},
        json={
            "model": _model("openai"),
            "max_completion_tokens": 1024,
            "messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": prompt}],
        },
        timeout=TIMEOUT_S,
    )
    r.raise_for_status()
    choices = r.json().get("choices") or []
    if not choices or choices[0].get("finish_reason") == "content_filter":
        return None
    return (choices[0].get("message") or {}).get("content")


PROVIDERS: Dict[str, Callable[[str], Optional[str]]] = {
    "claude": _claude,
    "gemini": _gemini,
    "openai": _openai,
}


# ---------------------------------------------------------------- core

def clean(text: Optional[str]) -> Optional[str]:
    """One tidy sentence, or None if the answer is unusable."""
    if not text:
        return None
    t = " ".join(text.split()).strip().strip('"“”\'').strip()
    t = re.sub(r"^(here('s| is)[^:]*:)\s*", "", t, flags=re.I)
    if not t or len(t) > MAX_CHARS or "http" in t.lower() or "\n" in t:
        return None
    if t[-1] not in ".!":
        t += "."
    return t


def _describe(e: Exception) -> str:
    """Short reason for /me/ai-status. Never includes the key."""
    msg = type(e).__name__
    resp = getattr(e, "response", None)
    code = getattr(e, "status_code", None) or getattr(resp, "status_code", None)
    if code:
        msg += f" {code}"
    detail = ""
    try:
        if resp is not None:
            j = resp.json()
            err = j.get("error") if isinstance(j, dict) else None
            detail = (err.get("message") if isinstance(err, dict) else str(err or j))
    except Exception:
        detail = str(e)
    if not detail:
        detail = str(e)
    for k in ("claude", "gemini", "openai"):
        key = _key(k)
        if key:
            detail = detail.replace(key, "***")
    return f"{msg}: {detail[:240]}"


def _prompt(facts: Dict[str, Any]) -> str:
    return "Facts for today (JSON):\n" + json.dumps(facts, ensure_ascii=False, sort_keys=True)


def one_liner(facts: Dict[str, Any], fallback: str) -> Tuple[str, str]:
    """Return (line, source). source is claude / gemini / openai / rules."""
    if not enabled():
        return fallback, "rules"
    blob = json.dumps(facts, sort_keys=True, ensure_ascii=False)
    ck = hashlib.sha256(blob.encode()).hexdigest()
    hit = _cache.get(ck)
    if hit:
        return hit

    prompt = _prompt(facts)
    for name in _order():
        if not _key(name):
            continue
        with _lock:
            if _rest_until.get(name, 0) > time.time():
                continue
        try:
            line = clean(PROVIDERS[name](prompt))
        except Exception as e:  # network, auth, quota, bad model name
            _last_error[name] = _describe(e)
            log.warning("ai_text: %s failed: %s", name, _last_error[name])
            with _lock:
                _rest_until[name] = time.time() + REST_AFTER_FAIL_S
            continue
        if not line:
            _last_error[name] = "empty or unusable answer"
        if line:
            _last_error.pop(name, None)
            out = (line, name)
            _cache.set(ck, out)
            return out
        # Declined or unusable for these facts only: try the next provider.

    return fallback, "rules"


WAIT_S = float(os.getenv("AI_WAIT_SECONDS", "2.5"))
_inflight: Dict[str, threading.Thread] = {}


def one_liner_quick(facts: Dict[str, Any], fallback: str, wait_s: Optional[float] = None) -> Tuple[str, str]:
    """Like one_liner, but never makes the app wait long.

    A cached line comes back at once. Otherwise the AI is asked in the
    background; if it answers within wait_s the line is used, else the rules
    line is returned now and the AI line is ready (cached) for the next call.
    """
    if not enabled():
        return fallback, "rules"
    blob = json.dumps(facts, sort_keys=True, ensure_ascii=False)
    ck = hashlib.sha256(blob.encode()).hexdigest()
    hit = _cache.get(ck)
    if hit:
        return hit
    with _lock:
        t = _inflight.get(ck)
        if t is None or not t.is_alive():
            def run() -> None:
                try:
                    one_liner(facts, fallback)
                finally:
                    with _lock:
                        _inflight.pop(ck, None)
            t = threading.Thread(target=run, daemon=True)
            _inflight[ck] = t
            t.start()
    t.join(WAIT_S if wait_s is None else wait_s)
    return _cache.get(ck) or (fallback, "rules")


def reset_for_tests() -> None:
    _cache._data.clear()
    _rest_until.clear()
    _last_error.clear()
