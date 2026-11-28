"""Tasks "on another website": the maze's own task page, used exactly as the page itself uses it.

The page reads the question with the ticket from your link, sends your answer to be checked, and shows a code for
the maze when the answer is right. Only that page on the maze's own address is handled; anything else (the exam
website, the puzzle table, a lab game) stays with you.
"""
from __future__ import annotations

from typing import Callable, Optional
from urllib.parse import parse_qs, quote, urlsplit

from gameagent.core.net import http_json

PAGE = "/maze/ext"


class WebsiteTasks:
    def __init__(self, origin: str, request: Callable[..., dict] = http_json, timeout: float = 25.0) -> None:
        self.origin = origin.rstrip("/")
        self.request = request
        self.timeout = timeout

    def ticket_from(self, url: str, ticket: str = "") -> Optional[str]:
        """The ticket, only if `url` really is the task page on the maze's own address."""
        try:
            there, here = urlsplit(str(url)), urlsplit(self.origin)
        except ValueError:
            return None
        if (there.scheme, there.netloc.lower()) != (here.scheme, here.netloc.lower()) or there.path.rstrip("/") != PAGE:
            return None
        if ticket:
            return str(ticket)
        for chunk in (there.fragment, there.query):
            values = parse_qs(chunk).get("ticket")
            if values:
                return values[0]
        return None

    def task(self, ticket: str) -> dict:
        """{title, prompt, hints}. Raises gameagent.core.protocol.Unavailable if the page refuses."""
        return self.request(f"{self.origin}/maze/api/ext/task?ticket={quote(ticket, safe='')}", timeout=self.timeout)

    def check(self, ticket: str, answer: str) -> dict:
        """{correct, message, token}. Sends one answer; never repeated automatically."""
        return self.request(f"{self.origin}/maze/api/ext/check", {"ticket": ticket, "answer": answer}, timeout=self.timeout)
