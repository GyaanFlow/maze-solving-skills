"""The control loop: observe, choose, walk one step, solve what is under our feet, and keep a list for you."""
from __future__ import annotations

import queue
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from gameagent.core.answering import Proposal, Solver
from gameagent.core.clock import Clock
from gameagent.core.policy import PolicyError
from gameagent.core.protocol import CommandError, Connection, Unavailable

from . import forensics
from .control import SAFE_WHILE_BUSY, Control
from .answers import about_the_observatory, client_ok, needs_your_own_words, questions_of, task_from_spot
from .pathing import distances, is_frontier, nearest_frontier, route
from .strategy import Goal, Memory, Strategy
from .world import DIRS, World, to_ms


@dataclass
class Options:
    confirm: bool = False  # ask before every submission
    step_timeout: float = 3.0
    background_solving: bool = False  # think on another thread so the connection stays alive
    reserve_seconds: float = 45.0  # stop this long before the end and fetch the result
    think_seconds: float = 150.0  # longest wait for one answer while the connection is kept alive
    max_tries: int = 1  # submissions per task level before it is yours
    idle_limit: float = 180.0  # stop after this long with nothing to do (when the maze has no clock)
    settle_seconds: float = 4.0  # wait this long before believing there is nothing to do: messages may be on the way
    lift_after: float = 150.0  # shut in a room with only your tasks left: leave by its lift after this long
    receipt_path: Optional[Path] = None
    console_headers: Optional[Callable[[], str]] = None  # reads the observatory's hidden network reading
    stay_open: bool = False  # keep waiting for your commands when the agent has nothing left to do
    record_rooms: bool = True  # look around each new room once: later questions ask about it
    manual: bool = False  # start waiting for direct commands instead of choosing tasks


@dataclass
class Todo:
    number: int
    key: str
    kind: str
    title: str
    point: tuple
    spot_id: str
    detail: str = ""
    guess: Optional[str] = None
    done: bool = False


@dataclass
class Stats:
    steps: int = 0
    visited: int = 0
    submitted: int = 0
    solved: int = 0
    wrong: int = 0
    refused: int = 0
    errors: int = 0


BEGIN_WITH_SECONDS = 600  # time kept for the questions that are set from what you have seen


