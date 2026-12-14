"""Make a new API key.

    python -m wavewarn.tools.make_api_key app
    python -m wavewarn.tools.make_api_key school-pilot

Prints a "name:key" pair. Add it to WAVEWARN_API_KEYS on the server (comma-
separated with any others) and give the key part to whoever uses it. For the
app, put the key part in env.json as WAVEWARN_API_KEY. To revoke a key, remove
its pair from WAVEWARN_API_KEYS and restart.
"""
import re
import secrets
import sys


def make(name: str) -> str:
    name = re.sub(r"[^a-z0-9_-]", "-", name.strip().lower()) or "app"
    return f"{name}:ww_{secrets.token_urlsafe(24)}"


if __name__ == "__main__":
    print(make(sys.argv[1] if len(sys.argv) > 1 else "app"))
