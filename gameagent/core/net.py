"""Small shared helpers: JSON over HTTP, and following a command file."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from .. import __version__
from .protocol import Unavailable

USER_AGENT = f"tds-game-agent/{__version__}"


def http_json(url: str, body: Optional[dict] = None, token: str = "", timeout: float = 30.0) -> dict:
    """GET (or POST when `body` is given) and return the JSON reply. Errors never include the token or the URL query."""
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            message = str(json.loads(e.read().decode("utf-8", "replace")).get("message", ""))
        except (ValueError, AttributeError):
            message = ""
        raise Unavailable(f"HTTP {e.code} from the game server. {message}".strip()) from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise Unavailable(f"cannot reach the game server: {e}") from None


def follow_file(path: Path, deliver: Callable[[str], None], stop: threading.Event, interval: float = 0.5) -> threading.Thread:
    """Deliver each complete line appended to `path` after we start, so another program can send commands."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=True)
    start = path.stat().st_size

    def read() -> None:
        position, pending = start, b""
        while not stop.wait(interval):
            try:
                if path.stat().st_size < position:
                    position, pending = 0, b""
                with path.open("rb") as f:
                    f.seek(position)
                    chunk = f.read()
            except OSError:
                continue
            position += len(chunk)
            pending += chunk
            lines = pending.split(bytes([10]))
            pending = lines.pop()
            for line in lines:
                text = line.decode("utf-8-sig", "replace").strip()
                if text:
                    deliver(text)

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    return thread
