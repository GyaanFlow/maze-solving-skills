# Architecture

```mermaid
flowchart TB
  subgraph core [gameagent: shared by every game]
    registry --> cli
    policy[Policy: allow list] --> connection[Connection: commands, replies, reconnect]
    ws[WebSocket client] --> connection
    solver[Solver: calculators, agreeing attempts] --> llm[Model adapters]
    llm --> desk[Desk folder]
    solver --> sandbox[Sandbox for model-written code]
    journal[Journal with redaction]
  end
  subgraph maze [games/T32026/ROE/maze]
    agent[Agent loop] --> world[World: what the server told us]
    agent --> strategy[Strategy: best marks per second]
    strategy --> pathing[Breadth-first routes]
    agent --> calculators
    agent --> website[Task page]
    agent --> forensics[Room record]
    agent --> labs[Labs: stream, incident, forecast, bugs]
    sim[Simulator]
  end
  agent --> connection
  agent --> solver
```

## Agent control

`ctl` appends one line to `runs/inbox.txt` and waits for `runs/desk/reply-<id>.json`. `control.py` runs it on the
game's own thread, so walking, answering and the allow list are the same code autopilot uses. Replies are redacted;
lab tickets stay inside the engine. `script run` executes the agent's own Python on another thread with a paced
`lab()` function.

## The loop

1. Take in every message; update the world.
2. Run any command from the keyboard or `inbox.txt`.
3. Record the room. Choose a goal: your request, a task by expected marks per second, unexplored ground, or the
   way out of a one-way room.
4. Walk one step, or work on the task underfoot: calculator, room record, then the model. Submit only a confident
   answer, and re-check the task is still the same before sending.

Lab games run on their own threads so walking continues.

## Design rules

- **Allow list, not block list.** A new server command is refused until someone adds it.
- **Never spend twice by accident.** Answers are not resent automatically; the last try on a task already
  attempted is kept for the user.
- **Hand over rather than guess.** Calculators answer only wordings they fully recognise.
- **One failure stays local.** A bad message, a dead model or a failing lab is logged; the game goes on.
- **Everything observable.** Events, status and a redacted journal.
- **Standard library only**, so it runs on a fresh laptop on exam day.

## Testing

`tests/` has unit tests, a maze simulator that mimics the real server's awkward behaviour, a local HTTP and
WebSocket server that runs the real command line end to end, fake lab services, and installer tests.
