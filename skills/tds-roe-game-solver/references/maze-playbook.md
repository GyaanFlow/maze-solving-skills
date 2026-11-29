# Maze playbook

What was learned by playing the practice mazes (23 to 28 Nov 2026). The maze changes between versions: when what
you see differs, believe what you see.

## Contents
1. Before the clock starts
2. The first five minutes
3. Task families
4. Rules of the world
5. The last five minutes
6. When something fails

## 1. Before the clock starts
- `run.py play maze --sim 1` proves the engine works on this computer.
- Each account gets about 45 minutes per maze, from first entry. Closing the page does not stop the clock.
- `--list` shows the mazes the link can open without starting a clock. Started up to 20 minutes early, the
  engine waits and enters at the opening time.
- A laptop that stays awake matters more than anything clever.

## 2. The first five minutes
- Let autopilot explore while you read `driving.md` replies; answer desk questions first.
- As soon as the log shows a live, timed lab: read it, check your rules on its samples (`stream check`), start it once.
- Do the locksmith: it gives the key to the Archive door.

## 3. Task families

| Family | Who solves it | Notes |
|---|---|---|
| Sales, change, printing, squares, primes, median, ciphers, logs, subnets, routing, hashes, Base64, hex | built-in calculators, else you | higher levels add one rule (missing rows, duplicates, tax). Read the extra sentence |
| "On another website" (maze task page) | engine | question, answer, code handed in |
| Incident desk | engine | names causes from service health and failed orders |
| Food stall | engine | demand model; check feedback is free once per level |
| API desk (stream) | engine with your rule edits | one attempt, 15 minutes, largest prize |
| Bug bounty | you | write a reference and boundary tests |
| Deployment desk | user | needs a public website published from their account: ask first |
| Forensics | engine from the room record, else you | "how many different rooms" was unreliable: leave it as `unknown` |
| Observatory debrief | you, from `notes` | screen text, hidden text, browser-console value, response header, highest of the live readings |
| Opinion / suggestion box | user | marked by people after the exam |
| Puzzle table, group games, gifts, dice, team doors | user | people-only |
| Exam website tasks | user runs `link N`, pastes the question as `solve <question>`, selects Check, then `code N <code>` | |

## 4. Rules of the world
- Fog of war: about five squares of sight. Walls block it.
- Traps: a meeting costs a minute and stuns; a revolving door moves you. The engine avoids found traps.
- The observatory closes behind you. Read the console before the debrief room; a lift leads back.
- Wrong answers: some tasks limit tries, some lower the marks. The engine tries a limited task once and never
  spends a last try it has already used one on.
- Marks per family are limited or slow down after "mastery". Breadth first, then depth.
- Hints about the next exam appear in the bag as items named `secret:N`.

### Forensics questions seen in the real exam
Room entered before another; distinct rooms up to "Start questions"; minutes between two signs' times; seconds
between two first entries; who moved; Wi-Fi code, asset tag, extinguisher date; chai price at a visit; the password
or lift code announced at a given time; a server rack's temperature; hidden CO2 readings. The engine records all of
these from the moment it connects, so **connect at entry** and look around in new rooms. "Start questions" fixes the
questions to what you have seen so far: the more you have walked, the more there is to ask about.

## 5. The last five minutes
- Do not start anything long. Collect cheap unvisited tasks.
- `receipt` saves the result file. The user then does **Get my result from the maze**, **Check**, **Save**.

## 6. When something fails

| Symptom | Do |
|---|---|
| "link is too old" | the user opens the exam page again and copies a fresh link |
| "time is already used up" | that account has spent this maze; there is no second attempt |
| connection drops | the engine reconnects; if it gives up, start it again: the maze keeps marks and seen map |
| a calculator declines | answer at the desk or with `answer N` |
| model errors | `--check-model`; the server's reason is shown |
| something unexpected | read `runs/journal-*.jsonl` (secrets are removed) and fix with a test |
