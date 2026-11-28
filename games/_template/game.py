"""TEMPLATE: copy this folder anywhere under games/ (a brand-new kind of game is welcome: games/<name>/).

The registry finds the copy by itself. Folders starting with "_" (this one) are not listed.

A game is: observe -> choose -> act, within a policy. Fill in the four marked parts. The tiny counting game
below runs as it is, so you can change it one piece at a time.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from gameagent.core.answering import Solver, Task
from gameagent.core.journal import Journal
from gameagent.core.llm import Model
from gameagent.core.policy import Policy
from gameagent.options import add_common_arguments, build_solver
from gameagent.registry import Game

# 1) POLICY: every command the agent may send. Put anything meant for a person in person_only.
POLICY = Policy(allowed={"look", "answer"}, person_only={"submit_final": "submit your final result"}, field="op")


class Simulator:
    """2) SIMULATOR: an offline stand-in, so you can test without using real attempts."""

    def __init__(self, seed: int) -> None:
        self.a, self.b, self.score = seed + 1, seed + 2, 0

    def send(self, command: dict) -> dict:
        if command["op"] == "look":
            return {"title": "Sum", "prompt": f"What is {self.a} + {self.b}?", "answer_type": "number"}
        if command["op"] == "answer":
            correct = command["value"] == str(self.a + self.b)
            self.score += int(correct)
            return {"correct": correct}
        return {}


class SimModel(Model):
    name = "sim"

    def __init__(self, sim: Simulator) -> None:
        self.sim = sim

    def complete(self, system: str, prompt: str) -> str:
        return f"ANSWER: {self.sim.a + self.sim.b}"


def play(send, solver: Solver, journal: Journal) -> bool:
    """3) AGENT: your loop. Check the policy before every command."""

    def command(data: dict) -> dict:
        POLICY.check(data)
        journal.write("command", data)
        return send(data)

    seen = command({"op": "look"})
    proposal = solver.solve(Task(title=seen["title"], prompt=seen["prompt"], answer_type=seen["answer_type"]))
    if not proposal.confident:
        print(f"For you: {seen['prompt']} (best guess: {proposal.answer})")
        return False
    return bool(command({"op": "answer", "value": proposal.answer}).get("correct"))


def add_arguments(p: argparse.ArgumentParser) -> None:
    add_common_arguments(p)


def run(args: argparse.Namespace) -> int:
    """4) CONNECT: build the real client here. Use gameagent.core (ws, protocol, net) rather than new code."""
    if args.sim is None:
        print("This template only has a simulator. Run with --sim 1.")
        return 2
    sim = Simulator(args.sim)
    solver = build_solver(args)
    if not solver.models:
        solver = Solver([SimModel(sim)], use_code=False)
    solved = play(sim.send, solver, Journal(Path(args.logs) / "template.jsonl"))
    print("solved" if solved else "not solved")
    return 0


GAME = Game(title="Template game", exam_url="https://exam.sanand.workers.dev/", add_arguments=add_arguments, run=run)
