"""Append-only JSONL log of the session, with sign-in tokens removed. Used for debugging, replay and improvement."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Optional

_SECRET_KEYS = {"token", "launch_token", "receipt", "authorization", "api_key", "launch_url", "email", "sub", "quizsign", "ticket", "nonce"}
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{6,}|(?<=launch_token=)[^&\s\"']+|(?<=ticket=)[^&\s\"']+|(?<=child=)[^&\s\"']+|\bsk-[A-Za-z0-9_-]{16,}")


_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


_PERSONAL_KEYS = {"email", "sub"}


def redact(value: Any, emails: bool = True) -> Any:
    """Remove sign-in secrets; with `emails`, also addresses (for logs). Pass False for task data a player must see."""
    if isinstance(value, dict):
        hidden = _SECRET_KEYS if emails else _SECRET_KEYS - _PERSONAL_KEYS
        return {k: ("<redacted>" if str(k).lower() in hidden and value[k] else redact(v, emails)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v, emails) for v in value]
    if isinstance(value, str):
        value = _JWT.sub("<redacted>", value)
        return _EMAIL.sub("<email>", value) if emails else value
    return value


class Journal:
    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path else None
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, kind: str, data: Any) -> None:
        if not self.path:
            return
        try:
            line = json.dumps({"at": round(time.time(), 2), "kind": kind, "data": redact(data)}, ensure_ascii=True, default=str)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except (OSError, TypeError, ValueError):
            pass  # logging must never stop the game
