"""One lab game on its own, for people who walk the maze in the browser.

On the lab page select "Copy my ticket" (under "For agents and scripts"), then:
    python -m gameagent play lab --lab incident
The ticket is asked for at a hidden prompt (or read from LAB_TICKET) and is never saved.
"""
from __future__ import annotations

import argparse
import getpass
import os
import threading
import time
from pathlib import Path

from gameagent.core.desk import Desk
from gameagent.core.net import follow_file
from gameagent.core.protocol import Unavailable
from gameagent.registry import Game

from ..maze.game import maze_origin
from ..maze.labs.manager import AUTOMATIC, LabManager

NAMES = ("incident", "forecast", "stream", "bugs")


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--lab", required=True, choices=NAMES, help="which lab game your ticket belongs to")
    p.add_argument("--levels", type=int, default=8, help="most levels to play automatically (incident, forecast)")
    p.add_argument("--min-gain", type=float, default=0.4, help="stop when a level earns less than this")
    p.add_argument("--logs", default="runs", help="folder for the desk files (default: runs)")


def run(args: argparse.Namespace) -> int:
    origin = maze_origin()
    ticket = os.environ.get("LAB_TICKET") or getpass.getpass("Paste your lab ticket (it stays hidden), then press Enter: ")
    ticket = ticket.strip().strip("\"'")
    if not ticket:
        raise Unavailable("no ticket given")
    desk = Desk(Path(args.logs) / "desk")

    def say(text: str) -> None:
        print(text, flush=True)
        desk.log(text)

    labs = LabManager(origin, desk, say, auto=False, max_levels=args.levels, min_gain=args.min_gain, background=args.lab == "stream")
    labs.attach(f"{origin}/maze/lab/{args.lab}.html", ticket)
    if args.lab in AUTOMATIC:
        labs.farm(args.lab)
        say(labs.summary())
        return 0
    inbox = Path(args.logs) / "inbox.txt"
    lines: list = []
    stop = threading.Event()
    follow_file(inbox, lines.append, stop)

    def keyboard() -> None:
        try:
            while True:
                lines.append(input())
        except (EOFError, OSError):
            pass

    threading.Thread(target=keyboard, daemon=True).start()
    say(f"Desk folder: {desk.folder.resolve()}")
    say(f"Type '{args.lab} check', then '{args.lab} {'start' if args.lab == 'stream' else 'submit'}'; 'quit' ends. "
        f"The same lines added to {inbox.resolve()} work too.")
    try:
        while True:
            if lines:
                word, _, rest = lines.pop(0).strip().partition(" ")
                if word in ("quit", "q"):
                    break
                if word:
                    say(labs.command(word, rest))
            if labs.stream is not None and labs.stream.finished:
                break
            time.sleep(0.2)
    finally:
        labs.stop.set()
        stop.set()
    return 0


GAME = Game(title="T3 2026 ROE maze lab games", exam_url="https://exam.sanand.workers.dev/tds-2026-09-roe-practice",
            add_arguments=add_arguments, run=run, aliases=("maze-lab",))
