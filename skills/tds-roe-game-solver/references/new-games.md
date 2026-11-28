# A new ROE game nobody has seen

Order matters: understand, make it safe, simulate, then play. A live attempt is scarce; a simulator is free.

1. **Read the public page.** What does the browser send and receive? Message types, command names, limits, scoring,
   what costs a try, and what only a person may do.
2. **Write the allow list first** (`gameagent/core/policy.py`). Anything not listed is never sent. Put actions that
   speak or sign for the user in the person-only map.
3. **Build a small simulator** from what the page expects, including the nasty parts: delays, dropped connections,
   refusals, clocks. Keep invented content clearly invented.
4. **Write the loop**: observe, choose by expected marks per second, act, verify the result. Never repeat a command
   that spends something unless the server says it did not arrive.
5. **Solvers**: exact code where the task is mechanical; independent attempts that must agree where a model answers;
   hand over rather than guess when tries are limited.
6. **Record everything** (with secrets removed). After a run, turn each surprise into a simulator behaviour and a test.

Copy `games/_template/`, fill the four marked parts, and `python -m gameagent list` finds it. Shared parts:
`Connection` (command/reply JSON with reconnect), `WebSocket`, `http_json`, `Solver`, `Desk`, `Journal`.

Useful ideas when exploring unknown mechanics: change one thing at a time, keep a table of action and effect, prefer
reversible actions, and write the discovered rule as code that predicts the next observation. When the prediction
fails, the rule is wrong.
