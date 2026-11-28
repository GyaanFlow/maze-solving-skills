"""Run the engine from anywhere: `python run.py play maze --desk`.

Looks for the engine next to the installed skill (../engine) and, inside the repository, at its root.
Your files (runs/) are written to the folder you start it from.
"""
import sys
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent


def engine() -> Path:
    for folder in (SKILL / "engine", SKILL.parent.parent):
        if (folder / "gameagent" / "cli.py").is_file() and (folder / "games").is_dir():
            return folder
    raise SystemExit("The engine was not found. Reinstall the skill with install.py from the repository.")


if __name__ == "__main__":
    if sys.version_info < (3, 10):
        raise SystemExit("Python 3.10 or newer is needed.")
    sys.path.insert(0, str(engine()))
    from gameagent.cli import main

    raise SystemExit(main())
