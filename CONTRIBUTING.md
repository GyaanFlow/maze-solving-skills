# Contributing

Thank you. Small, tested changes are the easiest to merge.

## Set up

```bash
git clone <your fork>
cd maze-solving-skills
python -m unittest discover -s tests -t .
```

No packages to install. The full suite takes about three minutes (some tests run a real local server).

## Most useful contributions

1. **A task the calculators declined.** Add the wording to `games/T32026/ROE/maze/calculators.py`: match the whole
   task, return `None` on anything unexpected (extra rules, inconsistent data), and add the prompt and the accepted
   answer to a test. Remove anything personal from the prompt.
2. **A new stream rule or incident signal**, with a test.
3. **A player for a new lab** (`games/.../maze/labs/<name>.py` with `play_level(client)`; register in `manager.py`).
4. **A difference between the simulator and the real server**, reproduced in `sim.py` with a test.
5. **A new game.**

## Add a game

1. Copy `games/_template` to `games/<name>/` (or `games/<TERM>/<EXAM>/<name>/`), with an empty `__init__.py` in each
   new folder.
2. Fill the four marked parts in `game.py`: policy, simulator, agent loop, connection.
3. `python -m gameagent list` shows it. No other file changes.
4. Add `tests/test_<name>.py`: many simulator seeds, a wrong model, failures, and a check that nothing outside the
   allow list is sent.

## Rules

- Standard library only; Python 3.10+; works on Windows, macOS and Linux.
- Read [docs/RESPONSIBLE-USE.md](docs/RESPONSIBLE-USE.md). Changes that act as a person, forge results or overload
  servers are not accepted.
- Never commit `runs/`, links, tickets, keys, receipts or email addresses.

## Reporting a run

Open an issue with: the maze id and date, what you expected, what happened, and the relevant lines of
`runs/journal-*.jsonl`. The journal removes tokens and email addresses, but **read it before posting**, and never
attach `result-*.txt`.
