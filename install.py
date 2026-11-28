#!/usr/bin/env python3
"""Install the tds-roe-game-solver skill, with its engine, into your AI agent's skills folder.

    python install.py --all                 every supported agent, for your user account
    python install.py --agent claude        claude | codex | opencode | antigravity
    python install.py --project path/to/dir for one project only
    python install.py --dest some/skills    any other skills folder
    add --dry-run to see what would happen, or --uninstall to remove it

Only folders this installer created (they contain a marker file) are ever replaced or removed.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "tds-roe-game-solver"
MARKER = ".installed-by-tds-roe-game-solver"
ENGINE = ("gameagent", "games", "LICENSE")

# user-level skills folders, from each product's documentation (checked 28 Nov 2026)
AGENTS = {
    "claude": ".claude/skills",                 # Claude Code (also read by OpenCode)
    "codex": ".agents/skills",                  # Codex CLI (also read by OpenCode)
    "opencode": ".config/opencode/skills",      # OpenCode's own folder
    "antigravity": ".gemini/config/skills",     # Google Antigravity
}
ALL = ("claude", "codex", "antigravity")        # OpenCode already reads the first two
PROJECT_FOLDERS = (".agents/skills", ".claude/skills")


def targets(args: argparse.Namespace) -> list:
    found = []
    home = Path(args.home) if args.home else Path.home()
    if args.all:
        found += [home / AGENTS[name] for name in ALL]
    found += [home / AGENTS[name] for name in args.agent]
    if args.project:
        project = Path(args.project).resolve()
        if not project.is_dir():
            raise SystemExit(f"no such project folder: {project}")
        found += [project / folder for folder in PROJECT_FOLDERS]
    found += [Path(d).resolve() for d in args.dest]
    return list(dict.fromkeys(found))


def ours(folder: Path) -> bool:
    return (folder / MARKER).is_file()


def install(skills: Path, dry_run: bool) -> str:
    destination = skills / NAME
    if destination.exists() and not ours(destination):
        return f"skipped {destination}: it exists and was not created by this installer"
    if dry_run:
        return f"would install to {destination}"
    if destination.exists():
        shutil.rmtree(destination)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "runs")
    shutil.copytree(ROOT / "skills" / NAME, destination, ignore=ignore)
    (destination / MARKER).write_text("created by install.py; safe to delete this folder\n", encoding="utf-8")
    engine = destination / "engine"
    engine.mkdir()
    for item in ENGINE:
        source = ROOT / item
        if source.is_dir():
            shutil.copytree(source, engine / item, ignore=ignore)
        elif source.is_file():
            shutil.copy2(source, engine / item)
    return f"installed to {destination}"


def uninstall(skills: Path, dry_run: bool) -> str:
    destination = skills / NAME
    if not destination.exists():
        return f"nothing at {destination}"
    if not ours(destination):
        return f"left {destination} alone: it was not created by this installer"
    if dry_run:
        return f"would remove {destination}"
    shutil.rmtree(destination)
    return f"removed {destination}"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--all", action="store_true", help="install for every supported agent")
    p.add_argument("--agent", action="append", default=[], choices=sorted(AGENTS), help="one agent (repeatable)")
    p.add_argument("--project", help="install into a project folder")
    p.add_argument("--dest", action="append", default=[], help="install into this skills folder (repeatable)")
    p.add_argument("--uninstall", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--home", help=argparse.SUPPRESS)  # used by the tests
    args = p.parse_args(argv)
    if sys.version_info < (3, 10):
        raise SystemExit("Python 3.10 or newer is needed.")
    places = targets(args)
    if not places:
        p.print_help()
        return 2
    action = uninstall if args.uninstall else install
    messages = [action(place, args.dry_run) for place in places]
    print("\n".join(messages))
    if not args.uninstall and not args.dry_run:
        print("\nRestart your agent, then ask it: \"use the tds-roe-game-solver skill and check it works offline\".")
    return 1 if any(m.startswith("skipped") for m in messages) else 0


if __name__ == "__main__":
    raise SystemExit(main())
