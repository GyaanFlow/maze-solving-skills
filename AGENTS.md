# For AI agents working in this repository

**To play a game with the user:** follow [skills/tds-roe-game-solver/SKILL.md](skills/tds-roe-game-solver/SKILL.md).

**To change the code:**

- Python 3.10+, standard library only. No new dependencies.
- Run `python -m unittest discover -s tests -t .` before saying anything works. A change in behaviour needs a test
  that fails without it; mirror real server behaviour in the simulator.
- Never add a command to the allow list that acts as a person (see [docs/RESPONSIBLE-USE.md](docs/RESPONSIBLE-USE.md)).
- Never write links, tickets, keys, receipts or email addresses into files, tests, logs or commits.
- Keep exam-specific wording inside that game's folder; shared code stays game-independent.
- Map of the code: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). How to add a game: [CONTRIBUTING.md](CONTRIBUTING.md).
