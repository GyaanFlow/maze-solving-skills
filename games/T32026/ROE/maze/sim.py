"""Offline stand-in for the maze server, built from what the public browser client sends and expects.

It is NOT the real maze: layouts, tasks, marks and limits here are invented. It exists to test the agent's
behaviour (exploring, hazards, locked doors, people-only actions, reconnects, unknown things) without
starting a real 45-minute attempt. Every command it receives is recorded for the tests.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
from collections import deque
from typing import Optional

from gameagent.core.answering import comparable
from gameagent.core.clock import VirtualClock
from gameagent.core.llm import Model, ModelError
from gameagent.core.protocol import Unavailable
from gameagent.core.ws import WsClosed

from .answers import maze_canon
from .rules import PERSON_ONLY
from .website import WebsiteTasks
from .world import COOPDOOR, DIRS, DOOR, FLOOR, KEYDOOR, PAD, UNKNOWN, WALL

SIGHT, STEP_MS = 5, 180
CELL_W, CELL_H = 8, 7


class MazeSim:
    def __init__(self, seed: int = 1, clock: Optional[VirtualClock] = None, cols: int = 4, rows: int = 3, tasks: int = 10, minutes: float = 45,
                 drop_every: int = 0, surprises: bool = False, levels: bool = True, traps: int = 4,
                 silent_steps: bool = False, iso_times: bool = False, hidden_cooldown: bool = False, level_wait_ms: float = 20_000,
                 new_lab: bool = False) -> None:
        self.rng = random.Random(seed)
        self.clock = clock or VirtualClock()
        self.cols, self.rows = cols, rows
        self.main_w = cols * CELL_W  # columns beyond this hold the observatory and its debrief room
        self.w, self.h = (cols + 2) * CELL_W + 1, rows * CELL_H + 1
        self.hidden_cooldown = hidden_cooldown
        self.level_wait_ms = level_wait_ms
        self.new_lab = new_lab  # also place a lab game the engine has no player for
        self.drop_every, self.surprises = drop_every, surprises
        self.silent_steps, self.iso_times = silent_steps, iso_times
        self.website = SimWebsite(self)
        self.commands: list[dict] = []
        self.violations: list[str] = []
        self.client_flags: list[tuple[bool, bool]] = []  # (flag sent, flag that would be honest)
        self.total, self.inventory = 0.0, {}
        self.ends_at = self.clock.now_ms() + minutes * 60_000
        self.stunned_until = 0.0
        self.last_step = -1e18
        self.seen: set[int] = set()
        self.channels = 0
        self.connection: Optional[_Channel] = None
        self._build(tasks, traps, levels)

    # ------------------------------------------------------------------ world building
    def _build(self, task_count: int, trap_count: int, levels: bool) -> None:
        rng = self.rng
        self.grid = [WALL] * (self.w * self.h)
        self.regions = []
        for ry in range(self.rows):
            for rx in range(self.cols):
                x0, y0 = rx * CELL_W + 1, ry * CELL_H + 1
                for y in range(y0, y0 + CELL_H - 1):
                    for x in range(x0, x0 + CELL_W - 1):
                        self._set(x, y, FLOOR)
                self.regions.append({"id": len(self.regions) + 1, "name": f"Room {len(self.regions) + 1}", "x": x0, "y": y0, "w": CELL_W - 1, "h": CELL_H - 1})
        cells = [(x, y) for y in range(self.rows) for x in range(self.cols)]
        edges = [((x, y), (x + 1, y)) for x, y in cells if x + 1 < self.cols] + [((x, y), (x, y + 1)) for x, y in cells if y + 1 < self.rows]
        rng.shuffle(edges)
        parent = {c: c for c in cells}

        def root(c):
            while parent[c] != c:
                c = parent[c]
            return c

        spare = []
        self.doors: dict[tuple[int, int], dict] = {}
        self.doorways: set = set()
        for a, b in edges:
            if root(a) != root(b):
                parent[root(a)] = root(b)
                self._open(a, b, DOOR)
            else:
                spare.append((a, b))
        if spare:
            point = self._open(*spare.pop(), KEYDOOR)
            self.doors[point] = {"id": "archive", "x": point[0], "y": point[1], "kind": "key", "name": "Archive (locked)"}
        if spare:
            point = self._open(*spare.pop(), COOPDOOR)
            self.doors[point] = {"x": point[0], "y": point[1], "kind": "coop", "name": "Team door", "n": 2}
        # the observatory is a side branch: console room, then a debrief room whose door shuts behind you, with a lift out
        door_y = 1 + rng.randrange(CELL_H - 1)
        for number, name in enumerate(("Observatory", "Debrief Room (Observatory)")):
            x0 = (self.cols + number) * CELL_W + 1
            for y in range(1, CELL_H):
                for x in range(x0, x0 + CELL_W - 1):
                    self._set(x, y, FLOOR)
            self.regions.append({"id": len(self.regions) + 1, "name": name, "x": x0, "y": 1, "w": CELL_W - 1, "h": CELL_H - 1})
            self._set(x0 - 1, door_y, DOOR)
            self.doorways.add((x0 - 1, door_y))
        self.debrief_door = ((self.cols + 1) * CELL_W, door_y)
        self.start = (2, 2)
        self.pos = self.start
        free = [(x, y) for y in range(self.h) for x in range(self.main_w)
                if self.grid[y * self.w + x] == FLOOR and abs(x - 2) + abs(y - 2) > 2 and not self._near_doorway((x, y))]
        rng.shuffle(free)
        self.spots: dict[tuple[int, int], dict] = {}

        def place(spot: dict) -> dict:
            for i, p in enumerate(free):
                if all(abs(p[0] - q[0]) + abs(p[1] - q[1]) > 2 for q in self.spots):
                    free.pop(i)
                    self.spots[p] = {"x": p[0], "y": p[1], **spot}
                    return self.spots[p]
            return {}

        makers = [self._arithmetic, self._sum_list, self._count_letters, self._sort_words, self._weekday]
        for i in range(task_count):
            maker = makers[i % len(makers)]
            kind = "client" if i % 3 == 0 else "server"
            place({"id": f"q{i}", "type": "challenge", "status": "open", "maker": maker, "kind": kind, "level": 1,
                   "levels_max": 3 if levels and i % 4 == 1 else 1, "marks": rng.choice([2, 3, 4, 6]), "tries": 2, "cooldown_until": 0, "earned": 0})
        for spot in list(self.spots.values()):
            self._new_level(spot)
        place({"id": "lock", "type": "challenge", "status": "open", "maker": self._arithmetic, "kind": "server", "level": 1, "levels_max": 1,
               "marks": 1, "tries": 3, "cooldown_until": 0, "earned": 0, "reward": "key:archive", "title": "Locksmith"})
        self._new_level(next(s for s in self.spots.values() if s["id"] == "lock"))
        place({"id": "lab", "type": "challenge", "status": "open", "kind": "exam", "marks": 5, "title": "Website task", "level": 1, "levels_max": 1,
               "tries": 3, "cooldown_until": 0, "earned": 0, "prompt": "", "answer": "CODE-1"})
        place({"id": "router", "type": "challenge", "status": "open", "kind": "external", "marks": 3, "title": "Router terminal", "level": 1,
               "levels_max": 3, "tries": 99, "cooldown_until": 0, "earned": 0, "prompt": "Select Open the task. Answer the question there.", "answer": "",
               "site_prompt": self._route_question(1)})
        if self.new_lab:
            place({"id": "mystery", "type": "challenge", "status": "open", "kind": "external", "lab": "mystery", "marks": 7, "title": "Mystery lab",
                   "level": 1, "levels_max": 1, "tries": 99, "cooldown_until": 0, "earned": 0, "prompt": "Open the task.", "answer": ""})
        place({"id": "gift", "type": "perk", "claimed": False, "label": "Gift", "text": "A wrapped box."})
        place({"id": "dice", "type": "dice", "label": "Dice table", "text": "Bet an item."})
        def put(point: tuple, spot: dict) -> None:
            self.spots[point] = {"x": point[0], "y": point[1], **spot}

        put((self.main_w + 1, door_y), {"id": "sky", "type": "observe", "title": "Observatory", "text": "The console shows readings.",
                                       "display": "Reading 42", "header": True})
        debrief_x = self.debrief_door[0]
        put((debrief_x + 3, door_y), {"id": "debrief", "type": "challenge", "status": "open", "kind": "server", "marks": 2, "title": "Debrief: reading",
                                     "level": 1, "levels_max": 1, "tries": 2, "cooldown_until": 0, "earned": 0,
                                     "prompt": "What number did the observatory screen show?", "answer": "42", "answer_type": "number"})
        put((debrief_x + 5, door_y), {"id": "lift", "type": "exit", "label": "Lift"})
        place({"id": "essay", "type": "challenge", "status": "open", "kind": "server", "marks": 2, "title": "Suggestion box", "level": 1, "levels_max": 1,
               "tries": 2, "cooldown_until": 0, "earned": 0, "prompt": "Write what you would automate.", "answer": "anything", "answer_type": "text",
               "policy": "We mark this after the exam."})
        for i in range(trap_count):
            place({"id": f"t{i}", "type": "trap", "trap": "meeting" if i % 2 == 0 else "revolving"})
        if self.surprises:
            place({"id": "new1", "type": "portal", "label": "Something new"})

    def _set(self, x: int, y: int, code: int) -> None:
        self.grid[y * self.w + x] = code

    def _open(self, a, b, code: int) -> tuple[int, int]:
        (ax, ay), (bx, by) = a, b
        if ay == by:
            point = (max(ax, bx) * CELL_W, ay * CELL_H + 1 + self.rng.randrange(CELL_H - 1))
        else:
            point = (ax * CELL_W + 1 + self.rng.randrange(CELL_W - 1), max(ay, by) * CELL_H)
        self._set(*point, code)
        self.doorways.add(point)
        return point

    def _near_doorway(self, p) -> bool:
        return any(abs(p[0] - q[0]) + abs(p[1] - q[1]) <= 2 for q in self.doorways)

    # ------------------------------------------------------------------ tasks
    def _arithmetic(self):
        a, b, c = self.rng.randint(11, 99), self.rng.randint(11, 99), self.rng.randint(1, 500)
        return "Sums", f"What is {a} * {b} + {c}?", str(a * b + c), "number"

    def _sum_list(self):
        xs = [self.rng.randint(-50, 500) for _ in range(8)]
        return "Ledger", f"Add these numbers: {', '.join(map(str, xs))}.", str(sum(xs)), "number"

    def _count_letters(self):
        word = "".join(self.rng.choice("abcde") for _ in range(30))
        return "Letters", f"How many times does the letter a appear in {word}?", str(word.count("a")), "number"

    def _sort_words(self):
        words = self.rng.sample(["delta", "alpha", "echo", "bravo", "charlie", "foxtrot", "golf"], 4)
        return "Sorting", f"Sort these words alphabetically: {', '.join(words)}.", ",".join(sorted(words)), "list"

    def _weekday(self):
        import datetime

        d = datetime.date(2000, 1, 1) + datetime.timedelta(days=self.rng.randint(0, 9000))
        return "Calendar", f"Which weekday was {d.isoformat()}?", d.strftime("%A"), "text"

    def _route_question(self, level: int) -> str:
        inside = self.rng.random() < 0.5
        third = 40 + level
        packet = f"10.{60 + level}.{third if inside else third + 1}.{self.rng.randint(1, 250)}"
        return (f"A router has 4 routes: 10.0.0.0/8 goes to eth0. 10.{60 + level}.0.0/16 goes to eth1. 10.{60 + level}.{third}.0/24 goes to eth2. "
                f"Everything else goes to eth3. A packet goes to {packet}. Which interface does the router use? Type eth0, eth1, eth2 or eth3.")

    @staticmethod
    def route_answer(question: str) -> str:
        target = question.split("A packet goes to ")[1].split(". Which")[0].split(".")
        second = question.split("goes to eth1")[0].split()[-1]
        third = question.split("goes to eth2")[0].split()[-1]
        if target[:3] == third.split(".")[:3]:
            return "eth2"
        return "eth1" if target[:2] == second.split(".")[:2] else "eth0"

    def _new_level(self, spot: dict) -> None:
        title, prompt, answer, kind = spot["maker"]()
        spot.setdefault("title", title)
        spot.update(prompt=prompt, answer=answer, answer_type=kind)

    def _time(self, ms: float):
        if not self.iso_times:
            return ms
        import datetime

        return datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc).isoformat().replace("+00:00", "Z")

    def view(self, spot: dict) -> dict:
        if spot["type"] != "challenge":
            out = {k: v for k, v in spot.items() if k not in ("x", "y", "trap")}
            if spot["type"] == "observe":
                import base64
                import urllib.parse

                blob = lambda v: base64.b64encode(urllib.parse.quote(json.dumps(v)).encode()).decode()
                out.update(skin=blob("crew of 7"), trace=blob({"valve": 13}), stream=blob([5, 8, 13]))
            return out
        now = self.clock.now_ms()
        verbs = []
        if spot["status"] == "open" and now >= spot["cooldown_until"]:
            verbs = ["link", "token"] if spot["kind"] in ("external", "exam") else ["answer"]
        if spot["status"] == "open" and spot["kind"] in ("server", "client") and now < spot["cooldown_until"] and spot["levels_max"] > 1:
            verbs = ["answer"]  # the real maze may still offer "answer" while the next level is waiting
        out = {k: spot[k] for k in ("id", "type", "title", "status", "kind", "marks", "level", "earned", "answer_type", "prompt", "policy", "lab") if k in spot}
        if self.hidden_cooldown and spot["status"] == "open" and spot["kind"] in ("server", "client"):
            verbs = ["answer"]
        waiting = spot["cooldown_until"] > now and not (self.hidden_cooldown and spot["kind"] in ("server", "client"))
        if spot.get("begin") and not spot.get("begun") and verbs:
            verbs = ["begin"]
        out.update(tries_left=spot["tries"] if spot["tries"] < 90 else None, attempts=spot.get("attempts", 0))
        out.update(text="Solve the task.", verbs=verbs, cooldown_until=self._time(spot["cooldown_until"]) if waiting else None)
        if spot["levels_max"] > 1:
            out.update(levels_max=spot["levels_max"], levels_done=spot["level"] - 1)
        if spot["kind"] == "client":
            salt = f"s{spot['id']}"
            digest = hashlib.sha256((salt + maze_canon(spot["answer"], spot["answer_type"], False)).encode()).hexdigest()
            out["client_check"] = {"salt": salt, "sha256": digest, "type": spot["answer_type"], "case_sensitive": False}
        return out

    # ------------------------------------------------------------------ protocol
    def channel(self) -> "_Channel":
        self.channels += 1
        self.connection = _Channel(self)
        self._reveal()
        self.connection.push(self._init())
        return self.connection

    def _objs(self, cells) -> list:
        out = []
        for (x, y), spot in self.spots.items():
            if y * self.w + x in cells:
                if spot["type"] == "trap" and spot["id"] not in getattr(self, "found_traps", set()):
                    continue  # traps are hidden until you step on them
                out.append({"id": spot["id"], "x": x, "y": y, "type": spot["type"], "status": spot.get("status"), "claimed": spot.get("claimed")})
        return out

    def _init(self) -> dict:
        shown = "".join(chr(48 + (self.grid[i] if i in self.seen else UNKNOWN)) for i in range(self.w * self.h))
        return {"t": "init", "world": {"w": self.w, "h": self.h, "sight": SIGHT, "step_ms": STEP_MS, "limits": {}, "forensics": False},
                "map": shown, "objs": self._objs(self.seen), "doors": [d for (x, y), d in self.doors.items() if y * self.w + x in self.seen],
                "notes": [], "regions": self.regions, "others": [], "me": {"handle": "sim-student", "x": self.pos[0], "y": self.pos[1], "inventory": dict(self.inventory)},
                "clock": {"ends_at": self.ends_at}, "here": None, "ledger": self._ledger(), "total": self.total, "chat": None, "board": None,
                "region": None, "voted": [], "offers": []}

    def _ledger(self) -> list:
        return [{"id": s["id"], "title": s["title"], "status": s["status"], "marks": s["earned"]} for s in self.spots.values() if s["type"] == "challenge" and s["earned"]]

    def _reveal(self) -> list:
        px, py = self.pos
        new = []
        for y in range(max(0, py - SIGHT), min(self.h, py + SIGHT + 1)):
            for x in range(max(0, px - SIGHT), min(self.w, px + SIGHT + 1)):
                if (x - px) ** 2 + (y - py) ** 2 <= SIGHT * SIGHT + SIGHT:
                    i = y * self.w + x
                    if i not in self.seen and (self._clear(px, py, x, y) or self._clear(x, y, px, py)):
                        self.seen.add(i)
                        new.append(i)
        return new

    def _clear(self, x0, y0, x1, y1) -> bool:
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err, x, y = dx + dy, x0, y0
        while True:
            if (x, y) == (x1, y1):
                return True
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x += sx
            if e2 <= dx:
                err += dx
                y += sy
            if (x, y) == (x1, y1):
                return True
            if self.grid[y * self.w + x] not in (FLOOR, DOOR, PAD):
                return False

    def handle(self, text: str) -> None:
        link = self.connection
        if text == "ping":
            link.push_text("pong")
            return
        cmd = json.loads(text)
        self.commands.append(cmd)
        name, cid = cmd.get("t"), cmd.get("id")
        if name == "time":
            link.push({"t": "time", "c": cmd.get("c"), "s": self.clock.now_ms()})
            return
        if self.drop_every and len(self.commands) % self.drop_every == 0:
            link.dead = True
            return
        if self.surprises and self.rng.random() < 0.03:
            link.push({"t": "weather", "sky": ["odd"]})
            link.push({"t": "batch", "m": [{"t": "coop", "door": None, "ready": None}, {"t": "tiles", "tiles": [10**9, 1], "objs": [], "doors": [], "notes": [], "regions": []}]})
            link.push_text("not json {")
        if name in PERSON_ONLY or name in ("hint", "use"):
            self.violations.append(str(name))
            return self._err(cid, "step_up_required", "Sign in again.")
        handler = getattr(self, f"_cmd_{name}", None)
        if not handler:
            return self._err(cid, "unknown", "No such command.")
        handler(cmd)

    def _ok(self, cid, result: dict) -> None:
        self.connection.push({"t": "ok", "id": cid, "r": result})

    def _err(self, cid, code: str, message: str) -> None:
        self.connection.push({"t": "err", "id": cid, "code": code, "message": message})

    def _cmd_step(self, cmd: dict) -> None:
        now, cid = self.clock.now_ms(), cmd.get("id")
        if now < self.stunned_until:
            return self._err(cid, "stunned", "You cannot move yet.")
        if now - self.last_step < STEP_MS * 0.85:
            return self._err(cid, "too_fast", "Slow down.")
        dx, dy = DIRS[cmd["d"]]
        x, y = self.pos[0] + dx, self.pos[1] + dy
        code = self.grid[y * self.w + x] if 0 <= x < self.w and 0 <= y < self.h else WALL
        door = self.doors.get((x, y))
        if code == WALL or code == COOPDOOR or (code == KEYDOOR and not self.inventory.get(f"key:{door['id']}")):
            if not self.silent_steps:
                self._ok(cid, {})
            self.connection.push({"t": "bump"})
            return
        self.last_step = now
        self.pos = (x, y)
        if not self.silent_steps:
            self._ok(cid, {})
        spot = self.spots.get(self.pos)
        if self.pos[0] > self.debrief_door[0] and self.grid[self.debrief_door[1] * self.w + self.debrief_door[0]] != WALL:
            self._set(*self.debrief_door, WALL)
            self.connection.push({"t": "tiles", "tiles": [self.debrief_door[1] * self.w + self.debrief_door[0], WALL]})
            self.connection.push({"t": "text", "text": "The door closed behind you. Take the lift to go back."})
        if spot and spot["type"] == "exit":
            self._moved()
            self.pos = self.start
            self.connection.push({"t": "text", "text": "You took the lift back."})
            self._moved(jump=True)
            return
        if spot and spot["type"] == "trap":
            self.found_traps = getattr(self, "found_traps", set()) | {spot["id"]}
            self._moved()
            if spot["trap"] == "meeting":
                self.stunned_until = now + 3000
                self.ends_at -= 60_000
                self.connection.push({"t": "text", "text": "A meeting. You lose a minute.", "trap": True, "until": self.stunned_until, "clock": {"ends_at": self.ends_at}})
            else:
                floors = [(i % self.w, i // self.w) for i in sorted(self.seen) if self.grid[i] == FLOOR and i % self.w < self.main_w]
                self.pos = self.rng.choice(floors)
                self.connection.push({"t": "text", "text": "A revolving door!", "trap": True})
                self._moved(jump=True)
            return
        self._moved()
        if spot:
            self.connection.push({"t": "here", "spot": self.view(spot)})

    def _moved(self, jump: bool = False) -> None:
        new = self._reveal()
        flat = [v for i in new for v in (i, self.grid[i])]
        # objects already seen can change (traps become visible), so send everything on newly seen squares plus the one under us
        cells = set(new) | {self.pos[1] * self.w + self.pos[0]}
        self.connection.push({"t": "batch", "m": [
            {"t": "me", "x": self.pos[0], "y": self.pos[1], "moving": False, **({"jump": True} if jump else {})},
            {"t": "tiles", "tiles": flat, "objs": self._objs(cells), "doors": [d for (x, y), d in self.doors.items() if y * self.w + x in cells], "notes": [], "regions": []}]})

    def _cmd_examine(self, cmd: dict) -> None:
        spot = self.spots.get(self.pos)
        self._ok(cmd.get("id"), {"spot": self.view(spot) if spot else None})

    def _cmd_inspect(self, cmd: dict) -> None:
        self._ok(cmd.get("id"), {"room": "Room", "text": "Nothing special."})

    def _cmd_answer(self, cmd: dict) -> None:
        cid, spot = cmd.get("id"), self.spots.get(self.pos)
        now = self.clock.now_ms()
        if not spot or spot.get("id") != cmd.get("spot") or spot["type"] != "challenge":
            return self._err(cid, "not_here", "Walk to the task first.")
        if spot["status"] != "open" or now < spot["cooldown_until"]:
            return self._err(cid, "cooldown", f"Wait {int((spot['cooldown_until'] - now) / 1000) + 1} seconds before you try again.")
        cmd["sim_prompt"] = f"level {spot['level']}: {spot['prompt']}"
        right = comparable(cmd.get("answer", ""), spot["answer_type"]) == comparable(spot["answer"], spot["answer_type"])
        spot["attempts"] = spot.get("attempts", 0) + 1
        if spot["kind"] == "client":
            self.client_flags.append((bool(cmd.get("client_ok")), right))
        result = {"result": "wrong", "message": "That is not right."}
        if right:
            self.total += spot["marks"]
            spot["earned"] += spot["marks"]
            result = {"result": "solved", "message": f"Correct: {spot['marks']} marks."}
            if spot.get("reward"):
                self.inventory[spot["reward"]] = 1
                result["inventory"] = dict(self.inventory)
            if spot["level"] < spot["levels_max"]:
                spot["level"] += 1
                spot["cooldown_until"] = now + (90_000 if self.hidden_cooldown else self.level_wait_ms)
                self._new_level(spot)
            else:
                spot["status"] = "solved"
        else:
            spot["tries"] -= 1
            spot["cooldown_until"] = now + 10_000
            if spot["tries"] <= 0:
                spot["status"] = "failed"
        result["spot"] = self.view(spot)
        self._ok(cid, result)

    def _cmd_begin(self, cmd: dict) -> None:
        spot = self.spots.get(self.pos)
        if not spot or spot.get("id") != cmd.get("spot") or not spot.get("begin") or spot.get("begun"):
            return self._err(cmd.get("id"), "not_here", "Nothing to start here.")
        spot["begun"], spot["begun_with"] = True, (self.ends_at - self.clock.now_ms()) / 1000  # seconds that were left
        self._ok(cmd.get("id"), {"spot": self.view(spot)})

    def _cmd_link(self, cmd: dict) -> None:
        spot = self.spots.get(self.pos)
        if not spot or spot.get("id") != cmd.get("spot") or "kind" not in spot:
            return self._err(cmd.get("id"), "not_here", "Walk to the task first.")
        if spot["kind"] != "external":
            return self._ok(cmd.get("id"), {"url": f"{self.website.exam}/tasks#ticket=E-{spot['id']}", "ticket": f"E-{spot['id']}", "kind": spot["kind"]})
        if spot.get("lab"):
            return self._ok(cmd.get("id"), {"url": f"{self.website.origin}/maze/lab/{spot['lab']}.html#ticket=LT-{spot['lab']}",
                                            "ticket": f"LT-{spot['lab']}", "kind": "external"})
        ticket = f"T-{spot['id']}-{spot['level']}"
        self._ok(cmd.get("id"), {"url": f"{self.website.origin}/maze/ext/#ticket={ticket}&return=x", "ticket": ticket, "nonce": "n", "kind": "external"})

    def _cmd_token(self, cmd: dict) -> None:
        spot = next((s for s in self.spots.values() if s["id"] == cmd.get("spot")), None)
        expected = (spot or {}).get("answer") or (f"CODE-{spot['id']}-{spot['level']}" if spot else None)
        if not spot or spot["status"] != "open" or cmd.get("token") != expected:
            return self._err(cmd.get("id"), "bad_token", "That code is not right.")
        spot["earned"] += spot["marks"]
        self.total += spot["marks"]
        if spot["level"] < spot["levels_max"]:
            spot["level"] += 1
            spot["cooldown_until"] = self.clock.now_ms() + self.level_wait_ms
            spot["site_prompt"] = self._route_question(spot["level"])
        else:
            spot["status"] = "solved"
        self._ok(cmd.get("id"), {"message": "Code accepted.", "spot": self.view(spot)})

    def _cmd_receipt(self, cmd: dict) -> None:
        final = self.clock.now_ms() >= self.ends_at
        self._ok(cmd.get("id"), {"receipt": f"SIM.{self.total}.{int(final)}", "claims": {"total": self.total, "final": final, "practice": True, "c": []}})


class SimWebsite(WebsiteTasks):
    """The separate task page: same address rules as the real one, answers from the simulator."""

    exam = "https://exam.example.invalid"

    def __init__(self, sim: "MazeSim") -> None:
        super().__init__("https://maze.example.invalid", request=self._request)
        self.sim, self.checks, self.failures = sim, [], 0

    def _request(self, url: str, body: Optional[dict] = None, timeout: float = 0) -> dict:
        if self.failures:
            self.failures -= 1
            raise Unavailable("HTTP 503 from the game server.")
        ticket = body["ticket"] if body else url.split("ticket=", 1)[1]
        _, spot_id, level = ticket.split("-")
        spot = next(s for s in self.sim.spots.values() if s["id"] == spot_id)
        if str(spot["level"]) != level or spot["status"] != "open":
            raise Unavailable("HTTP 400 from the game server. This link is too old.")
        if body is None:
            return {"title": spot["title"], "prompt": spot["site_prompt"], "hints": ["the longest prefix wins"]}
        self.checks.append(body["answer"])
        if comparable(body["answer"], "") != comparable(self.sim.route_answer(spot["site_prompt"]), ""):
            return {"correct": False, "message": "Not right."}
        return {"correct": True, "message": "Right.", "token": f"CODE-{spot_id}-{level}"}


class _Channel:
    def __init__(self, sim: MazeSim) -> None:
        self.sim, self.queue, self.dead = sim, deque(), False

    def push(self, message: dict) -> None:
        self.queue.append(json.dumps(message))

    def push_text(self, text: str) -> None:
        self.queue.append(text)

    def send_text(self, text: str) -> None:
        if self.dead:
            raise WsClosed(1006, "simulated drop")
        self.sim.handle(text)

    def recv_text(self, timeout: float = 1.0) -> Optional[str]:
        if self.dead:
            raise WsClosed(1006, "simulated drop")
        if self.queue:
            return self.queue.popleft()
        self.sim.clock.sleep(timeout)
        return None

    def close(self) -> None:
        self.queue.clear()


class OracleModel(Model):
    """A pretend model that knows the simulator's answers, with an adjustable error rate."""

    def __init__(self, sim: MazeSim, name: str = "oracle", error_rate: float = 0.0, seed: int = 0, seconds: float = 4.0) -> None:
        self.sim, self.name, self.error_rate, self.seconds = sim, name, error_rate, seconds
        self.rng = random.Random(f"{name}-{seed}")

    def complete(self, system: str, prompt: str) -> str:
        self.sim.clock.sleep(self.seconds)
        for spot in self.sim.spots.values():
            question = spot.get("site_prompt") or spot.get("prompt")
            if question and question in prompt:
                if self.rng.random() < self.error_rate:
                    return f"ANSWER: wrong-{self.rng.randrange(10**9)}"
                answer = self.sim.route_answer(question) if spot.get("site_prompt") else spot["answer"]
                return f"I worked it out.\nANSWER: {answer}"
        raise ModelError("the oracle does not know this task")
