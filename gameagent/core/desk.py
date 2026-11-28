"""A folder through which any AI agent (or you) can drive a running game: no API key and no screen control.

    status.json   where the game stands, rewritten every few seconds
    events.log    everything the game agent says, one line each
    q-3.txt       a question that needs answering ...
    a-3.txt       ... answered by writing this file (SKIP to pass it on)
    ../inbox.txt  commands, one per line
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from .journal import redact
from .llm import Model, ModelError


class Desk:
    def __init__(self, folder: str | Path, fresh: bool = False) -> None:
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._questions = 0
        if fresh:  # old answers must never be read for new questions
            for pattern in ("q-*.txt", "a-*.txt", "events.log", "status.json"):
                for old in self.folder.glob(pattern):
                    old.unlink(missing_ok=True)

    def log(self, text: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {redact(str(text))}".replace("\r", "")
        with self._lock:
            try:
                with (self.folder / "events.log").open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass  # logging must never stop a game

    def write(self, name: str, data) -> Path:
        """Replace a file in one step, so a reader never sees half of it. Sign-in secrets are removed from data;
        task content (including any addresses in it) is kept, because the player has to read it."""
        path = self.folder / name
        text = data if isinstance(data, str) else json.dumps(redact(data, emails=False), indent=1, ensure_ascii=False, default=str)
        temporary = path.with_name(path.name + ".part")
        try:
            temporary.write_text(text, encoding="utf-8")
            os.replace(temporary, path)
        except OSError:
            pass
        return path

    def ask(self, question: str, timeout: float = 150.0) -> str | None:
        """Write a question and wait for its answer file. None if nobody answered in time."""
        with self._lock:
            self._questions += 1
            number = self._questions
        answer = self.folder / f"a-{number}.txt"
        answer.unlink(missing_ok=True)
        self.write(f"q-{number}.txt", question)
        self.log(f"QUESTION q-{number}.txt is waiting: write the answer to a-{number}.txt (or SKIP) within {timeout:.0f} s")
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if answer.exists():
                time.sleep(0.15)  # let the writer finish
                try:
                    text = answer.read_text(encoding="utf-8-sig", errors="replace").strip()
                except OSError:
                    continue
                if text:
                    return None if text.upper() == "SKIP" else text
            time.sleep(0.2)
        self.log(f"q-{number} was not answered in time")
        return None


class DeskModel(Model):
    """The AI agent watching the desk answers. Its answer counts on its own, like yours would."""

    name = "desk"
    authority = True

    def __init__(self, desk: Desk | None = None, timeout: float = 140.0) -> None:
        self.desk, self.timeout = desk, timeout

    def complete(self, system: str, prompt: str) -> str:
        if self.desk is None:
            self.desk = Desk(os.environ.get("GAME_DESK") or "runs/desk")
        answer = self.desk.ask(f"{system}\n\n{prompt}", self.timeout)
        if answer is None:
            raise ModelError("no answer from the desk")
        return f"ANSWER:\n{answer}"
