"""Command/response layer for JSON game protocols: commands carry an "id", replies are {"t": "ok"|"err", "id": ...},
and several messages may arrive as {"t": "batch", "m": [...]}. Works over any channel with send_text(),
recv_text(timeout) and close(). Everything game-specific is passed in by the game."""
from __future__ import annotations

import itertools
import json
import random
from typing import Any, Callable, Iterable, Mapping, Optional

from .clock import Clock
from .journal import Journal
from .policy import Policy
from .ws import WsClosed, WsError



class CommandError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


class Unavailable(Exception):
    """The game cannot be reached (closed, reset, or the sign-in expired)."""


class Connection:
    def __init__(self, open_channel: Callable[[], Any], on_event: Callable[[dict], None], policy: Policy, clock: Optional[Clock] = None,
                 journal: Optional[Journal] = None, max_reconnects: int = 8, resendable: Iterable[str] = (),
                 fatal_close: Optional[Mapping[int, str]] = None, hello: Optional[Callable[[float], list]] = None,
                 keepalive: Optional[str] = "ping", keepalive_seconds: float = 20.0) -> None:
        self._open = open_channel
        self.on_event = on_event
        self.clock = clock or Clock()
        self.policy = policy  # required: no game gets a permissive default
        self.resendable = frozenset(resendable)  # commands that are safe to send twice
        self.fatal_close = dict(fatal_close or {})
        self.hello = hello
        self.keepalive, self.keepalive_seconds = keepalive, keepalive_seconds
        self.journal = journal or Journal()
        self.max_reconnects = max_reconnects
        self.channel: Any = None
        self.reconnects = 0
        self._ids = itertools.count(1)
        self._replies: dict[str, dict] = {}
        self._waiting: set[str] = set()
        self._last_ping = 0.0

    # ------------------------------------------------------------------ connection
    def connect(self) -> None:
        failures = 0
        while True:
            try:
                self.channel = self._open()
                self._last_ping = self.clock.now_ms()
                for message in (self.hello(self.clock.now_ms()) if self.hello else []):
                    self._raw_send(json.dumps(message))
                return
            except (WsError, WsClosed, OSError) as e:
                failures += 1
                self.journal.write("connect_failed", str(e))
                if failures > self.max_reconnects:
                    raise Unavailable(f"could not connect after {failures} tries: {e}") from None
                self.clock.sleep(min(10.0, 0.5 * 2 ** failures) * (0.7 + random.random() * 0.6))

    def close(self) -> None:
        if self.channel is not None:
            try:
                self.channel.close()
            finally:
                self.channel = None

    def _lost(self, error: Exception) -> None:
        self.journal.write("disconnected", str(error))
        if getattr(error, "code", None) in self.fatal_close:
            raise Unavailable(self.fatal_close[error.code])
        self.close()
        self.reconnects += 1
        if self.reconnects > self.max_reconnects * 3:
            raise Unavailable("the connection keeps dropping")
        self.connect()

    def _raw_send(self, text: str) -> None:
        self.channel.send_text(text)

    # ------------------------------------------------------------------ messages
    def _receive(self, timeout: float) -> bool:
        if self.channel is None:
            self.connect()
        text = self.channel.recv_text(timeout)
        if text is None:
            return False
        if text == "pong":
            return True
        try:
            message = json.loads(text)
        except ValueError:
            self.journal.write("bad_message", text[:200])
            return True
        self._dispatch(message)
        return True

    def _dispatch(self, message: Any) -> None:
        if not isinstance(message, dict):
            return
        kind = message.get("t")
        if kind == "batch":
            for item in message.get("m") or []:
                self._dispatch(item)
            return
        if kind in ("ok", "err") and message.get("id") in self._waiting:
            self._replies[message["id"]] = message
            return
        self.journal.write("event", message)
        try:
            self.on_event(message)
        except Exception as e:  # a surprising message shape must not stop the game
            self.journal.write("event_error", f"{kind}: {type(e).__name__}: {e}")

    def pump(self, seconds: float = 0.0) -> None:
        """Process incoming messages for `seconds` and keep the connection alive."""
        end = self.clock.now_ms() + seconds * 1000.0
        overdue = 0
        while True:
            if self.channel is None:
                self.connect()
            try:
                if self.keepalive and self.clock.now_ms() - self._last_ping > self.keepalive_seconds * 1000:
                    self._last_ping = self.clock.now_ms()
                    self._raw_send(self.keepalive)
                left = max(0.0, (end - self.clock.now_ms()) / 1000.0)
                got = self._receive(min(left, 1.0) if left else 0.0)
            except (WsClosed, WsError, OSError) as e:
                self._lost(e)
                got = False
            if self.clock.now_ms() >= end:
                overdue += 1
                if not got or overdue > 200:  # a busy game never falls silent: take what is queued, then move on
                    return

    def command(self, cmd: dict, timeout: float = 15.0) -> dict:
        self.policy.check(cmd)  # raises before anything is sent
        for attempt in range(2):
            if self.channel is None:
                self.connect()
            cid = f"a{next(self._ids)}"
            self._waiting.add(cid)
            self.journal.write("command", cmd)
            try:
                self._raw_send(json.dumps({**cmd, "id": cid}))
                end = self.clock.now_ms() + timeout * 1000.0
                while cid not in self._replies:
                    left = (end - self.clock.now_ms()) / 1000.0
                    if left <= 0:
                        raise CommandError("timeout", f"no reply to '{cmd.get('t')}' in {timeout:.0f}s")
                    self._receive(min(left, 1.0))
                reply = self._replies.pop(cid)
            except (WsClosed, WsError, OSError) as e:
                self._lost(e)
                # an answer may or may not have reached the maze: never send it twice automatically
                if attempt == 0 and cmd.get("t") in self.resendable:
                    continue
                raise CommandError("offline", "the connection dropped; the command may not have arrived") from None
            finally:
                self._waiting.discard(cid)
            self.journal.write("reply", reply)
            if reply.get("t") == "err":
                raise CommandError(str(reply.get("code") or "error"), str(reply.get("message") or ""))
            result = reply.get("r")
            return result if isinstance(result, dict) else {"value": result}
        raise CommandError("offline", "the connection dropped")
