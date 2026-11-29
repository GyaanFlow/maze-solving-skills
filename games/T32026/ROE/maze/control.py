"""Direct control for an AI agent: look, walk, read any task, answer it, and use any lab, one command at a time.

Nothing here knows what a task says. The agent reads and decides; the engine moves, keeps the connection and the
secrets, and refuses people-only actions. Each command returns a plain dictionary (written to desk/reply-<id>.json).
"""
from __future__ import annotations

import json
import re
import threading
import traceback
import urllib.request
from pathlib import Path

from gameagent.core.journal import redact
from gameagent.core.net import USER_AGENT
from gameagent.core.policy import PolicyError
from gameagent.core.protocol import CommandError, Unavailable

from .answers import client_ok
from .pathing import distances, nearest_frontier, route
from .world import DIRS, to_ms

HELP = """state                          marks, time, position, every task seen (with distance), your list, labs
spots [open|new|all]           tasks only
explore [seconds]              walk into unknown ground; returns what appeared
open <spot>                    walk there and read the whole task
roll <spot>                    roll a kiosk die, then read the task
begin <spot>                   'Start questions': they are set from what you have seen, so do it late
submit <spot> <answer...>      walk there and answer (\\n between lines, or @file). Add --last to spend a last try
web <spot>                     question of an "on another website" task
webanswer <spot> <answer...>   have that page check the answer and hand in the code
handin <spot> <lab>            hand in the code a lab call returned
lab <spot>                     open a lab game found at this spot (gets its ticket; you never see it)
labs                           lab games opened so far
labdoc <lab>                   save the lab page and its script: read it to learn the actions
labcall <lab> <action> [json | @file]     call the lab (task, check, submit, start, sync, ...)
script run <file> | script stop <name> | scripts     run your own Python beside the walk (see the guide)
look                           what "look around" shows in this room
rooms                          every room entered, with signs, sensors and notes
goto <room name>               walk to a room
travel <x> <y>                 walk to a square
auto on|off|explore            engine picks tasks itself | wait for you | wait, but explore while you think
messages                       the maze's last messages
help"""

SAFE_WHILE_BUSY = {"state", "spots", "labs", "labdoc", "labcall", "scripts", "script", "rooms", "messages", "auto", "help"}
MOVES = {"explore", "goto", "travel", "open", "roll", "begin", "submit", "web", "webanswer", "handin", "lab"}
LIMIT = 12_000  # longer strings are saved to a file and shortened in the reply


class ControlError(Exception):
    pass


