"""Bug bounty: write tests that expose faulty versions of a program you cannot see.

The AI agent (or you) supplies the thinking, in the desk folder:
    bugs-reference.py   def expected(case: dict): ...   a correct implementation of the written rules
    bugs-tests.json     [{"input": {...}}, ...]          boundary cases ("expected" is filled from the reference)
The reference must reproduce the worked examples before anything is sent. The first check of a level is free;
tests are only submitted when every expected value is accepted.
"""
from __future__ import annotations

import json
import types
from pathlib import Path


class BugsDesk:
    def __init__(self, client, desk) -> None:
        self.client, self.desk = client, desk
        self.folder = Path(desk.folder)

    def task(self) -> str:
        state = self.client.call("task")
        task = state.get("task")
        if not task:
            return "No bug bounty level is open."
        self.desk.write("bugs-task.json", {"level": state.get("level"), "task": task, "checks": state.get("checks")})
        return (f"Bug bounty level {state.get('level')} written to bugs-task.json. Write bugs-reference.py and bugs-tests.json "
                f"(at most {task.get('max_tests')} tests), then 'bugs check'.")

    def tests(self, task: dict) -> list:
        """The tests to send, with expected values from the reference. Raises ValueError with what to fix."""
        try:
            cases = json.loads((self.folder / "bugs-tests.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as e:
            raise ValueError(f"bugs-tests.json cannot be read: {e}") from None
        if not isinstance(cases, list) or not cases or not all(isinstance(c, dict) and isinstance(c.get("input"), dict) for c in cases):
            raise ValueError('bugs-tests.json must be a list like [{"input": {...}}]')
        limit = int(task.get("max_tests") or len(cases))
        if len(cases) > limit:
            raise ValueError(f"{len(cases)} tests, but at most {limit} are allowed")
        reference = self.folder / "bugs-reference.py"
        expected = None
        if reference.exists():
            module = types.ModuleType("desk_bugs_reference")
            try:
                exec(compile(reference.read_text(encoding="utf-8-sig"), str(reference), "exec"), module.__dict__)
                expected = module.expected
                wrong = [(e["input"], e["expected"], expected(dict(e["input"]))) for e in task.get("examples", [])]
            except Exception as e:
                raise ValueError(f"bugs-reference.py failed: {type(e).__name__}: {e}") from None
            wrong = [w for w in wrong if w[1] != w[2]]
            if wrong:
                raise ValueError(f"the reference disagrees with a worked example (input, should be, reference says): {wrong[0]}")
        filled = []
        for case in cases:
            if expected is not None:
                try:
                    filled.append({"input": case["input"], "expected": expected(dict(case["input"]))})
                except Exception as e:
                    raise ValueError(f"the reference failed on {case['input']}: {type(e).__name__}: {e}") from None
            elif "expected" in case:
                filled.append({"input": case["input"], "expected": case["expected"]})
            else:
                raise ValueError("give 'expected' for every test, or write bugs-reference.py")
        return filled

    def run(self, submit: bool) -> str:
        state = self.client.call("task")
        task = state.get("task")
        if not task:
            return "No bug bounty level is open."
        try:
            tests = self.tests(task)
        except ValueError as e:
            return f"Not sent: {e}"
        if not submit:
            cost = (state.get("checks") or {}).get("next_cost")
            result = self.client.call("check", {"tests": tests})
            feedback = result.get("feedback") or {}
            return f"Check (cost {cost or 0:g} of the level): quality {result.get('quality')}. {feedback.get('message', '')}"
        result = self.client.call("submit", {"tests": tests})
        for name in ("bugs-tests.json", "bugs-reference.py"):  # the next level has new rules
            path = self.folder / name
            if path.exists():
                path.replace(path.with_name(f"level{state.get('level')}-{name}"))
        return f"{result.get('message') or result}. " + self.task()
