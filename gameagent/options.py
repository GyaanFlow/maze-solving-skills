"""Command-line options every game shares, so they behave the same everywhere."""
from __future__ import annotations

import argparse
import os

from .core.answering import Solver
from .core.llm import make_model


def add_common_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--model", action="append", default=[], metavar="PROVIDER:NAME",
                   help="claude:claude-opus-5-5, openai:<model>, command:<program>, or human. Repeat to cross-check between models.")
    p.add_argument("--min-agree", type=int, default=2, help="attempts that must agree before submitting (default 2)")
    p.add_argument("--no-code", action="store_true", help="do not run model-written calculation programs")
    p.add_argument("--confirm", action="store_true", help="ask you before every submission")
    p.add_argument("--max-tries", type=int, default=1, help="submissions per task before it is handed to you (default 1)")
    p.add_argument("--inbox", default="", metavar="FILE", help="also take commands from lines appended to this file")
    p.add_argument("--yes", action="store_true", help="enter the game without asking")
    p.add_argument("--logs", default="runs", help="folder for the journal and your result (default: runs)")
    p.add_argument("--sim", type=int, metavar="SEED", help="play the built-in offline simulator instead of the real game")


def build_solver(args: argparse.Namespace) -> Solver:
    """Raises gameagent.core.llm.ModelError for a model that cannot be used."""
    specs = args.model or ([os.environ["GAME_MODEL"]] if os.environ.get("GAME_MODEL") else [])
    return Solver([make_model(spec) for spec in specs], use_code=not args.no_code, min_agree=args.min_agree)
