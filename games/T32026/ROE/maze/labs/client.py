"""One lab game: POST /maze/api/lab/<name>/<action> with your ticket. Paced, and only on the maze's own address."""
from __future__ import annotations

import re
import threading
from typing import Callable, Optional
from urllib.parse import parse_qs, urlsplit

from gameagent.core.clock import Clock
from gameagent.core.net import http_json

_PAGE = re.compile(r"^/maze/lab/([a-z][a-z0-9-]{0,30})\.html$")


def lab_from_link(origin: str, url: str, ticket: str = "") -> Optional[tuple]:
    """(lab name, ticket) if `url` is a lab page on the maze's own address, else None."""
    try:
        here, there = urlsplit(origin), urlsplit(str(url))
    except ValueError:
        return None
    if there.netloc and (there.scheme, there.netloc.lower()) != (here.scheme, here.netloc.lower()):
        return None
    page = _PAGE.match(there.path)
    if not page:
        return None
    if not ticket:
        for chunk in (there.fragment, there.query):
            values = parse_qs(chunk).get("ticket")
            if values:
                ticket = values[0]
                break
    return (page[1], str(ticket)) if ticket else None


class LabClient:
    def __init__(self, origin: str, name: str, ticket: str, request: Callable[..., dict] = http_json, clock: Optional[Clock] = None,
                 min_interval: float = 0.6) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,30}", name):
            raise ValueError("not a lab name")
        self.origin, self.name, self.ticket = origin.rstrip("/"), name, ticket
        self.request, self.clock, self.min_interval = request, clock or Clock(), min_interval
        self._last = -1e18
        self._lock = threading.Lock()

    def call(self, action: str, body: Optional[dict] = None, timeout: float = 25.0) -> dict:
        """Raises gameagent.core.protocol.Unavailable when the lab refuses. Never repeats a request by itself."""
        with self._lock:  # be a polite client of a shared server
            wait = self.min_interval - (self.clock.now_ms() - self._last) / 1000.0
            if wait > 0:
                self.clock.sleep(wait)
            self._last = self.clock.now_ms()
        return self.request(f"{self.origin}/maze/api/lab/{self.name}/{action}", body or {}, token=self.ticket, timeout=timeout)
