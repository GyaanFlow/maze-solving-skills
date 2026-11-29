"""Run the API desk's one live stream, reloading your rules whenever the file changes.

In the desk folder: stream_rules.py (edit it when told to), stream-notices.txt (rule changes, with the message
number they start at) and stream-status.json (score, and any message the rules could not answer).
"""
from __future__ import annotations

import shutil
import threading
import types
from pathlib import Path

from gameagent.core.protocol import Unavailable

from . import stream_rules

RULES_FILE = "stream_rules.py"


class StreamRun:
    def __init__(self, client, desk, say, interval: float = 0.4) -> None:
        self.client, self.desk, self.say, self.interval = client, desk, say, interval
        self.client.min_interval = min(self.client.min_interval, interval * 0.8)
        self.path = Path(desk.folder) / RULES_FILE
        if not self.path.exists():
            shutil.copyfile(stream_rules.__file__, self.path)
        self.module = stream_rules
        self._stamp = None
        self.state: dict = {}
        self.notices: list = []
        self.waiting: dict = {}  # seq -> body the rules could not answer yet
        self.history: list = []  # every (seq, body) so far: a changed rule is applied to all of them again
        self._reported: set = set()
        self.score: dict = {}
        self.finished = False
        self.reload()

    # ------------------------------------------------------------------ your rules
    def reload(self) -> bool:
        """Load the rules file if it changed. A broken edit keeps the last good rules."""
        try:
            stamp = (self.path.stat().st_mtime_ns, self.path.stat().st_size)
            if stamp == self._stamp:
                return False
            module = types.ModuleType("desk_stream_rules")
            exec(compile(self.path.read_text(encoding="utf-8"), str(self.path), "exec"), module.__dict__)
            if not callable(getattr(module, "handle", None)):
                raise ValueError("no handle() function")
        except Exception as e:
            self.say(f"stream: your rules file does not load, keeping the previous rules: {type(e).__name__}: {e}")
            self._stamp = stamp if "stamp" in locals() else self._stamp
            return False
        self.module, self._stamp = module, stamp
        return True

    def answer(self, seq: int, body: dict):
        try:
            return self.module.handle(seq, body, self.notices, self.state)
        except Exception as e:  # unknown rule or a bug in the edit: keep the message and say so
            if seq not in self._reported:
                self._reported.add(seq)
                self.say(f"STREAM NEEDS A RULE at message {seq}: {e}. Edit {self.path}")
            self.waiting[seq] = body
            return None

    def replay(self, replies: dict) -> None:
        """Rebuild the order book with the current rules. A message first priced by a wrong rule would otherwise
        keep spoiling every later refund, correction and reconciliation."""
        owed = set(self.waiting) | set(replies)
        self.state, self.waiting = {}, {}
        for seq, body in self.history:
            reply = self.answer(seq, body)
            if reply is not None and seq in owed:
                replies[seq] = reply

    # ------------------------------------------------------------------ before the one attempt
    def check_sandbox(self) -> tuple:
        """(correct, total) of the current rules on the lab's own samples. Uses a throwaway state."""
        sandbox = self.client.call("task").get("sandbox") or {}
        right = total = 0
        state: dict = {}
        notices: list = []
        for seq, (body, expected) in enumerate(zip(sandbox.get("messages") or [], sandbox.get("expected") or []), 1):
            if "notice" in body:
                notices.append(body)
            if expected is None:
                continue
            total += 1
            try:
                right += self.module.handle(seq, body, notices, state) == expected
            except Exception:
                pass
        return right, total

    # ------------------------------------------------------------------ the attempt
    def run(self, stop: threading.Event) -> dict:
        self.client.call("start")
        self.say("stream: started (one attempt, about 15 minutes)")
        after, replies, failures = 0, {}, 0
        while not stop.is_set() and not self.finished:
            if self.reload():
                self.say("stream: rules reloaded")
                self.replay(replies)
            try:
                data = self.client.call("sync", {"after": after, "responses": [{"seq": s, "reply": r} for s, r in sorted(replies.items())],
                                                 "deploy": {"version": 1}}, timeout=12)
                failures = 0
            except Unavailable as e:
                failures += 1
                if failures >= 8:
                    self.say(f"stream: lost the desk: {e}")
                    break
                self.client.clock.sleep(self.interval)
                continue
            for result in data.get("results") or []:
                replies.pop(result.get("seq"), None)
                if result.get("ok") is False and not result.get("late"):
                    self.say(f"STREAM WRONG REPLY at message {result.get('seq')}: check the latest notice and the rules")
            for message in data.get("messages") or []:
                seq, body = int(message.get("seq", 0)), message.get("body") or {}
                if seq <= after:
                    continue
                after = seq
                if "notice" in body:
                    self.notices.append({**body, "seq": seq})
                    self.desk.write("stream-notices.txt", "\n\n".join(f"message {n['seq']}, applies from {n.get('effective_from')}: {n['notice']}"
                                                                     for n in self.notices))
                    self.say(f"STREAM NOTICE (applies from message {body.get('effective_from')}): {body['notice']}")
                self.history.append((seq, body))
                reply = self.answer(seq, body)
                if reply is not None:
                    replies[seq] = reply
            self.score = data.get("score") or self.score
            self.finished = bool(data.get("finished"))
            self.desk.write("stream-status.json", {"message": after, "score": self.score, "finished": self.finished,
                                                   "unanswered": [{"message": s, "body": b} for s, b in sorted(self.waiting.items())[-5:]]})
            if not replies:  # with a reply waiting, send it at once: late replies earn nothing
                self.client.clock.sleep(self.interval)
        self.say(f"stream: over. earned {self.score.get('earned')} ({self.score.get('correct')} correct)")
        return self.score
