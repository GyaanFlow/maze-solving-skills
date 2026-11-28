# Set up your AI agent

The skill follows the open [Agent Skills](https://agentskills.io/specification) format: a folder named
`tds-roe-game-solver` with a `SKILL.md`. `install.py` copies it, with the engine inside, to where your agent looks.

| Agent | Command | Installed to |
|---|---|---|
| [Claude Code](https://code.claude.com/docs/en/skills) | `python install.py --agent claude` | `~/.claude/skills/` |
| [Codex CLI](https://learn.chatgpt.com/docs/build-skills) | `python install.py --agent codex` | `~/.agents/skills/` |
| [OpenCode](https://opencode.ai/docs/skills) | already covered by `claude` or `codex`; or `--agent opencode` | `~/.config/opencode/skills/` |
| [Google Antigravity](https://antigravity.google/docs/skills) | `python install.py --agent antigravity` | `~/.gemini/config/skills/` |
| All of the above | `python install.py --all` | |
| One project only | `python install.py --project path/to/project` | `.agents/skills/` and `.claude/skills/` there |
| Another agent | `python install.py --dest <its skills folder>` | |

Paths were taken from each product's documentation on 28 November 2026. Products move these folders between
versions: if your agent does not see the skill, check its documentation and use `--dest`.

## Check it

Restart the agent, then ask: *"Use the tds-roe-game-solver skill and check that it works offline."* It should run the
simulator and report marks.

## An agent without skill support

Open this repository in it. [AGENTS.md](../AGENTS.md) points it to the skill file, which is plain Markdown. Or paste
into your prompt: *"Read skills/tds-roe-game-solver/SKILL.md and follow it."*

## What the agent may need permission for

Running Python, reading and writing files under `runs/`. It does **not** need your maze link, any password or token,
or control of your browser.

## Update or remove

```bash
git pull
python install.py --all
```

```bash
python install.py --all --uninstall
```

The installer only replaces or removes folders it created.
