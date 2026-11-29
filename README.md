# TDS ROE Game Solver

[![tests](https://github.com/GyaanFlow/maze-solving-skills/actions/workflows/tests.yml/badge.svg)](https://github.com/GyaanFlow/maze-solving-skills/actions/workflows/tests.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![Licence: MIT](https://img.shields.io/badge/licence-MIT-green)

**By [Gaurav Tomar](https://github.com/GyaanFlow).** An agent and an **AI agent skill** for the game in the TDS (Tools in Data Science) ROE: the maze
and its lab games.
**Your AI agent is the player** (Claude Code, Codex, OpenCode, Antigravity or any other that runs shell commands).
It drives the maze command by command, reads every task, solves it, and plays any lab, including ones nobody has seen.
The Python engine keeps the connection, finds routes, guards your secrets and refuses people-only actions.
**No API key needed, no third-party packages.**

> Community project. Not affiliated with IIT Madras or the course. Read [Responsible use](docs/RESPONSIBLE-USE.md)
> and your exam's rules before using it for anything graded.

## Quick start (3 minutes)

You need [Python 3.10 or newer](https://www.python.org/downloads/) and git.

```bash
git clone https://github.com/GyaanFlow/maze-solving-skills.git
cd maze-solving-skills
python -m gameagent play maze --sim 1
```

That last line plays an offline simulator: nothing is contacted and no attempt is used. If it ends with
`marks. Visited ...`, your computer is ready.

### Option A: with your AI agent (recommended)

```bash
python install.py --all
```

Restart your agent and say: *"Use the tds-roe-game-solver skill. Check it works offline, then help me play the maze."*
It will ask you to run one command in your own terminal:

```bash
python <skill folder>/scripts/run.py play maze --desk
```

You paste your **Open the maze** link at the hidden prompt and type `y`. The agent watches `runs/desk/`, answers
questions, edits the live-stream rules and tells you what is yours. Details per agent: [docs/AGENTS-SETUP.md](docs/AGENTS-SETUP.md).

### Option B: on your own

```bash
python -m gameagent play maze
```

The built-in calculators and lab players work with no model. To let a model answer the rest:

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

```bash
./start.sh
```

Both ask for a model (optional), read its key without showing it, test it, then ask for your maze link.

## How your agent plays

```bash
python <skill folder>/scripts/run.py ctl state                      # everything seen, marks, time
python <skill folder>/scripts/run.py ctl open <spot>                # the exact task text
python <skill folder>/scripts/run.py ctl submit <spot> <answer>     # walk there and answer
python <skill folder>/scripts/run.py ctl lab <spot>                 # open a lab, then labdoc and labcall
```

Each command returns JSON. Full list: [driving the game](skills/tds-roe-game-solver/references/driving.md). The score
depends on the agent and model you use: nothing here guarantees marks.

## What the engine does by itself

| Maze task | How | Seen in practice |
|---|---|---|
| Calculation tasks (sales, ciphers, subnets, routing, hashes, logs and more) | exact calculators, no model | 24+ wordings accepted |
| Walking, traps, locked doors, observatory | engine | yes |
| "On another website" task page | engine: question, answer, code | yes |
| Incident desk lab | engine | 100% quality on the incidents seen |
| Food stall lab | engine: demand model and quantities | 82 to 93% quality |
| API desk lab (live stream) | engine + rules your agent can edit while it runs | 23.6 of 24 in practice; held up in the real exam |
| API service desk lab | your agent runs the reference service and publishes it **with your consent** | all six levels in the real exam |
| Bug bounty lab | your agent writes a reference and tests; engine checks and submits | levels up to 100% |
| Forensics desk | answered from the record of every room entered | question types seen |
| Observatory questions | a model or you, from recorded readings | all five |
| Gifts, trades, dice, team doors, group games, opinions | **yours**, by design | |

## Status, honestly

| Checked | Result |
|---|---|
| Automated tests (simulator, local HTTP/WebSocket server, fake labs, installer) | see the badge or run them yourself |
| Random simulator games with drops, traps and delays | no wrong or forbidden command |
| A practice maze (v4, 28 Nov 2026) played by an AI agent with these methods | 158 marks in 45 minutes |
| The real exam (29 Nov 2026) played by an AI agent in the browser with these methods | stream, service desk, bug bounty, food stall and forensics all earned marks |
| This engine, as published, playing a real signed-in maze from start to end | **not yet verified** |
| Lab players and rules ported from those sessions | tested with fakes; **the Python versions have not run on the real server** |
| Agent control (`ctl`) driving a whole game, including an unknown lab | tested against the local rehearsal server only |

Please report what happens on a real run ([open an issue](CONTRIBUTING.md#reporting-a-run)): remove links, tickets
and email addresses first.

## Commands while it runs

Type them, or append them to `runs/inbox.txt`.

| Command | Does |
|---|---|
| `status`, `list`, `show N` | marks and time; what is yours; details |
| `answer N <text>`, `code N <code>`, `link N` | hand something in; get a task's address |
| `solve <question>` | answer a pasted question (for exam-website tasks) |
| `notes`, `rooms`, `goto <room>`, `lift` | what was seen; walk to a room; leave the debrief room |
| `lab`, `stream check`, `stream start`, `bugs check`, `bugs submit` | the lab games |
| `pause`, `resume`, `receipt`, `quit` | control |

## Options

`python -m gameagent play maze --help` lists all. The useful ones:

| Option | Meaning |
|---|---|
| `--desk` | an AI agent drives with `ctl` commands and answers questions through files |
| `--manual` | like `--desk`, but the engine only acts on the agent's commands |
| `--model openai:<name>` / `claude:<name>` / `command:<program>` / `human` | who answers other tasks ([setup](docs/CONFIGURATION.md)) |
| `--world <id>`, `--list` | choose a maze; list mazes without starting a clock |
| `--visit-observatory` | enter the one-way room (a lift leads back) |
| `--auto-stream` | start the one-attempt stream as soon as it is found |
| `--no-labs`, `--no-website-tasks`, `--no-calculators` | leave those to you |
| `--confirm` | ask before every submission |
| `--sim SEED` | offline simulator |

Playing the maze in your browser instead? Run one lab with its ticket:
`python -m gameagent play lab --lab incident`.

## How it fits together

```mermaid
flowchart LR
  you([You]) -- paste link, hidden --> engine
  agent([Your AI agent]) <-- files: events, questions, rules, tests --> engine
  engine[Python engine] <-- WebSocket and HTTPS, allow list only --> maze[(Maze and lab servers)]
```

More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Built-in safety

- Your link is read at a hidden prompt and never written to disk. Tokens, tickets and emails are removed from logs.
- An allow list refuses every command that acts as a person (gifts, trades, bets, chat, sign-in confirmation).
- The browser-check flag is sent only as the real result of the check. No brute forcing.
- Requests to lab games are paced, and automatic play stops when a level pays little.

## Problems

See [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md).

## Develop

```bash
python -m unittest discover -s tests -t .
```

Add a game or a task type: [CONTRIBUTING.md](CONTRIBUTING.md).
Changes: [CHANGELOG.md](CHANGELOG.md). Licence: [MIT](LICENSE).

## Credits

Created and maintained by **Gaurav Tomar** ([@GyaanFlow](https://github.com/GyaanFlow)). The methods come from practice runs of the ROE maze.
If you use or build on this project, keep the credit and the licence notice. To cite it, see [CITATION.cff](CITATION.cff).
Contributors are listed in [AUTHORS.md](AUTHORS.md).
