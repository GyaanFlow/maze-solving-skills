# Changelog

## 0.6.0 (2026-11-29)

- `ctl auto explore`: the walk explores while the agent thinks, without opening anything.
- Every control reply carries a clock (seconds left, marks, time since the last reply); `spots` shows walking time.
- Skill guide: first-five-minutes checklist, time budgeting, answer checks, command timeouts; third-person description.

## 0.5.0 (2026-11-28)

- Agent control: `ctl` commands that return JSON (state, explore, open, submit, web tasks, rooms, movement), so the
  AI agent plays the game itself instead of relying on fixed solvers.
- Any lab, including unknown ones: `lab`, `labdoc`, `labcall`, and `script run` for the agent's own live code.
- `--manual` mode. The skill was rewritten around the agent as the player.

## 0.4.0 (2026-11-28)

First community release, by Gaurav Tomar.

- Agent skill `tds-roe-game-solver` for Claude Code, Codex, OpenCode and Antigravity, with an installer.
- Desk mode: any AI agent drives the game and answers questions through files.
- Lab games: live stream with reloadable rules, incident desk, food stall forecasting, bug bounty workflow; a
  standalone `play lab` command.
- Room record and forensics answers; `rooms` and `goto` commands.
- Calculators for the wordings seen up to the v4 practice maze.

## 0.3.0

- Maze agent: exploration, one-way observatory, task page, built-in calculators, parallel model attempts, rehearsal
  server.

## 0.2.0

- Shared core (WebSocket, protocol, allow list, solver, model adapters, sandbox, journal) and the first maze agent.
