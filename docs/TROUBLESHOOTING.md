# Troubleshooting

| Message or symptom | Cause and fix |
|---|---|
| `python` is not recognised | install Python 3.10+ and tick "Add to PATH"; on macOS or Linux try `python3` |
| PowerShell: script cannot be loaded | use the full line: `powershell -ExecutionPolicy Bypass -File .\start.ps1` |
| Nothing appears when you paste the link or key | correct: hidden prompts show nothing. In many terminals right-click pastes |
| `HTTP 401 ... link is too old` | links last 20 minutes: reload the exam page and copy a new one |
| `no maze is open` / `not open yet` | run with `--list`; started up to 20 minutes early the engine waits |
| `several mazes are open` | add `--world <id>` (`-World <id>` for `start.ps1`) |
| `time ... is already used up` | each account has one attempt per maze |
| `no model works yet` | read the reason in brackets (key, model name, budget); the maze was not entered |
| `That looks like a key` | you pasted a key at a visible prompt: close the terminal tab afterwards and consider replacing the key |
| `stream NOT started` | the rules fail on the samples: fix `runs/desk/stream_rules.py` |
| `STREAM NEEDS A RULE` | edit that file as described in [labs.md](../skills/tds-roe-game-solver/references/labs.md) |
| `Not sent: the reference disagrees with a worked example` | your `bugs-reference.py` has a rule wrong |
| The AI agent does not see the skill | restart it; check the folder in [AGENTS-SETUP.md](AGENTS-SETUP.md) |
| The agent cannot read `runs/` | start the engine from a folder inside the agent's workspace |
| The engine seems idle | type `status` and `list`; it may be waiting for your tasks or a level cooldown |
| It stopped unexpectedly | run it again (the maze keeps marks and your seen map) and report the journal, redacted |
