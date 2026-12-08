# src/wavewarn/middleware/access.py
"""API keys and rate limits.

Settings (all optional, read at start-up):

  WAVEWARN_API_KEYS      Comma-separated "name:key" pairs, for example
                         "app:9f2c...,school-pilot:41ab...". Make keys with
                         `python -m wavewarn.tools.make_api_key <name>`.
  API_KEY_REQUIRED       "true" = requests without a valid key get 401.
                         Default "false": keyless requests still work, at the
                         lower anonymous limit.
  RATE_LIMIT_PER_MIN     Requests per minute for one IP address without a key.
                         Default 120. 0 turns the anonymous limit off.
  RATE_LIMIT_KEY_PER_MIN Requests per minute for one key from one IP address.
                         Default 600. 0 turns the keyed limit off.
  TRUST_PROXY_HEADERS    "true" (default) = take the client IP from the first
                         X-Forwarded-For entry, as Render and most hosts set it.

The key goes in the X-API-Key header (or ?api_key= for quick tests).

The keyed limit counts per key AND per IP on purpose: the app key is shared by
every phone, so counting per key alone would let one busy minute block all
users. Many mobile users in India share one carrier IP, which is why the
anonymous limit is generous too.

Limits live in memory, so they reset when the server restarts and are per
server process. That is fine for one Render instance.
"""
from __future__ import annotations

import hmac
import json
import math
import os
import time
from dataclasses import dataclass, field

OPEN_PATHS = frozenset({"/", "/health", "/ping", "/docs", "/redoc", "/openapi.json",
                        "/privacy", "/delete-account"})


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name, str(default)).strip()))
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def parse_keys(raw: str | None) -> dict[str, str]:
    """'name:key,name2:key2' -> {key: name}. A bare key gets the name 'key<n>'."""
    keys: dict[str, str] = {}
    for i, part in enumerate((raw or "").split(",")):
        part = part.strip()
        if not part:
            continue
        name, sep, key = part.partition(":")
        if not sep:
            name, key = f"key{i + 1}", name
        name, key = name.strip(), key.strip()
        if len(key) >= 16:  # refuse toy keys such as "test"
            keys[key] = name or f"key{i + 1}"
    return keys


@dataclass
class AccessSettings:
    keys: dict[str, str] = field(default_factory=dict)
    key_required: bool = False
    anon_per_min: int = 120
    key_per_min: int = 600
    trust_proxy: bool = True

    @classmethod
    def from_env(cls) -> "AccessSettings":
        return cls(
            keys=parse_keys(os.getenv("WAVEWARN_API_KEYS")),
            key_required=_env_bool("API_KEY_REQUIRED", False),
            anon_per_min=_env_int("RATE_LIMIT_PER_MIN", 120),
            key_per_min=_env_int("RATE_LIMIT_KEY_PER_MIN", 600),
            trust_proxy=_env_bool("TRUST_PROXY_HEADERS", True),
        )


class TokenBuckets:
    """One bucket per identity: holds up to `limit` requests, refills limit/60 per s."""

    def __init__(self, clock=time.monotonic, max_entries: int = 20000):
        self._clock = clock
        self._max = max_entries
        self._b: dict[str, tuple[float, float]] = {}

    def take(self, ident: str, limit: int) -> tuple[bool, int, int]:
        """Returns (allowed, remaining, retry_after_seconds)."""
        now = self._clock()
        rate = limit / 60.0
        tokens, last = self._b.get(ident, (float(limit), now))
        tokens = min(float(limit), tokens + (now - last) * rate)
        if tokens >= 1.0:
            self._b[ident] = (tokens - 1.0, now)
            self._prune(now)
            return True, int(tokens - 1.0), 0
        self._b[ident] = (tokens, now)
        return False, 0, max(1, math.ceil((1.0 - tokens) / rate))

    def _prune(self, now: float) -> None:
        if len(self._b) <= self._max:
            return
        # Drop buckets untouched for 10 minutes (they are full again anyway).
        for k in [k for k, (_, t) in self._b.items() if now - t > 600]:
            del self._b[k]


class AccessMiddleware:
    """Pure ASGI middleware, so streaming and background tasks are untouched."""

    def __init__(self, app, settings: AccessSettings | None = None, clock=time.monotonic):
        self.app = app
        self.s = settings or AccessSettings.from_env()
        self.buckets = TokenBuckets(clock=clock)

    def _client_ip(self, scope) -> str:
        if self.s.trust_proxy:
            for k, v in scope.get("headers") or []:
                if k == b"x-forwarded-for":
                    first = v.decode("latin-1").split(",")[0].strip()
                    if first:
                        return first
        client = scope.get("client")
        return client[0] if client else "unknown"

    def _key_name(self, scope) -> str | None:
        given = None
        for k, v in scope.get("headers") or []:
            if k == b"x-api-key":
                given = v.decode("latin-1").strip()
                break
        if given is None:
            from urllib.parse import parse_qs
            qs = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
            given = (qs.get("api_key") or [None])[0]
        if not given:
            return None
        for key, name in self.s.keys.items():
            if hmac.compare_digest(given.encode(), key.encode()):
                return name
        return ""  # a key was sent but it is wrong

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") == "OPTIONS" \
                or scope.get("path", "") in OPEN_PATHS:
            await self.app(scope, receive, send)
            return

        name = self._key_name(scope)
        ip = self._client_ip(scope)
        if name == "" or (name is None and self.s.key_required):
            await _json(send, 401, {"detail": "A valid API key is required (X-API-Key header)."})
            return

        if name:
            ident, limit = f"k:{name}:{ip}", self.s.key_per_min
        else:
            ident, limit = f"ip:{ip}", self.s.anon_per_min
        if limit <= 0:
            await self.app(scope, receive, send)
            return

        ok, remaining, retry = self.buckets.take(ident, limit)
        if not ok:
            await _json(
                send, 429,
                {"detail": "Too many requests. Please wait and try again.", "retry_after": retry},
                extra=[(b"retry-after", str(retry).encode()),
                       (b"x-ratelimit-limit", str(limit).encode()),
                       (b"x-ratelimit-remaining", b"0")],
            )
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                headers.append((b"x-ratelimit-limit", str(limit).encode()))
                headers.append((b"x-ratelimit-remaining", str(remaining).encode()))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


async def _json(send, status: int, body: dict, extra=None) -> None:
    data = json.dumps(body).encode()
    headers = [(b"content-type", b"application/json"),
               (b"content-length", str(len(data)).encode())] + list(extra or [])
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": data})


def describe(s: AccessSettings) -> str:
    """Start-up log line. Names only, never keys."""
    names = sorted(set(s.keys.values()))
    return (f"[ENV] API keys: {len(names)} ({', '.join(names) or 'none'}), "
            f"required={'yes' if s.key_required else 'no'}, "
            f"limits {s.anon_per_min}/min per IP, {s.key_per_min}/min per key+IP")
