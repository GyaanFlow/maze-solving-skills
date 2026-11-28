"""Find every game automatically: any `game.py` under `games/`, at any depth, that defines `GAME`.

Adding a game never needs a change here. A broken game is reported and the others keep working. Folders
starting with "_" (the template) are skipped.
"""
from __future__ import annotations

import argparse
import importlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

GAMES_ROOT = Path(__file__).resolve().parent.parent / "games"


@dataclass(frozen=True)
class Game:
    title: str
    exam_url: str
    add_arguments: Callable[[argparse.ArgumentParser], None]
    run: Callable[[argparse.Namespace], int]
    aliases: tuple = ()
    key: str = ""  # filled in from the folder: "T32026/ROE/maze"


def discover(root: Path = GAMES_ROOT) -> tuple[dict, dict]:
    """({key: Game}, {key: why it failed to load})."""
    games: dict = {}
    problems: dict = {}
    for module_file in sorted(root.rglob("game.py")):
        parts = module_file.relative_to(root).parts[:-1]
        if not parts or any(p.startswith(("_", ".")) for p in parts):
            continue
        key = "/".join(parts)
        try:
            module = importlib.import_module(".".join((root.name, *parts, "game")))
            game = module.GAME
            if not isinstance(game, Game):
                raise TypeError("GAME must be a gameagent.registry.Game")
            games[key] = Game(game.title, game.exam_url, game.add_arguments, game.run, game.aliases, key)
        except Exception as e:  # report it, keep the rest usable
            problems[key] = f"{type(e).__name__}: {e}"
    return games, problems


def find(games: dict, wanted: str) -> Game:
    """Match a full key, an alias, or an unambiguous ending ("maze")."""
    want = wanted.strip().strip("/").lower()
    exact = [g for k, g in games.items() if k.lower() == want or want in (a.lower() for a in g.aliases)]
    matches = exact or [g for k, g in games.items() if k.lower().endswith("/" + want)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise LookupError(f"no game called '{wanted}'. Run: python -m gameagent list")
    raise LookupError(f"'{wanted}' matches several games: {', '.join(g.key for g in matches)}")
