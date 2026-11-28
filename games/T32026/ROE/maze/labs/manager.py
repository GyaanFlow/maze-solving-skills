"""Keeps the lab games running beside the maze walk, each on its own thread."""
from __future__ import annotations

import threading
from typing import Callable, Optional

from gameagent.core.clock import Clock
from gameagent.core.net import http_json

from . import forecast, incident
from .bugs import BugsDesk
from .client import LabClient, lab_from_link
from .stream import StreamRun

AUTOMATIC = {"incident": incident.play_level, "forecast": forecast.play_level}


class LabManager:
    def __init__(self, origin: str, desk, say: Callable[[str], None] = print, request: Callable[..., dict] = http_json,
                 clock: Optional[Clock] = None, auto: bool = True, auto_stream: bool = False, min_gain: float = 0.4, max_levels: int = 8,
                 background: bool = True) -> None:
        self.origin, self.desk, self.request, self.clock = origin, desk, request, clock or Clock()
        self.auto, self.auto_stream, self.min_gain, self.max_levels, self.background = auto, auto_stream, min_gain, max_levels, background
        self._say, self._lock = say, threading.Lock()
        self.clients: dict = {}
        self.workers: dict = {}
        self.gained: dict = {}
        self.stop = threading.Event()
        self.stream: Optional[StreamRun] = None

    def say(self, text: str) -> None:
        with self._lock:
            self._say(text)

    def _start(self, name: str, work: Callable[[], None]) -> bool:
        worker = self.workers.get(name)
        if worker is not None and worker.is_alive():
            return False

        def guarded() -> None:
            try:
                work()
            except Exception as e:  # one lab failing must not stop the walk or the others
                self.say(f"{name} lab stopped: {type(e).__name__}: {e}")

        if not self.background:
            guarded()
            return True
        self.workers[name] = threading.Thread(target=guarded, daemon=True)
        self.workers[name].start()
        return True

    def register(self, url: str, ticket: str = "") -> Optional[str]:
        """Keep the ticket of a lab link. Returns the lab's name, or None if it is not a lab link. Plays nothing."""
        found = lab_from_link(self.origin, url, ticket)
        if found is None:
            return None
        name, ticket = found
        if name in self.clients:
            self.clients[name].ticket = ticket  # a newer ticket for the same game
        else:
            self.clients[name] = LabClient(self.origin, name, ticket, self.request, self.clock)
        return name

    def attach(self, url: str, ticket: str = "") -> Optional[str]:
        """Take a lab link from the maze. Returns what happens next, or None if it is not a lab link."""
        name = self.register(url, ticket)
        if name is None:
            return None
        if name in AUTOMATIC:
            if self.auto:
                self._start(name, lambda: self.farm(name))
                return f"{name} lab: playing it automatically"
            return f"{name} lab ready: type 'lab {name}'"
        if name == "stream":
            if self.auto_stream:
                return self.start_stream()
            return "stream lab ready (the biggest prize, ONE attempt of 15 minutes): type 'stream check', then 'stream start'"
        if name == "bugs":
            self._start("bugs-task", lambda: self.say(BugsDesk(self.clients["bugs"], self.desk).task()))
            return "bugs lab ready: the task is in the desk folder"
        return f"{name} lab: no built-in player. Your AI agent can play it: ctl labdoc {name}, then ctl labcall {name} task"

    def farm(self, name: str) -> None:
        """Play level after level while a level is still worth the requests."""
        for _ in range(self.max_levels):
            if self.stop.is_set():
                return
            result = AUTOMATIC[name](self.clients[name])
            gained = result.get("gained")
            if gained is None:
                self.say(f"{name} level {result.get('level')}: {result.get('note')}")
                return
            self.gained[name] = self.gained.get(name, 0.0) + float(gained)
            self.say(f"{name} level {result.get('level')}: +{gained} marks (quality {result.get('quality')})")
            if float(gained) < self.min_gain:
                self.say(f"{name}: further levels pay too little, stopping here")
                return
            self.clock.sleep(1.5)

    def start_stream(self) -> str:
        client = self.clients.get("stream")
        if client is None:
            return "Walk to the API desk first."

        def run() -> None:
            self.stream = StreamRun(client, self.desk, self.say)
            right, total = self.stream.check_sandbox()
            self.say(f"stream: the rules answer {right}/{total} sample messages correctly")
            if total and right < 0.9 * total:
                self.say("stream NOT started: fix stream_rules.py in the desk folder first, then 'stream start'")
                return
            self.stream.run(self.stop)

        return "stream: checking the rules on the samples, then starting" if self._start("stream", run) else "The stream is already running."

    def command(self, word: str, rest: str) -> str:
        word, rest = word.lower(), rest.strip().lower()
        if word == "stream":
            client = self.clients.get("stream")
            if client is None:
                return "Walk to the API desk first."
            if rest == "start":
                return self.start_stream()
            if rest == "check":
                try:
                    right, total = StreamRun(client, self.desk, self.say).check_sandbox()
                except Exception as e:
                    return f"stream check failed: {e}"
                return f"The rules in {self.desk.folder} answer {right}/{total} sample messages correctly."
            score = self.stream.score if self.stream else {}
            return f"stream: {score or 'not started'} ('stream check' or 'stream start')"
        if word == "bugs":
            client = self.clients.get("bugs")
            if client is None:
                return "Walk to a bug bounty task first."
            desk = BugsDesk(client, self.desk)
            try:
                if rest in ("check", "submit"):
                    return desk.run(rest == "submit")
                return desk.task()
            except Exception as e:
                return f"bugs: {e}"
        if rest in AUTOMATIC:
            if rest not in self.clients:
                return f"Walk to the {rest} task first."
            return "Started." if self._start(rest, lambda: self.farm(rest)) else "It is already running."
        return self.summary()

    def summary(self) -> str:
        if not self.clients:
            return "No lab found yet."
        running = [n for n, w in self.workers.items() if w.is_alive()]
        return f"labs: {', '.join(sorted(self.clients))}; running: {', '.join(running) or 'none'}; earned automatically: " + \
               (", ".join(f"{k} {v:.2f}" for k, v in self.gained.items()) or "nothing yet")

    def busy(self) -> bool:
        return any(w.is_alive() for w in self.workers.values())
