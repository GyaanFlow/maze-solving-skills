# Security

## Reporting

Use GitHub's **Report a vulnerability** (Security tab) for anything that could expose a user's link, ticket, key or
result, run unwanted code, or send a command the user did not allow. Do not open a public issue with the details.

## What to know before running

- `command:` models run the program you name. `--model` code attempts run model-written calculations in a restricted
  subprocess (no files, no network); treat it as a safety net, not a security boundary.
- In desk mode, `ctl script run`, `stream_rules.py` and `bugs-reference.py` execute Python from the desk folder with
  your permissions, and anything that can append to `runs/inbox.txt` can drive your game. Use it only on your own
  computer, with an agent you trust.
- Logs remove tokens, tickets and email addresses, but check them before sharing. `runs/result-*.txt` identifies you.
- The engine talks only to the maze's address (and your chosen model endpoint).
