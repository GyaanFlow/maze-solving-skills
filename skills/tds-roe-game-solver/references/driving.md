# Driving the game

`python <skill>/scripts/run.py ctl [--logs <path to runs>] [--timeout 150] <command ...>`

Each call sends one command to the running game and prints a JSON reply (`"ok": true|false`). Exit code 0 means ok.
A call waits up to 150 s for its reply, so let your shell run it for at least 180 s.

## Contents
1. Commands  2. Reading replies  3. Answering  4. Labs  5. Scripts  6. Desk questions and the user's commands

## 1. Commands

| Command | Does |
|---|---|
| `help` | the list |
| `state` | marks, `seconds_left`, `at`, `room`, `autopilot`, `spots` (everything seen), `yours`, `labs`, `bag` |
| `spots open` / `spots new` | tasks not finished / not yet read, nearest first |
| `explore 25` | walk into unknown ground for 25 s; returns newly seen things; `nothing_left_to_explore` |
| `open <spot>` | walk there, return the whole task: `prompt`, `verbs`, `marks`, `level`, `policy`, `tries_left`, `questions` |
| `roll <spot>` | for a task offering `roll` |
| `submit <spot> <answer>` | walk there, answer, return `result`, `message` and the next view |
| `web <spot>`, `webanswer <spot> <answer>` | tasks "on another website" on the maze's own page |
| `lab <spot>`, `labs`, `labdoc <lab>`, `labcall <lab> <action> [json]` | lab games |
| `handin <spot> <lab>` | when a lab reply says `code_held`: hand that code in at the task |
| `script run <file.py>`, `scripts`, `script stop <name>` | your code beside the walk |
| `look`, `rooms`, `messages`, `goto <room>`, `travel <x> <y>` | observe and move |
| `auto on`, `auto explore`, `auto off` | autopilot, explore while you think, stand still |

## 2. Reading replies

- Every reply, refused ones too, has `clock`: `seconds_left`, `marks`, `since_your_last_reply_s`.
- `spots` gives `steps` and `walk_seconds` (walking only, one way).
- `spot.verbs` says what is possible now: `answer`, `roll`, `link`/`token` (website or lab), `group_join` (user's).
- `wait_seconds`: the next level or try opens later. Do something else meanwhile.
- `kind`: `server` (checked by the maze), `client`, `external`, `exam` (the user's, on the exam site).
- A distance (`steps`) of null means no known safe way: explore, get a key (the locksmith task), or take the lift.

## 3. Answering

- Short: `ctl submit sales 1240`
- Several questions: one line each, written as `\n`: `ctl submit forensics "search\nOpen Office A9\n61"`
- Long: save it in the desk folder, then `ctl submit essay-spot @answer.txt` (sent exactly as written; `\n` is
  only turned into a new line in answers typed on the command line)
- The only try left on a task already attempted needs `--last`: ask the user first.

Always calculate with code, and copy data from the reply file rather than retyping it.

## 4. Labs

```
ctl lab <spot>                     -> {"lab": "incident"}
ctl labdoc incident                -> saves the page and its script; read them for the actions and body shapes
ctl labcall incident task
ctl labcall incident investigate {"package":"services"}
ctl labcall incident submit @body.json
```

Quoting JSON differs between shells: **write the body to a file in the desk folder and pass `@body.json`**.
Every reply is saved as `desk/lab-<name>-<action>.json`. Request a check before submitting when the lab offers a
free one.

## 5. Scripts

For anything fast or long (a live stream, many calculations, fitting a model), write a Python file in the desk
folder and run it with `ctl script run name.py`. It runs beside the walk with these names ready:

| Name | Meaning |
|---|---|
| `lab(name, action, body=None)` | call a lab opened with `ctl lab`; paced; raises if refused |
| `say(text)` | write a line to `events.log` |
| `stop` | a `threading.Event`: end your loop when it is set (`ctl script stop name`) |
| `desk` | the desk folder (`pathlib.Path`) for your own files |

A live-lab skeleton: poll, answer, report, and reload your rules so you can change them while it runs.

```python
import importlib.util, time

def rules():
    spec = importlib.util.spec_from_file_location("rules", desk / "myrules.py")
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module); return module

lab("name", "start")
after, replies, current = 0, {}, rules()
while not stop.is_set():
    try:
        current = rules()                      # picks up your edits
    except Exception as e:
        say(f"rules not loaded: {e}")          # keep the last good ones
    data = lab("name", "sync", {"after": after, "responses": [{"seq": s, "reply": r} for s, r in replies.items()]})
    # handle data["results"], data["messages"]; say() anything new or unexpected
    if data.get("finished"):
        break
    time.sleep(0.5)
```

Adapt the action names and fields to what the lab's own page does.

## 6. Desk questions and the user's commands

When autopilot cannot compute a task it writes `desk/q-N.txt`; answer into `desk/a-N.txt` within about two minutes,
or `SKIP`. While it waits, only commands that do not move (`state`, `labs`, `labcall`, `script`, `rooms`, `auto`)
are answered. Plain lines in `runs/inbox.txt` (`list`, `show 2`, `pause`, `receipt`, `quit`) work too, as does the
user's keyboard. While the user has paused the game, commands that move are refused: wait for them to type `resume`.
