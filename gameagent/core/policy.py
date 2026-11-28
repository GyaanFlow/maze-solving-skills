"""What a program may send to a game, and what only the player may do.

Every game declares an allow list. Anything not listed is refused before it leaves your computer, so a command
the game adds later stays blocked until someone decides it is safe.
"""
from __future__ import annotations

from typing import Iterable, Mapping, Optional


class PolicyError(Exception):
    """The agent refused to send a command."""

    def __init__(self, command: str, reason: str) -> None:
        super().__init__(f"'{command}' refused: {reason}")
        self.command = command
        self.reason = reason


class Policy:
    def __init__(self, allowed: Iterable[str], person_only: Optional[Mapping[str, str]] = None, optional: Iterable[str] = (),
                 allow_optional: bool = False, field: str = "t") -> None:
        self.allowed = frozenset(allowed)
        self.person_only = dict(person_only or {})
        self.optional = frozenset(optional)
        self.allow_optional = allow_optional
        self.field = field

    def check(self, cmd: dict) -> None:
        name = str(cmd.get(self.field, ""))
        if name in self.person_only:  # checked first: nothing can allow these
            raise PolicyError(name, f"only you can {self.person_only[name]}; do it in your browser")
        if name in self.allowed:
            return
        if name in self.optional:
            if self.allow_optional:
                return
            raise PolicyError(name, "it spends something of yours (enable it explicitly)")
        raise PolicyError(name or "?", "unknown command")