class Control:
    def __init__(self, agent) -> None:
        self.agent = agent
        self.scripts: dict = {}
        self._tickets: dict = {}
        self._codes: dict = {}  # lab -> code it returned
        self._replied: float | None = None  # when the last reply left

    # ------------------------------------------------------------------ plumbing
    def run(self, request: str, line: str) -> dict:
        """One command. Never raises for a bad command: the reply says what went wrong."""
        arrived = self.agent.clock.now_ms()
        waited = None if self._replied is None else round((arrived - self._replied) / 1000)
        try:
            word, _, rest = line.strip().partition(" ")
            handler = getattr(self, f"c_{word.lower()}", None)
            if handler is None:
                raise ControlError(f"unknown command '{word}'. Send: help")
            if self.agent.paused and word.lower() in MOVES:
                raise ControlError("the user has paused the game (they may be playing in their browser): ask them to type resume")
            result = {"ok": True, **handler(rest.strip())}
        except (ControlError, CommandError, PolicyError, Unavailable) as e:
            result = {"ok": False, "error": getattr(e, "message", None) or str(e)}
        except Exception as e:
            self.agent.conn.journal.write("control_error", traceback.format_exc()[-1500:])
            result = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        result["clock"] = self._clock(waited)
        result = redact(result, emails=False)  # the player must see the task exactly
        if self.agent.desk is not None:
            self.agent.desk.write(f"reply-{request}.json", self._shorten(result, request))
        self._replied = self.agent.clock.now_ms()
        return result

    def _clock(self, waited) -> dict:
        """On every reply, so the player never has to guess the time: what is left, and how long they took to ask."""
        world = self.agent.world
        left = world.remaining_seconds(self.agent.clock.now_ms())
        return {"seconds_left": None if left is None else round(left), "marks": world.total, "since_your_last_reply_s": waited}

    def _shorten(self, value, request: str, path: str = ""):
        if isinstance(value, dict):
            return {k: self._shorten(v, request, f"{path}-{k}") for k, v in value.items()}
        if isinstance(value, list):
            return [self._shorten(v, request, f"{path}-{i}") for i, v in enumerate(value)]
        if isinstance(value, str) and len(value) > LIMIT:
            name = f"long-{request}{re.sub(r'[^A-Za-z0-9-]', '', path)[:60]}.txt"
            self.agent.desk.write(name, value)
            return value[:LIMIT] + f" ... [whole text in {name}]"
        return value

    def _while_pumping(self, work):
        """Run a web request on another thread and keep the maze connection alive meanwhile."""
        if not self.agent.options.background_solving:
            return work()
        box: list = []

        def run() -> None:
            try:
                box.append((True, work()))
            except Exception as e:
                box.append((False, e))

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        while thread.is_alive():
            self.agent.conn.pump(0.2)
        ok, value = box[0]
        if not ok:
            raise value
        return value

    def _spot(self, wanted: str) -> tuple:
        wanted = wanted.strip()
        for point, obj in self.agent.world.objs.items():
            if str(obj.get("id")) == wanted:
                return point, obj
        raise ControlError(f"no spot called '{wanted}' has been seen. Send: spots, or explore")

    def _walk(self, point: tuple, seconds: float = 120.0, allow=None) -> None:
        agent = self.agent
        end = agent.clock.now_ms() + seconds * 1000
        stuck = 0
        while agent.world.me != point:
            left = agent.world.remaining_seconds(agent.clock.now_ms())
            if left is not None and left <= 1:
                raise ControlError("the time is over")
            if agent.stopping or agent.clock.now_ms() > end:
                raise ControlError(f"did not arrive in time; now at {list(agent.world.me)}. Send the command again")
            if agent.world.blocked_until > agent.server_now():
                agent.conn.pump(0.5)
                continue
            table = agent.strategy.table(agent.world, agent.memory, allow=allow or point)
            if not route(table, point):
                raise ControlError(f"no known safe way to {list(point)}: explore more, find a key, or use the lift")
            before = agent.world.me
            from .strategy import Goal

            agent.walk(Goal("travel", point, 0.0), table)
            stuck = stuck + 1 if agent.world.me == before else 0
            if stuck > 12:
                raise ControlError(f"cannot move from {list(before)}")
            agent.look_around()
            agent._report()

    def _view(self, spot_id: str, view: dict) -> dict:
        shown = {k: v for k, v in view.items() if k != "client_check" and v not in (None, [], {})}
        if view.get("client_check"):
            shown["checked_in_browser"] = True
        wait = to_ms(view.get("cooldown_until")) - self.agent.server_now()
        if wait > 0:
            shown["wait_seconds"] = round(wait / 1000)
        return shown

    def _task(self, spot_id: str) -> None:
        if self._spot(spot_id)[1].get("type") != "challenge":
            raise ControlError(f"'{spot_id}' is not a task. Send: spots (to read other things: open {spot_id})")

    def _examine(self, spot_id: str) -> dict:
        point, _ = self._spot(spot_id)
        self._walk(point)
        view = self.agent.conn.command({"t": "examine"}).get("spot")
        if not isinstance(view, dict):
            raise ControlError("there is nothing to read here")
        self.agent.memory.info[spot_id] = view
        self.agent.memory.learn(view)
        return view

    # ------------------------------------------------------------------ looking
    def c_help(self, rest: str) -> dict:
        return {"commands": HELP.splitlines()}

    def _spots(self, which: str = "all") -> list:
        agent = self.agent
        table = agent.strategy.table(agent.world, agent.memory)
        found = []
        for point, obj in agent.world.objs.items():
            if which != "everything" and obj.get("type") != "challenge":
                continue
            spot_id = str(obj.get("id", ""))
            view = agent.memory.info.get(spot_id) or {}
            status = view.get("status") or obj.get("status")
            if which == "open" and status in ("solved", "failed"):
                continue
            if which == "new" and view:
                continue
            found.append({"id": spot_id, "type": obj.get("type"), "title": view.get("title") or obj.get("title") or obj.get("label"),
                          "status": status, "marks": view.get("marks", obj.get("marks")), "read": bool(view), "lab": view.get("lab"),
                          "at": list(point), "steps": table[point][0] if point in table else None,
                          "walk_seconds": round(table[point][0] * agent.world.step_ms / 1000) if point in table else None})
        return sorted(found, key=lambda s: (s["steps"] is None, s["steps"] or 0))

    def c_spots(self, rest: str) -> dict:
        return {"spots": self._spots(rest or "all")}

    def c_state(self, rest: str) -> dict:
        self.agent.save_receipt()  # lab marks arrive by themselves: ask for the current total
        snapshot = self.agent.snapshot()
        snapshot["autopilot"] = not self.agent.manual
        snapshot["spots"] = self._spots("everything")
        snapshot["unexplored"] = nearest_frontier(self.agent.world, self.agent.strategy.table(self.agent.world, self.agent.memory),
                                                  self.agent.memory.stale) is not None
        return snapshot

    def c_rooms(self, rest: str) -> dict:
        from . import forensics

        return {"rooms": [{**v, "at": forensics.clock_of(v["at"])} for v in self.agent.world.visits]}

    def c_messages(self, rest: str) -> dict:
        return {"messages": self.agent.world.messages[-40:], "notes": self.agent.world.notebook[-80:]}

    def c_look(self, rest: str) -> dict:
        return {"result": self.agent.conn.command({"t": "inspect"}, timeout=8), "room": (self.agent.world.region or {}).get("name")}

    # ------------------------------------------------------------------ moving
    def c_auto(self, rest: str) -> dict:
        if rest not in ("on", "off", "explore"):
            raise ControlError("use: auto on | auto off | auto explore")
        self.agent.manual = rest != "on"
        self.agent.roam = rest == "explore"
        if self.agent.manual:  # nothing queued by the autopilot may move you afterwards
            self.agent._goto, self.agent._leaving = [], None
        return {"autopilot": not self.agent.manual, "exploring_while_you_think": self.agent.roam}

    def c_explore(self, rest: str) -> dict:
        agent = self.agent
        try:
            seconds = min(90.0, max(3.0, float(rest or 25)))
        except ValueError:
            raise ControlError("use: explore [seconds]") from None
        end = agent.clock.now_ms() + seconds * 1000
        known = {str(o.get("id")) for o in agent.world.objs.values()}
        exhausted = False
        while agent.clock.now_ms() < end and not agent.stopping:
            left = agent.world.remaining_seconds(agent.clock.now_ms())
            if left is not None and left <= 1:
                break
            if agent.world.blocked_until > agent.server_now():
                agent.conn.pump(0.5)
                continue
            table = agent.strategy.table(agent.world, agent.memory)
            frontier = nearest_frontier(agent.world, table, agent.memory.stale)
            if frontier is None:
                exhausted = True
                break
            point, before = frontier[0], agent.world.me
            try:
                self._walk(point, seconds=max(2.0, (end - agent.clock.now_ms()) / 1000))
            except ControlError:
                if agent.world.me == before:
                    agent.memory.stale.add(point)  # cannot get there: try somewhere else
                    agent.conn.pump(0.3)
                if agent.world.me != point:
                    continue
            agent.conn.pump(agent.world.step_ms / 1000.0)
            agent.memory.stale.add(point)
        new = [s for s in self._spots("everything") if s["id"] not in known]
        return {"new": new, "at": list(agent.world.me), "nothing_left_to_explore": exhausted}

    def c_goto(self, rest: str) -> dict:
        agent = self.agent
        region = next((r for r in agent.world.regions.values() if str(r.get("name", "")).lower() == rest.lower()), None)
        if region is None:
            raise ControlError(f"no room called '{rest}'")
        queued, agent._goto = agent._goto, [str(region["name"])]
        end = agent.clock.now_ms() + 90_000
        stuck = 0
        try:
            while agent._goto and agent.clock.now_ms() < end and not agent.stopping and stuck <= 12:
                left = agent.world.remaining_seconds(agent.clock.now_ms())
                if left is not None and left <= 1:
                    break
                if agent.world.blocked_until > agent.server_now():
                    agent.conn.pump(0.5)
                    continue
                table = agent.strategy.table(agent.world, agent.memory)
                goal = agent._room_goal(table)
                if goal is None:
                    break
                before = agent.world.me
                agent.walk(goal, table)
                stuck = stuck + 1 if agent.world.me == before else 0
                agent.look_around()
                agent._report()
        finally:
            agent._goto = queued
        here = (agent.world.region or {}).get("name")
        return {"room": here, "arrived": str(here).lower() == rest.lower(), "visit": agent.world.visits[-1] if agent.world.visits else None}

    def c_travel(self, rest: str) -> dict:
        try:
            x, y = (int(v) for v in rest.replace(",", " ").split())
        except ValueError:
            raise ControlError("use: travel <x> <y>") from None
        obj = self.agent.world.objs.get((x, y))
        if obj and obj.get("type") == "observe":
            self.agent.strategy.visit_observatory = True  # you asked for it by position
        self._walk((x, y))
        return {"at": list(self.agent.world.me), "room": (self.agent.world.region or {}).get("name")}

    # ------------------------------------------------------------------ tasks
    def c_open(self, rest: str) -> dict:
        _, obj = self._spot(rest)
        if obj.get("type") == "observe":
            self.agent.strategy.visit_observatory = True
        view = self._examine(rest)
        if view.get("type") == "observe":
            self.agent.handle_spot(view, rest)  # records the readings, including the response header
            return {"spot": self._view(rest, view), "notes": [n for n in self.agent.world.notebook if n.startswith("Observatory")]}
        return {"spot": self._view(rest, view)}

    def c_roll(self, rest: str) -> dict:
        self._task(rest)
        self._examine(rest)
        rolled = self.agent.conn.command({"t": "roll", "spot": rest})
        view = rolled.get("spot") or {}
        self.agent.memory.info[rest] = view
        return {"die": rolled.get("die"), "spot": self._view(rest, view)}

    def c_begin(self, rest: str) -> dict:
        self._task(rest)
        view = self._examine(rest)
        if "begin" not in (view.get("verbs") or []):
            return {"ok": False, "error": "there are no questions to start here", "spot": self._view(rest, view)}
        view = self.agent.conn.command({"t": "begin", "spot": rest}).get("spot") or {}
        self.agent.memory.info[rest] = view
        self.agent.memory.learn(view)
        return {"spot": self._view(rest, view)}

    @staticmethod
    def _answer_text(rest: str, folder) -> tuple:
        rest, last = re.subn(r"\s+--last\s*$", "", rest)  # only at the end: an answer may contain it elsewhere
        spot_id, _, answer = rest.partition(" ")
        answer = answer.strip()
        if answer.startswith("@"):
            path = Path(answer[1:])
            try:
                answer = (path if path.is_absolute() else Path(folder) / path).read_text(encoding="utf-8-sig").strip()
            except OSError as e:
                raise ControlError(f"cannot read {answer[1:]}: {e}") from None
        else:
            if len(answer) > 1 and answer[0] == answer[-1] == '"':
                answer = answer[1:-1]
            answer = answer.replace("\\n", "\n")
        if not spot_id or not answer:
            raise ControlError("use: submit <spot> <answer>")
        return spot_id, answer, bool(last)

    def c_submit(self, rest: str) -> dict:
        agent = self.agent
        spot_id, answer, last = self._answer_text(rest, agent.desk.folder if agent.desk else ".")
        self._task(spot_id)
        view = self._examine(spot_id)
        if "answer" not in (view.get("verbs") or []):
            return {"ok": False, "error": "this task cannot be answered now", "spot": self._view(spot_id, view)}
        if view.get("tries_left") == 1 and view.get("attempts") and not last:
            raise ControlError("this is the last try on a task already answered: add --last only if the user agrees")
        result = agent.submit(view, spot_id, answer)
        if result is None:
            raise ControlError(f"the maze did not take it ({agent._refusal}). Open the task to see why")
        return {"result": result.get("result"), "message": result.get("message"), "spot": self._view(spot_id, result.get("spot") or {}),
                "client_ok": client_ok(view, answer), "marks": agent.world.total}

    def c_web(self, rest: str) -> dict:
        if self.agent.website is None:
            raise ControlError("website tasks are switched off")
        self._task(rest)
        self._examine(rest)
        link = self.agent.conn.command({"t": "link", "spot": rest})
        ticket = self.agent.website.ticket_from(link.get("url", ""), link.get("ticket", ""))
        if ticket is None:
            raise ControlError("this opens a different page (a lab: use 'lab <spot>'; the exam site or puzzle: the user's job)")
        self._tickets[rest] = ticket
        return {"question": self._while_pumping(lambda: self.agent.website.task(ticket))}

    def c_webanswer(self, rest: str) -> dict:
        agent = self.agent
        spot_id, answer, _ = self._answer_text(rest, agent.desk.folder if agent.desk else ".")
        ticket = self._tickets.get(spot_id)
        if ticket is None:
            raise ControlError(f"read the question first: web {spot_id}")
        view = self._examine(spot_id)
        reply = self._while_pumping(lambda: agent.website.check(ticket, answer))
        if not reply.get("correct"):
            return {"result": "wrong", "message": reply.get("message")}
        agent._codes[spot_id] = str(reply.get("token") or "")
        agent._hand_in_code(view, spot_id)
        return {"result": "solved", "spot": self._view(spot_id, agent.memory.info.get(spot_id) or {}), "marks": agent.world.total}

    # ------------------------------------------------------------------ labs
    def _labs(self):
        if self.agent.labs is None:
            raise ControlError("lab games are switched off")
        return self.agent.labs

    def _lab_client(self, name: str):
        client = self._labs().clients.get(name)
        if client is None:
            raise ControlError(f"no ticket for '{name}' yet: walk to it with 'lab <spot>'. Open: {sorted(self._labs().clients)}")
        return client

    def c_lab(self, rest: str) -> dict:
        labs = self._labs()
        self._task(rest)
        self._examine(rest)
        link = self.agent.conn.command({"t": "link", "spot": rest})
        found = labs.register(link.get("url", ""), link.get("ticket", ""))
        if found is None:
            raise ControlError("this is not a lab page of the maze")
        self.agent.memory.done.add(rest)
        return {"lab": found, "next": f"labdoc {found}, then labcall {found} task"}

    def c_labs(self, rest: str) -> dict:
        labs = self._labs()
        return {"labs": sorted(labs.clients), "summary": labs.summary()}

    def c_labdoc(self, rest: str) -> dict:
        client = self._lab_client(rest)
        saved = {}
        for name, path in (("page", f"/maze/lab/{rest}.html"), ("shared script", "/maze/lab/lab.js")):
            request = urllib.request.Request(client.origin + path, headers={"User-Agent": USER_AGENT})  # public: no ticket
            def fetch(request=request) -> str:
                with urllib.request.urlopen(request, timeout=20) as response:
                    return response.read(400_000).decode("utf-8", "replace")

            try:
                text = self._while_pumping(fetch)
            except OSError as e:
                raise ControlError(f"could not read {path}: {e}") from None
            file = self.agent.desk.write(f"lab-{rest}-{path.rsplit('/', 1)[1]}.txt", text)
            saved[name] = str(file)
            if name == "page":
                saved["actions_mentioned"] = sorted(set(re.findall(r'api\(\s*"[a-z0-9-]+",\s*"([a-z0-9_-]+)"', text)))
                notes = re.search(r"agentDocs\(\s*\"[a-z0-9-]+\",\s*(\[.*?\])\)", text, re.S)
                saved["api_notes"] = notes[1] if notes else None
        return saved

    def c_labcall(self, rest: str) -> dict:
        name, _, tail = rest.partition(" ")
        action, _, body_text = tail.strip().partition(" ")
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", action or ""):
            raise ControlError("use: labcall <lab> <action> [json | @file]")
        client = self._lab_client(name)
        body_text = body_text.strip()
        if body_text.startswith("@"):
            path = Path(body_text[1:])
            try:
                body_text = (path if path.is_absolute() else Path(self.agent.desk.folder) / path).read_text(encoding="utf-8-sig")
            except OSError as e:
                raise ControlError(f"cannot read {path}: {e}") from None
        try:
            body = json.loads(body_text) if body_text else {}
        except ValueError as e:
            raise ControlError(f"the body is not JSON: {e}. Tip: write it to a file in the desk folder and pass @file") from None
        reply = self._while_pumping(lambda: client.call(action, body))
        if isinstance(reply.get("token"), str) and reply["token"]:
            self._codes[name] = reply["token"]
            reply = {k: v for k, v in reply.items() if k != "token"}
            reply["code_held"] = f"the engine kept the code: ctl handin <spot> {name}"
        file = self.agent.desk.write(f"lab-{name}-{action}.json", reply) if self.agent.desk else None
        text = json.dumps(redact(reply, emails=False), ensure_ascii=False, default=str)
        return {"reply": reply, "file": str(file)} if len(text) <= LIMIT else {"file": str(file), "keys": sorted(reply), "start": text[:3000]}

    def c_handin(self, rest: str) -> dict:
        spot_id, _, name = rest.partition(" ")
        code = self._codes.get(name.strip())
        if not code:
            raise ControlError(f"no code held for '{name.strip()}'")
        self._task(spot_id)
        view = self._examine(spot_id)
        result = self.agent.conn.command({"t": "token", "spot": spot_id, "token": code})
        self._codes.pop(name.strip())
        self.agent._solved(view, spot_id, result.get("spot") if isinstance(result.get("spot"), dict) else {})
        return {"result": "handed in", "message": result.get("message"), "marks": self.agent.world.total}

    # ------------------------------------------------------------------ your own code beside the walk
    def c_scripts(self, rest: str) -> dict:
        return {"scripts": {n: ("running" if t.is_alive() else "finished") for n, (t, _) in self.scripts.items()}}

    def c_script(self, rest: str) -> dict:
        parts = rest.split(None, 1)  # a file name may contain spaces
        if len(parts) < 2 or parts[0] not in ("run", "stop"):
            raise ControlError("use: script run <file> | script stop <name>")
        if self.agent.desk is None:
            raise ControlError("scripts need --desk")
        if parts[0] == "stop":
            name = parts[1].strip("\"'").removesuffix(".py")
            if name not in self.scripts:
                raise ControlError("no script of that name")
            self.scripts[name][1].set()
            return {"stopping": name}
        folder = Path(self.agent.desk.folder).resolve()
        try:
            path = (folder / parts[1].strip("\"'")).resolve()
        except (OSError, ValueError) as e:
            raise ControlError(f"not a file name: {e}") from None
        if folder not in path.parents or path.suffix != ".py" or not path.is_file():
            raise ControlError(f"put the script (a .py file) inside {folder}")
        name = path.stem
        if name in self.scripts and self.scripts[name][0].is_alive():
            raise ControlError("that script is already running")
        stop = threading.Event()
        labs = self.agent.labs
        say = labs.say if labs else self.agent.say

        def lab(lab_name: str, action: str, body=None) -> dict:
            return self._lab_client(lab_name).call(action, body)

        def work() -> None:
            scope = {"__name__": "desk_script", "lab": lab, "say": lambda text: say(f"[{name}] {text}"), "stop": stop, "desk": folder}
            try:
                exec(compile(path.read_text(encoding="utf-8-sig"), str(path), "exec"), scope)
                say(f"script {name} finished")
            except Exception as e:
                say(f"script {name} failed: {type(e).__name__}: {e} (line {traceback.extract_tb(e.__traceback__)[-1].lineno})")

        thread = threading.Thread(target=work, daemon=True)
        self.scripts[name] = (thread, stop)
        thread.start()
        return {"running": name}

    def stop_scripts(self) -> None:
        for _, stop in self.scripts.values():
            stop.set()

    def busy(self) -> bool:
        return any(t.is_alive() for t, _ in self.scripts.values())
