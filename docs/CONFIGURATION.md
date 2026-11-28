# Configuration

## Who answers

| `--model` | Needs | Notes |
|---|---|---|
| (none) | nothing | calculators and lab players only; the rest is listed for you |
| `desk` (or `--desk`) | an AI agent watching `runs/desk/` | no key |
| `openai:<model>` | `GAME_BASE_URL`, `GAME_API_KEY` | any OpenAI-compatible endpoint: OpenAI, AI Pipe, OpenRouter, Gemini, Ollama, vLLM |
| `claude:<model>` | `pip install anthropic` and your Anthropic credentials | `GAME_EFFORT` sets effort |
| `command:<program ...>` | any program that reads a prompt on stdin and prints a reply | for example a local model |
| `human` | you | |

Repeat `--model` to cross-check between models. Answers are submitted only when `--min-agree` independent attempts
(default 2) agree; `desk` and `human` answers count on their own. Test a model first:

```bash
python -m gameagent play maze --model openai:MODEL_NAME --check-model
```

Set a key for the current terminal only (do not put it in a file in the repository):

```powershell
$env:GAME_BASE_URL = "https://api.openai.com/v1"
```

```bash
export GAME_BASE_URL=https://api.openai.com/v1
```

`start.ps1` and `start.sh` ask for these and read the key without showing it.

## Environment variables

| Variable | Meaning |
|---|---|
| `GAME_MODEL` | default for `--model` |
| `GAME_BASE_URL`, `GAME_API_KEY` | OpenAI-compatible endpoint and key |
| `GAME_EFFORT` | Claude effort level |
| `GAME_DESK` | desk folder for `--model desk` (set automatically by `--desk`) |
| `MAZE_LINK` | maze link instead of the hidden prompt (avoid: it can end up in your shell history) |
| `LAB_TICKET` | lab ticket for `play lab` (same caution) |
| `MAZE_ORIGIN` | rehearsal server; only addresses on this computer are accepted |

## Files written

Under `--logs` (default `runs/`, ignored by git): `journal-*.jsonl` (secrets removed), `result-*.txt` (your maze
receipt: it identifies you, so do not share it), `inbox.txt`, `desk/`.

## Rehearse the whole thing offline

```bash
python -m tests.mock_maze_server --port 8765
```

In a second terminal, point the engine at it (PowerShell shown), then run the engine as usual and enter
`command:python tests/rehearsal_model.py` if it asks for a model:

```powershell
$env:MAZE_ORIGIN = "http://127.0.0.1:8765"; $env:MAZE_LINK = "rehearsal"
```

Afterwards remove them:

```powershell
Remove-Item Env:MAZE_ORIGIN, Env:MAZE_LINK
```