class Agent:
    def __init__(self, conn: Connection, world: World, solver: Solver, strategy: Optional[Strategy] = None, options: Optional[Options] = None,
                 clock: Optional[Clock] = None, say: Callable[[str], None] = print, ask: Optional[Callable[[str], str]] = None,
                 website=None, labs=None, desk=None) -> None:
        self.conn, self.world, self.solver = conn, world, solver
        self.website = website  # opens "on another website" tasks (website.WebsiteTasks); None leaves them to you
        self.labs = labs  # plays the lab games (labs.manager.LabManager); None leaves them to you
        self.desk = desk  # a folder an AI agent watches (gameagent.core.desk.Desk)
        self._goto: list = []  # rooms to walk to
        self._look_errors = 0
        self._room_waits: dict = {}
        self._last_status = self._last_receipt = -1e18
        self.strategy = strategy or Strategy()
        self.options = options or Options()
        self.manual = self.options.manual  # True: an AI agent (or you) chooses; False: the engine does
        self.roam = False  # manual mode: explore between your commands
        self.control = Control(self)
        self.clock = clock or conn.clock
        self.say, self.ask = say, ask
        self.memory = Memory()
        self.stats = Stats()
        self.todos: list[Todo] = []
        self.inbox: "queue.Queue[str]" = queue.Queue()
        self.paused = False
        self.stopping = False
        self.receipt = ""
        self.claims: dict = {}
        self._bumps: dict = {}
        self._tries: dict = {}
        self._forced: Optional[tuple] = None
        self._last_step = 0.0
        self._idle_since: Optional[float] = None
        self._noticed: set = set()
        self._inspected: set = set()
        self._announced_idle = False
        self._refusal = ""
        self._refusals: dict = {}
        self._codes: dict = {}  # spot id -> code earned on a website and not yet handed in
        self._website_failures: dict = {}
        self._pace = 1.0  # grows when the maze says we step too fast
        self._leaving: Optional[int] = None  # set while heading for a lift: the number of rides seen when we set off

    # ------------------------------------------------------------------ small helpers
    def server_now(self) -> float:
        return self.clock.now_ms() + self.world.offset_ms

    def todo(self, kind: str, spot: dict, detail: str = "", guess: Optional[str] = None, point: Optional[tuple] = None) -> Todo:
        spot_id = str(spot.get("id", ""))
        key = f"{kind}:{spot_id or self.world.me}:{spot.get('level', '')}"
        for item in self.todos:
            if item.key == key:
                item.detail, item.guess, item.done = detail or item.detail, guess or item.guess, False
                return item
        item = Todo(len(self.todos) + 1, key, kind, str(spot.get("title") or spot.get("label") or spot.get("type") or kind), point or self.world.me, spot_id, detail, guess)
        self.todos.append(item)
        self.say(f"[for you #{item.number}] {kind}: {item.title} at {item.point[0]},{item.point[1]}" + (f" (best guess: {guess})" if guess else ""))
        return item

    def notice_things(self) -> None:
        """Put people-only things on your list as soon as they are seen."""
        wanted = {"perk": ("gift", "Take it in your browser (it may ask you to sign in)."),
                  "observe": ("observatory", "Visit it yourself when ready: you cannot go back. The agent avoids it unless --visit-observatory.")}
        for point, obj in list(self.world.objs.items()):
            kind = obj.get("type")
            if kind in wanted and not obj.get("claimed") and not (kind == "observe" and self.strategy.visit_observatory):
                self._notice(point, obj, wanted[kind][0], wanted[kind][1])
        for point, door in list(self.world.doors.items()):
            if door.get("kind") == "coop":
                self._notice(point, {"id": f"door-{point}", "title": door.get("name", "Team door")}, "team door", "Needs other students standing on its squares.")

    def look_around(self) -> None:
        """Write down what each new room says and shows: later questions ask about it."""
        region = (self.world.region or {}).get("id")
        wanted = self.world.forensics or (self.options.record_rooms and self._look_errors < 3)
        if not wanted or region is None or region in self._inspected:
            return
        self._inspected.add(region)
        room = str((self.world.region or {}).get("name", ""))
        try:
            seen = self.conn.command({"t": "inspect"}, timeout=8)
        except CommandError as e:
            self._look_errors += e.code not in ("offline", "timeout")
            return
        if seen.get("text"):
            self.world.note_observation(f"{seen.get('room', 'Room')}: {seen['text']}")
            for visit in reversed(self.world.visits):
                if visit["room"] == room:
                    visit["look"] = str(seen["text"])
                    break

    def _notice(self, point: tuple, obj: dict, kind: str, detail: str) -> None:
        if (kind, point) not in self._noticed:
            self._noticed.add((kind, point))
            self.todo(kind, {"id": obj.get("id", ""), "title": obj.get("title") or kind}, detail, point=point)

    # ------------------------------------------------------------------ main loop
    def wait_until_ready(self, seconds: float = 30.0) -> None:
        end = self.clock.now_ms() + seconds * 1000
        while not self.world.ready:
            if self.clock.now_ms() > end:
                raise Unavailable("the maze did not send its first message (is it open for you?)")
            self.conn.pump(0.2)

    def run(self, max_ticks: int = 10_000_000) -> Stats:
        self.conn.connect()
        try:
            self.wait_until_ready()
            self.say(f"Entered the maze as {self.world.handle} at {self.world.me}.")
            for _ in range(max_ticks):
                try:
                    if not self.tick():
                        break
                except Unavailable:
                    raise
                except CommandError as e:
                    self.stats.errors += 1
                    self.conn.journal.write("tick_error", f"{e.code}: {e.message}")
                    self.conn.pump(1.0)
                except PolicyError as e:
                    self.stats.refused += 1
                    self.say(str(e))
                    self.conn.pump(0.5)
                except Exception as e:  # keep playing; the journal has the detail
                    self.stats.errors += 1
                    self.conn.journal.write("tick_error", f"{type(e).__name__}: {e}")
                    if self.stats.errors > 200:
                        raise
                    self.conn.pump(1.0)
        finally:
            self.control.stop_scripts()
            if self.labs is not None:
                self.labs.stop.set()
            self.save_receipt()
            if self.desk is not None:
                self.desk.write("status.json", {**self.snapshot(), "finished": True})
        return self.stats

    def tick(self) -> bool:
        self.conn.pump(0.0)
        while not self.inbox.empty():
            self._take_command(self.inbox.get())
        if self.stopping:
            return False
        left = self.world.remaining_seconds(self.clock.now_ms())
        if left is not None and left <= self.options.reserve_seconds:
            if left <= 0 and not self.stats.visited:
                self.say("Your time in this maze is already used up (it runs from your first entry), so there is nothing to play. "
                         "Use a maze you have not entered.")
            else:
                self.say("Time is nearly over: stopping.")
            return False
        if self.paused or not self.world.ready:
            self.conn.pump(0.5)
            return True
        self.notice_things()
        self.look_around()
        self._report()
        if self.manual and not self._forced and not self._goto and self._leaving is None:
            if self.roam:
                self._roam()
            else:
                self.conn.pump(0.3)  # waiting for the next direct command
            return True
        if self.world.blocked_until > self.server_now():
            self.conn.pump(min(2.0, (self.world.blocked_until - self.server_now()) / 1000.0 + 0.1))
            return True
        table = self.strategy.table(self.world, self.memory)
        goal = (self._forced_goal(table) or self._leaving_goal() or self.strategy.choose(self.world, self.memory, self.server_now(), table, left)
                or self.strategy.way_out(self.world, self.memory))
        if goal is not None and goal.kind == "exit":
            table = self.strategy.table(self.world, self.memory, allow=goal.point)
        if goal is None:
            return self._idle()
        self._idle_since = None
        if goal.point == self.world.me:
            if goal.kind == "task":
                self.visit(goal)
            else:
                self.memory.stale.add(goal.point)
            return True
        self.walk(goal, table)
        return True

    def _roam(self) -> None:
        """One step into unknown ground while the player thinks, so new tasks keep appearing. Opens nothing, and never
        crosses a door that shuts behind you: in or near such rooms only a command moves you."""
        shut = self.world.one_way_squares() | self.world.debrief_squares()
        if self.world.me not in shut and self.world.blocked_until <= self.server_now():
            table = distances(self.world, self.world.me, self.strategy.avoid(self.world, self.memory) | shut)
            frontier = nearest_frontier(self.world, table, self.memory.stale)
            if frontier is not None:
                if frontier[0] != self.world.me:
                    self.walk(Goal("explore", frontier[0], 0.0), table)
                    return
                self.memory.stale.add(frontier[0])
        self.conn.pump(0.3)

    def snapshot(self) -> dict:
        """Where the game stands, for whoever is watching the desk."""
        left = self.world.remaining_seconds(self.clock.now_ms())
        return {"marks": self.world.total, "seconds_left": None if left is None else round(left), "at": list(self.world.me),
                "room": (self.world.region or {}).get("name"), "solved": self.stats.solved, "wrong": self.stats.wrong, "paused": self.paused,
                "labs": self.labs.summary() if self.labs else "off", "bag": self.world.inventory,
                "yours": [{"number": t.number, "kind": t.kind, "title": t.title, "at": list(t.point), "detail": t.detail, "guess": t.guess}
                          for t in self.todos if not t.done],
                "recent_messages": self.world.messages[-8:]}

    def _report(self) -> None:
        now = self.clock.now_ms()
        if self.labs and now - self._last_receipt > 60_000:  # lab marks arrive by themselves
            self._last_receipt = now
            self.save_receipt()
        if self.desk is not None and now - self._last_status > 5_000:
            self._last_status = now
            self.desk.write("status.json", self.snapshot())

    def _take_command(self, line: str) -> None:
        self.conn.journal.write("your_command", line)
        parts = line.strip().split(" ", 2)
        if parts[0] == "ctl" and len(parts) == 3 and re.fullmatch(r"[A-Za-z0-9-]{1,40}", parts[1]):
            reply = self.control.run(parts[1], parts[2])
            self.say(f"ctl {parts[1]}: {'ok' if reply.get('ok') else reply.get('error')}")
        else:
            reply = self.handle_command(line)
            self.say(reply)
        self.conn.journal.write("agent_reply", reply)

    def _commands_while_busy(self) -> None:
        """While waiting for an answer: commands that neither move nor touch the maze can still run."""
        waiting = []
        while not self.inbox.empty():
            line = self.inbox.get()
            parts = line.strip().split(" ", 3)
            if parts[0] == "ctl" and len(parts) >= 3 and parts[2] in SAFE_WHILE_BUSY:
                self._take_command(line)
            else:
                waiting.append(line)
        for line in waiting:
            self.inbox.put(line)

    def _idle(self) -> bool:
        if self.control.busy() or (self.labs and self.labs.busy()):
            self._idle_since = None
            self.conn.pump(1.0)
            return True
        wait = self.strategy.next_revisit(self.world, self.memory, self.server_now())
        if self._idle_since is None:
            self._idle_since = self.clock.now_ms()
        if wait is None and not self._forced:
            idle = (self.clock.now_ms() - self._idle_since) / 1000.0
            if idle < self.options.settle_seconds:
                self.conn.pump(0.5)  # a new position or newly seen squares may still be travelling to us
                return True
            # shut in with only your tasks left: do not lose the rest of the game waiting
            if self.strategy.lift(self.world, self.memory) is not None and self.strategy.work_beyond(self.world, self.memory):
                if not self.options.stay_open or idle >= self.options.lift_after:
                    self.say("Taking the lift back to the other tasks.")
                    self._leaving = self.world.jumps
                    return True
                if not self._announced_idle:
                    self._announced_idle = True
                    self.say(f"The tasks left in this room are yours ('list', 'answer N <text>'). You cannot come back: type 'lift' to leave "
                             f"now, otherwise I leave in {self.options.lift_after:.0f} seconds.")
                self.conn.pump(1.0)
                return True
            if not self.options.stay_open:
                self.say("Nothing left that the agent can do by itself.")
                return False
            if not self._announced_idle:
                self._announced_idle = True
                self.say("Nothing left that I can do by myself. Type 'list' to see yours, or 'quit' to finish.")
            self.conn.pump(1.0)
            return True
        if not self.options.stay_open and self.world.ends_at is None and self.clock.now_ms() - self._idle_since > self.options.idle_limit * 1000:
            return False
        self.conn.pump(1.0)
        return True

    def walk(self, goal: Goal, table: dict) -> None:
        path = route(table, goal.point)
        if not path:
            (self.memory.stale if goal.kind == "explore" else self.memory.done).add(goal.point if goal.kind == "explore" else goal.spot_id)
            return
        gap = self._last_step + self.world.step_ms * 0.95 * self._pace - self.clock.now_ms()
        if gap > 0:
            self.conn.pump(gap / 1000.0)
        before = self.world.me
        jumps = self.world.jumps
        dx, dy = DIRS[path[0]]
        target = (before[0] + dx, before[1] + dy)
        self._last_step = self.clock.now_ms()
        try:
            self.conn.command({"t": "step", "d": path[0]}, timeout=self.options.step_timeout)
        except CommandError as e:
            if e.code == "offline":
                raise
            if e.code != "timeout":
                self.conn.journal.write("step_refused", f"{e.code}: {e.message}")
                if re.search(r"too.?(fast|soon|many)|slow|rate|busy|stun|cannot move|can't move|wait", f"{e.code} {e.message}", re.I):
                    self._pace = min(2.0, self._pace * 1.25)  # about our timing, not about that square
                else:
                    self._bump(target)
                self.conn.pump(0.5)
                return
            self.conn.journal.write("step_unanswered", e.message)
        end = self.clock.now_ms() + self.world.step_ms * 5
        while self.world.me == before and self.clock.now_ms() < end:
            self.conn.pump(self.world.step_ms / 2000.0)
        if self.world.jumps > jumps:  # a revolving door or lift moved us: do not step there again
            self.memory.hazards.add(target)
            self.world.note_observation(f"Square {target} moved me to {self.world.me}.")
        elif self.world.me == target:
            self.stats.steps += 1
            self._pace = max(1.0, self._pace * 0.995)
            self._bumps.pop(target, None)
            if goal.kind == "explore" and target == goal.point and is_frontier(self.world, target):
                self.conn.pump(self.world.step_ms / 1000.0)
                if is_frontier(self.world, target):
                    self.memory.stale.add(target)
        elif self.world.me == before:
            if self.world.blocked_until <= self.server_now():
                self._bump(target)
        # otherwise a position update arrived late: the next tick plans again from where we really are

    def _bump(self, target: tuple) -> None:
        self._bumps[target] = self._bumps.get(target, 0) + 1
        if self._bumps[target] >= 3:
            self.memory.hazards.add(target)

    # ------------------------------------------------------------------ spots
    def visit(self, goal: Goal) -> None:
        self.stats.visited += 1
        try:
            spot = self.conn.command({"t": "examine"}).get("spot")
        except CommandError as e:
            if e.code in ("offline", "timeout"):
                raise
            self.memory.revisit[goal.spot_id] = self.server_now() + 30_000
            return
        if not isinstance(spot, dict):
            self.memory.done.add(goal.spot_id)
            return
        self.handle_spot(spot, goal.spot_id)

    def handle_spot(self, spot: dict, spot_id: str) -> None:
        spot_id = str(spot.get("id") or spot_id)
        self.memory.info[spot_id] = spot
        self.memory.learn(spot)
        if self._forced and self._forced[0].spot_id == spot_id:
            item, value, is_code = self._forced
            self._forced = None
            self._hand_in(spot, spot_id, item, value, is_code)
            return
        if spot.get("type") == "observe":
            self.world.record_readings(spot)
            if spot.get("header") and self.options.console_headers:
                try:
                    self.world.note_observation(f"Observatory network response headers: {self.options.console_headers()}")
                except Exception as e:  # the other readings are still useful
                    self.conn.journal.write("console_error", f"{type(e).__name__}: {e}")
            self.say("Observatory readings recorded.")
            self.memory.done.add(spot_id)
            return
        if spot.get("type") not in (None, "challenge"):
            self.todo(str(spot.get("type")), spot, str(spot.get("text") or ""))
            self.memory.done.add(spot_id)
            return
        cooldown = to_ms(spot.get("cooldown_until"))
        if cooldown > self.server_now():
            self.memory.revisit[spot_id] = cooldown
            return
        if spot_id in self._codes:
            self._hand_in_code(spot, spot_id)
            return
        verbs = spot.get("verbs") or []
        if "roll" in verbs and not spot.get("rolls"):
            rolled = self.conn.command({"t": "roll", "spot": spot_id}).get("spot")
            if isinstance(rolled, dict):
                spot = rolled
                self.memory.info[spot_id] = spot
                verbs = spot.get("verbs") or []
        if "begin" in verbs and "answer" not in verbs:
            spot = self._begin(spot, spot_id)
            if spot is None:
                return
            verbs = spot.get("verbs") or []
        if "answer" in verbs:
            self._try_answer(spot, spot_id)
        elif "link" in verbs:
            if spot.get("lab") and self.labs is not None:
                self._try_lab(spot, spot_id)
            elif spot.get("lab"):
                self._give_up(spot, spot_id, "A game on another site: 'link N' gives its address; your marks come back by themselves.", kind="website task")
            elif self.website is not None and spot.get("kind") == "external":
                self._try_website(spot, spot_id)
            else:
                self._give_up(spot, spot_id, self._website_help(spot), kind="website task")
        else:
            if spot.get("status") not in ("solved",):
                self.todo("task", spot, str(spot.get("prompt") or spot.get("text") or ""))
            self.memory.done.add(spot_id)

    def _begin(self, spot: dict, spot_id: str) -> Optional[dict]:
        """Autopilot starts "Start questions" tasks late: their questions cover everything seen until then."""
        left = self.world.remaining_seconds(self.clock.now_ms())
        if left is not None and left > BEGIN_WITH_SECONDS:
            self.memory.revisit[spot_id] = self.server_now() + (left - BEGIN_WITH_SECONDS) * 1000
            self.say(f"{spot.get('title')}: its questions cover what has been seen, so I start them with "
                     f"{BEGIN_WITH_SECONDS // 60} minutes left (now: ctl begin {spot_id})")
            return None
        view = self.conn.command({"t": "begin", "spot": spot_id}).get("spot")
        if not isinstance(view, dict):
            self._give_up(spot, spot_id, "Select 'Start questions' on this task.")
            return None
        self.memory.info[spot_id] = view
        self.memory.learn(view)
        return view

    def _try_lab(self, spot: dict, spot_id: str) -> None:
        try:
            link = self.conn.command({"t": "link", "spot": spot_id})
        except CommandError as e:
            if e.code in ("offline", "timeout"):
                raise
            self._website_failed(spot, spot_id, e.message)
            return
        outcome = self.labs.attach(link.get("url", ""), link.get("ticket", ""))
        if outcome is None:
            self._give_up(spot, spot_id, "A game on another site: 'link N' gives its address.", kind="website task")
            return
        self.say(f"{spot.get('title')}: {outcome}")
        self.memory.done.add(spot_id)

    def _give_up(self, spot: dict, spot_id: str, detail: str, guess: Optional[str] = None, kind: str = "task") -> None:
        self.todo(kind, spot, detail, guess)
        self.memory.done.add(spot_id)

    @staticmethod
    def _website_help(spot: dict) -> str:
        return (f"{spot.get('prompt') or ''}\n'link N' gives the address. Paste the question there as 'solve <question>' for an answer, "
                "then hand in the code with 'code N <code>'.")

    def _meanwhile(self, work: Callable[[], object], seconds: float):
        """Run slow work (a model, a web page) while the maze connection stays alive."""
        if not self.options.background_solving:
            return work()
        box: list = []

        def run() -> None:
            try:
                box.append((True, work()))
            except Exception as e:
                box.append((False, e))

        thread = threading.Thread(target=run, daemon=True)
        started = self.clock.now_ms()
        thread.start()
        while thread.is_alive():
            self.conn.pump(0.25)
            self._commands_while_busy()
            left = self.world.remaining_seconds(self.clock.now_ms())
            if self.stopping or (left is not None and left <= self.options.reserve_seconds):
                raise TimeoutError("ran out of time while waiting")
            if thread.is_alive() and self.clock.now_ms() - started > seconds * 1000:
                raise TimeoutError(f"took longer than {seconds:.0f} seconds")
        if not box:
            raise RuntimeError("the work stopped unexpectedly")
        ok, value = box[0]
        if not ok:
            raise value
        return value

    def _solve(self, task) -> Proposal:
        started = self.clock.now_ms()
        try:
            if any(m.name == "human" for m in self.solver.models):
                proposal = self.solver.solve(task)  # reads your keyboard: no time limit, same thread
            else:
                proposal = self._meanwhile(lambda: self.solver.solve(task), self.options.think_seconds)
        except Unavailable:
            raise
        except Exception as e:
            proposal = Proposal(None, False, reason=f"{type(e).__name__}: {e}")
        spent = (self.clock.now_ms() - started) / 1000.0
        self.strategy.solve_seconds = max(5.0, 0.7 * self.strategy.solve_seconds + 0.3 * spent)
        return proposal

    def _approved(self, title: object, answer: str) -> bool:
        if not self.options.confirm or self.ask is None:
            return True
        return self.ask(f"Submit '{answer}' for {title}? [y/N] ").strip().lower() == "y"

    # ------------------------------------------------------------------ tasks on the maze's task page
    def _website_failed(self, spot: dict, spot_id: str, why: str) -> None:
        self.conn.journal.write("website_error", {"spot": spot_id, "why": why})
        count = self._website_failures[spot_id] = self._website_failures.get(spot_id, 0) + 1
        if count >= 3:
            self._give_up(spot, spot_id, self._website_help(spot) + f"\n({why})", kind="website task")
        else:
            self.memory.revisit[spot_id] = self.server_now() + 20_000

    def _last_try_is_yours(self, spot: dict, used: list) -> bool:
        """After a restart the maze still knows what was sent: do not spend the only try left on a task already answered."""
        return spot.get("tries_left") == 1 and isinstance(spot.get("attempts"), int) and spot["attempts"] > 0 and not used

    def _try_website(self, spot: dict, spot_id: str) -> None:
        if self._last_try_is_yours(spot, self._tries.get((spot_id, "any"), [])):
            self._give_up(spot, spot_id, self._website_help(spot) + "\n(an earlier answer was already sent: the last try is yours)",
                          kind="website task")
            return
        try:
            link = self.conn.command({"t": "link", "spot": spot_id})
        except CommandError as e:
            if e.code in ("offline", "timeout"):
                raise
            self._website_failed(spot, spot_id, e.message)
            return
        ticket = self.website.ticket_from(link.get("url", ""), link.get("ticket", ""))
        if ticket is None:  # a lab game, or a different page: the puzzle table, the exam, another site
            outcome = self.labs.attach(link.get("url", ""), link.get("ticket", "")) if self.labs else None
            if outcome is not None:
                self.say(f"{spot.get('title')}: {outcome}")
                self.memory.done.add(spot_id)
                return
            self._give_up(spot, spot_id, self._website_help(spot), kind="website task")
            return
        try:
            page = self._meanwhile(lambda: self.website.task(ticket), 40)
            question = str(page.get("prompt") or "")
        except (Unavailable, OSError, TimeoutError, RuntimeError, ValueError, AttributeError) as e:
            self._website_failed(spot, spot_id, str(e))
            return
        if not question:
            self._give_up(spot, spot_id, self._website_help(spot), kind="website task")
            return
        key = (spot_id, spot.get("level"), question)
        used = self._tries.setdefault(key, [])
        if len(used) >= self.options.max_tries:
            self._give_up(spot, spot_id, self._website_help(spot) + f"\nThe question: {question}", used[-1], kind="website task")
            return
        proposal = self._solve(task_from_spot({"title": page.get("title") or spot.get("title"), "prompt": question, "hints": page.get("hints")}, []))
        self.conn.journal.write("proposal", {"spot": spot_id, "answer": proposal.answer, "confident": proposal.confident, "attempts": proposal.attempts})
        if proposal.answer is None or not proposal.confident or proposal.answer in used or not self._approved(spot.get("title"), proposal.answer):
            self._give_up(spot, spot_id, self._website_help(spot) + f"\nThe question: {question}\n({proposal.reason})", proposal.answer,
                          kind="website task")
            return
        try:
            reply = self._meanwhile(lambda: self.website.check(ticket, proposal.answer), 40)
            correct, code = bool(reply.get("correct")), str(reply.get("token") or "")
        except (Unavailable, OSError, TimeoutError, RuntimeError, ValueError, AttributeError) as e:
            self._website_failed(spot, spot_id, str(e))
            return
        used.append(proposal.answer)
        self._tries.setdefault((spot_id, "any"), []).append(proposal.answer)
        self.stats.submitted += 1
        if correct and code:
            self._codes[spot_id] = code
            self._hand_in_code(spot, spot_id)
            return
        self.stats.wrong += 1
        self.say(f"{spot.get('title')}: the task page did not accept the answer - {reply.get('message', '')}")
        if len(used) < self.options.max_tries:
            self.memory.revisit[spot_id] = self.server_now() + 15_000
        else:
            self._give_up(spot, spot_id, self._website_help(spot) + f"\nThe question: {question}\n(the answer was wrong)", kind="website task")

    def _hand_in_code(self, spot: dict, spot_id: str) -> None:
        try:
            result = self.conn.command({"t": "token", "spot": spot_id, "token": self._codes[spot_id]})
        except CommandError as e:
            if e.code in ("offline", "timeout"):
                self.memory.revisit[spot_id] = self.server_now() + 5_000  # the code is kept for the next visit
                return
            self._codes.pop(spot_id)
            self._website_failed(spot, spot_id, e.message)
            return
        self._codes.pop(spot_id)
        if result.get("inventory") is not None:
            self.world.inventory = dict(result["inventory"])
        self.say(f"{spot.get('title')}: solved - {result.get('message', '')}")
        self._solved(spot, spot_id, result.get("spot") if isinstance(result.get("spot"), dict) else {})

    def _solved(self, spot: dict, spot_id: str, view: dict) -> None:
        """Bookkeeping after marks arrived: come back for the next level, or finish with this spot."""
        self.stats.solved += 1
        if view:
            self.memory.info[spot_id] = view
            self.memory.learn(view)
        position = self.world.objs.get(self.world.me)
        if position is not None and view.get("status"):
            position["status"] = view["status"]
        self.memory.solved_titles[spot.get("title")] = self.memory.solved_titles.get(spot.get("title"), 0) + 1
        cooldown = to_ms(view.get("cooldown_until"))
        if {"answer", "link"} & set(view.get("verbs") or []) or cooldown > self.server_now():
            self.memory.done.discard(spot_id)
            self.memory.revisit[spot_id] = cooldown or self.server_now() + 15_000
        else:
            self.memory.done.add(spot_id)
        self.save_receipt()

    def _try_answer(self, spot: dict, spot_id: str) -> None:
        if needs_your_own_words(spot):
            self.todo("your own words", spot, str(spot.get("prompt") or ""))
            self.memory.done.add(spot_id)
            return
        if about_the_observatory(spot) and not self.world.saw_readings():
            self.todo("task", spot, str(spot.get("prompt") or "") + "\n(it asks about observatory readings that were not recorded)")
            self.memory.done.add(spot_id)
            return
        key = (spot_id, spot.get("level"), spot.get("prompt"))
        used = self._tries.setdefault(key, [])
        if self._last_try_is_yours(spot, used):
            self._give_up(spot, spot_id, str(spot.get("prompt") or "") + "\n(an earlier answer was already sent: the last try is yours)")
            return
        if len(used) >= self.options.max_tries:
            self.todo("task", spot, str(spot.get("prompt") or ""), used[-1] if used else None)
            self.memory.done.add(spot_id)
            return
        proposal = self._from_memory(spot, spot_id) if questions_of(spot) else None
        if proposal == "later":
            return
        if proposal is None:
            task = task_from_spot(spot, self.world.notebook)
            if task.questions:
                task.notes = task.notes + [f"Entered {v['room']} at {forensics.clock_of(v['at'])}; sign: {v['sign']}; sensor: {v['sensor']}; "
                                           f"seen: {v['look']}" for v in self.world.visits]
            proposal = self._solve(task)
        self.conn.journal.write("proposal", {"spot": spot_id, "answer": proposal.answer, "confident": proposal.confident, "attempts": proposal.attempts})
        self.conn.pump(0.0)
        if proposal.answer is None or not proposal.confident or proposal.answer in used:
            self.todo("task", spot, str(spot.get("prompt") or "") + f"\n({proposal.reason})", proposal.answer)
            self.memory.done.add(spot_id)
            return
        if not self._approved(spot.get("title"), proposal.answer):
            self._give_up(spot, spot_id, str(spot.get("prompt") or ""), proposal.answer)
            return
        # thinking takes time: make sure we are still connected and standing on the same open task
        now_here = self.conn.command({"t": "examine"}).get("spot")
        if not isinstance(now_here, dict) or str(now_here.get("id")) != spot_id or "answer" not in (now_here.get("verbs") or []):
            self.memory.revisit[spot_id] = self.server_now() + 5_000
            return
        if now_here.get("prompt") != spot.get("prompt"):
            return  # the question changed while we were thinking: solve the new one next tick
        used.append(proposal.answer)
        if self.submit(now_here, spot_id, proposal.answer) is None and self._refusal not in ("offline", "timeout"):
            used.remove(proposal.answer)  # the maze refused it (too early, for example): no try was spent
            self._refusals[key] = self._refusals.get(key, 0) + 1
            if self._refusals[key] >= 3:
                self.todo("task", spot, str(spot.get("prompt") or "") + "\n(the maze keeps refusing the answer)", proposal.answer)
                self.memory.done.add(spot_id)

    def submit(self, spot: dict, spot_id: str, answer: str) -> Optional[dict]:
        command = {"t": "answer", "spot": spot_id, "answer": answer}
        flag = client_ok(spot, answer)
        if flag is not None:
            command["client_ok"] = flag
        self.stats.submitted += 1
        try:
            result = self.conn.command(command)
        except CommandError as e:
            self.stats.submitted -= 0 if e.code in ("offline", "timeout") else 1
            self._refusal = e.code
            self.say(f"The maze did not take the answer for {spot.get('title')}: {e.message}")
            wait = re.search(r"wait (\d+) second", e.message, re.I)
            self.memory.revisit[spot_id] = self.server_now() + (int(wait[1]) * 1000 + 800 if wait else 20_000)
            return None
        if result.get("inventory") is not None:
            self.world.inventory = dict(result["inventory"])
        self.world._set_clock(result.get("clock"))
        view = result.get("spot") if isinstance(result.get("spot"), dict) else {}
        if view:
            self.memory.info[spot_id] = view
            self.memory.learn(view)
        outcome = result.get("result")
        self.say(f"{spot.get('title')}: {outcome} - {result.get('message', '')}")
        position = self.world.objs.get(self.world.me)
        if position is not None and view.get("status"):
            position["status"] = view["status"]
        cooldown = to_ms(view.get("cooldown_until"))
        again = "answer" in (view.get("verbs") or []) or cooldown > self.server_now()
        if outcome == "solved":
            self._solved(spot, spot_id, view)
        elif outcome == "pending":
            self.memory.done.add(spot_id)
        else:
            self.stats.wrong += 1
            if again and len(self._tries.get((spot_id, spot.get("level"), spot.get("prompt")), [])) < self.options.max_tries:
                self.memory.revisit[spot_id] = cooldown or self.server_now() + 15_000
            else:
                self.todo("task", spot, str(spot.get("prompt") or "") + "\n(the answer was wrong)", None)
                self.memory.done.add(spot_id)
        return result

    def _from_memory(self, spot: dict, spot_id: str):
        """A Proposal from the room record, "later" while walking to a room it still needs, or None."""
        questions = questions_of(spot)
        answers = forensics.answer(questions, self.world.visits, str(spot.get("prompt") or ""), tuple(self.world.announcements))
        known = sum(a is not None for a in answers)
        if known < len(questions):
            missing = forensics.rooms_named([q for q, a in zip(questions, answers) if a is None], self.world.visits)
            if missing and self._room_waits.get(spot_id, 0) < 2 and "up to " not in str(spot.get("prompt") or ""):
                self._room_waits[spot_id] = self._room_waits.get(spot_id, 0) + 1
                self._goto.extend(name for name in missing if name not in self._goto)
                self.memory.revisit[spot_id] = self.server_now() + 20_000
                self.say(f"{spot.get('title')}: walking to {', '.join(missing)} first")
                return "later"
        unlimited = spot.get("tries_left") is None
        enough = known == len(questions) or (unlimited and known >= max(1, len(questions) - 1))
        if not enough or not questions:
            return None
        text = "\n".join(a if a is not None else "unknown" for a in answers)
        return Proposal(text, True, 1, [("room record", text)], "answered from the rooms seen")

    # ------------------------------------------------------------------ your commands
    def _leaving_goal(self) -> Optional[Goal]:
        if self._leaving is None:
            return None
        goal = self.strategy.lift(self.world, self.memory) if self.world.jumps == self._leaving else None
        if goal is None:  # we have ridden it (or there is none)
            self._leaving, self._announced_idle = None, False
        return goal

    def _room_goal(self, table: dict) -> Optional[Goal]:
        while self._goto:
            name = self._goto[0].lower()
            region = next((r for r in self.world.regions.values() if str(r.get("name", "")).lower() == name), None)
            if region is None or (self.world.region or {}).get("id") == region.get("id"):
                self._goto.pop(0)
                continue
            cx, cy = region["x"] + region["w"] // 2, region["y"] + region["h"] // 2

            def far(p: tuple) -> tuple:
                inside = region["x"] <= p[0] < region["x"] + region["w"] and region["y"] <= p[1] < region["y"] + region["h"]
                return (not inside, table[p][0] if inside else abs(p[0] - cx) + abs(p[1] - cy))

            point = min(table, key=far)
            if point == self.world.me:
                self._goto.pop(0)  # as close as we can get
                continue
            return Goal("explore", point, float("inf"))
        return None

    def _forced_goal(self, table: dict) -> Optional[Goal]:
        if not self._forced:
            return self._room_goal(table)
        item = self._forced[0]
        if item.point not in table:
            lift = self.strategy.lift(self.world, self.memory)
            if lift is not None:
                return lift  # shut in: leave by the lift first, then go there
            self.say(f"I cannot find a safe way to #{item.number}.")
            self._forced = None
            return None
        return Goal("task", item.point, float("inf"), item.spot_id)

    def _hand_in(self, spot: dict, spot_id: str, item: Todo, value: str, is_code: bool) -> None:
        if is_code:
            try:
                result = self.conn.command({"t": "token", "spot": spot_id, "token": value.strip()})
                self.say(str(result.get("message", "Code handed in.")))
                item.done = True
                self._solved(spot, spot_id, result.get("spot") if isinstance(result.get("spot"), dict) else {})
            except CommandError as e:
                self.say(f"The code was not accepted: {e.message}")
        elif self.submit(spot, spot_id, value) is not None:
            item.done = True

    def handle_command(self, line: str) -> str:
        word, _, rest = line.strip().partition(" ")
        word = word.lower()
        number, _, value = rest.strip().partition(" ")
        item = next((t for t in self.todos if str(t.number) == number.lstrip("#")), None)
        if word in ("pause", "p"):
            self.paused = True
            return "Paused. You can use the maze in your browser. Type 'resume' to continue."
        if word in ("resume", "r"):
            self.paused = False
            return "Resumed."
        if word in ("quit", "q", "stop"):
            self.stopping = True
            return "Stopping."
        if word == "status":
            left = self.world.remaining_seconds(self.clock.now_ms())
            clock = "no clock" if left is None else f"{int(left // 60)}:{int(left % 60):02d} left"
            return f"{self.world.total:g} marks, {clock}, {self.stats.solved} solved, {self.stats.wrong} wrong, at {self.world.me}, bag {self.world.inventory or '{}'}"
        if word == "list":
            rows = [f"#{t.number} {t.kind}: {t.title} at {t.point[0]},{t.point[1]}" + (f" [guess: {t.guess}]" if t.guess else "") for t in self.todos if not t.done]
            return "\n".join(rows) or "Nothing on your list."
        if word == "show" and item:
            return f"{item.title} at {item.point}\n{item.detail}" + (f"\nBest guess: {item.guess}" if item.guess else "")
        if word in ("answer", "code") and item and value:
            self._forced = (item, value.replace("\\n", "\n"), word == "code")
            self.memory.revisit.pop(item.spot_id, None)
            self.paused = False
            return f"Going to #{item.number} to hand it in."
        if word == "link" and item:
            try:
                return str(self.conn.command({"t": "link", "spot": item.spot_id}).get("url", "no address returned"))
            except CommandError as e:
                return f"No address: {e.message}"
        if word == "solve" and rest.strip():
            proposal = self._solve(task_from_spot({"title": "your question", "prompt": rest.strip().replace("\\n", "\n")}, self.world.notebook))
            if proposal.answer is None:
                return f"No answer ({proposal.reason})."
            return f"Answer: {proposal.answer}" + ("" if proposal.confident else f"  (not certain: {proposal.reason})")
        if word in ("lab", "stream", "bugs"):
            return self.labs.command(word, rest) if self.labs else "Lab games are off."
        if word == "goto" and rest.strip():
            names = [str(r.get("name")) for r in self.world.regions.values()]
            match = next((n for n in names if n.lower() == rest.strip().lower()), None)
            if match is None:
                return f"No room called '{rest.strip()}'."
            self._goto.append(match)
            self.paused = False
            return f"Walking to {match}."
        if word == "rooms":
            return "\n".join(f"{forensics.clock_of(v['at'])} {v['room']}: {v['sign']} | {v['sensor']} | {v['look']}"
                             for v in self.world.visits[-60:]) or "No room recorded yet."
        if word == "lift":
            if self.strategy.lift(self.world, self.memory) is None:
                return "I do not see a lift I can walk to."
            self._leaving, self.paused = self.world.jumps, False
            return "Going to the lift."
        if word == "notes":
            return "\n".join(self.world.notebook[-60:]) or "No notes yet."
        if word == "receipt":
            self.save_receipt()
            return self.receipt or "No result yet."
        return "Commands: status, list, show N, answer N <text>, code N <code>, link N, solve <question>, notes, rooms, goto <room>, lab, stream check|start, bugs check|submit, lift, pause, resume, receipt, quit"

    # ------------------------------------------------------------------ result
    def save_receipt(self) -> str:
        try:
            result = self.conn.command({"t": "receipt"}, timeout=8)
        except (CommandError, Unavailable, PolicyError, OSError, AttributeError):
            return self.receipt
        if result.get("receipt"):
            self.receipt = str(result["receipt"])
            self.claims = result.get("claims") or {}
            if isinstance(self.claims.get("total"), (int, float)):
                self.world.total = float(self.claims["total"])  # the maze reports your marks here
            if self.options.receipt_path:
                try:
                    self.options.receipt_path.parent.mkdir(parents=True, exist_ok=True)
                    self.options.receipt_path.write_text(self.receipt, encoding="utf-8")
                except OSError as e:
                    self.say(f"Could not save the result file: {e}")
        return self.receipt
