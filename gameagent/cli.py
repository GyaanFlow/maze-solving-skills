"""python -m gameagent list | python -m gameagent play <game> [options]"""
from __future__ import annotations

import argparse
import sys
from typing import Optional

from .core.llm import ModelError
from .core.protocol import Unavailable
from .registry import discover, find


def main(argv: Optional[list] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:  # show each line at once, and never stop a game over a character the console cannot print
            stream.reconfigure(errors="replace", line_buffering=True)
        except (AttributeError, ValueError, OSError):
            pass
    argv = list(sys.argv[1:] if argv is None else argv)
    games, problems = discover()
    for key, why in problems.items():
        print(f"warning: game {key} could not be loaded: {why}", file=sys.stderr)
    if argv and argv[0] == "ctl":
        from .control_client import run as control

        return control(argv[1:])
    if not argv or argv[0] in ("-h", "--help"):
        print("usage: python -m gameagent list\n       python -m gameagent play <game> [options]   (add --help for a game's options)\n"
              "       python -m gameagent ctl <command ...>      (drive a game started with --desk; try: ctl help)")
        return 0 if argv else 2
    if argv[0] == "list":
        for key, game in games.items():
            print(f"{key:28s} {game.title}\n{'':28s} {game.exam_url}")
        return 0
    if argv[0] != "play" or len(argv) < 2:
        print("usage: python -m gameagent play <game> [options]", file=sys.stderr)
        return 2
    try:
        game = find(games, argv[1])
    except LookupError as e:
        print(e, file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(prog=f"python -m gameagent play {game.key}", description=game.title)
    game.add_arguments(parser)
    args = parser.parse_args(argv[2:])
    try:
        return game.run(args)
    except ModelError as e:
        print(f"Model problem: {e}", file=sys.stderr)
        return 2
    except Unavailable as e:
        print(f"Game problem: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped by you.")
        return 130
