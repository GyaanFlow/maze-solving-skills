"""Choose where to go next: the known task with the best marks per second, or new ground."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .pathing import distances, is_frontier, nearest_frontier, passable
from .world import UNKNOWN, World

Point = tuple[int, int]
# squares the agent may walk over; anything else (traps, the one-way observatory, exits, new kinds) is avoided
SAFE_TO_ENTER = {"challenge", "perk", "dice", "donation", "jukebox", "dormant"}


@dataclass
class Memory:
    done: set = field(default_factory=set)  # spot ids with nothing left for the agent
    revisit: dict = field(default_factory=dict)  # spot id -> server time (ms) when it is worth going back
    hazards: set = field(default_factory=set)  # squares that stopped or moved us
    stale: set = field(default_factory=set)  # frontier squares that revealed nothing
    info: dict = field(default_factory=dict)  # spot id -> last full view
    solved_titles: dict = field(default_factory=dict)
    caps: dict = field(default_factory=dict)  # title -> (marks still paid in full, share paid afterwards)

    def learn(self, view: dict) -> None:
        """The maze pays each kind of task in full only up to a limit; remember what it told us."""
        left = view.get("cap_left")
        if view.get("title") and isinstance(left, (int, float)):
            after = view.get("after")
            self.caps[view["title"]] = (float(left), float(after) if isinstance(after, (int, float)) else 0.0)


@dataclass
class Goal:
    kind: str  # "task" | "explore" | "exit"
    point: Point
    score: float
    spot_id: str = ""


class Strategy:
    def __init__(self, solve_seconds: float = 25.0, default_marks: float = 4.0, explore_weight: float = 0.55, visit_observatory: bool = False) -> None:
        self.solve_seconds = solve_seconds
        self.default_marks = default_marks
        self.explore_weight = explore_weight
        self.visit_observatory = visit_observatory

    def avoid(self, world: World, memory: Memory) -> set:
        blocked = set(memory.hazards)
        safe = SAFE_TO_ENTER | ({"observe"} if self.visit_observatory else set())
        for point, obj in world.objs.items():
            if obj.get("type") not in safe:
                blocked.add(point)
        if not self.visit_observatory:
            one_way = world.one_way_squares()
            if world.me not in one_way:  # once inside, the door is shut anyway: move freely
                blocked |= one_way
        elif not world.saw_readings():
            blocked |= world.debrief_squares()  # its door shuts behind you: read the console first
        blocked.discard(world.me)
        return blocked

    def expected_marks(self, memory: Memory, spot_id: str) -> float:
        view = memory.info.get(spot_id) or {}
        known = [v.get("marks") for v in memory.info.values() if isinstance(v.get("marks"), (int, float))]
        marks = view.get("marks")
        if not isinstance(marks, (int, float)):
            marks = sum(known) / len(known) if known else self.default_marks
        title = view.get("title")
        if title in memory.caps:  # exact: what this kind of task still pays
            left, after = memory.caps[title]
            full = min(float(marks), max(0.0, left))
            return full + (float(marks) - full) * after
        if title in memory.solved_titles:
            marks *= 0.7  # a new kind of task pays more than another of the same kind
        return float(marks)

    def table(self, world: World, memory: Memory, allow: Optional[Point] = None) -> dict:
        return distances(world, world.me, self.avoid(world, memory) - {allow})

    def choose(self, world: World, memory: Memory, now_server_ms: float, table: Optional[dict] = None, time_left: Optional[float] = None) -> Optional[Goal]:
        table = table if table is not None else self.table(world, memory)
        step_s = world.step_ms / 1000.0
        best: Optional[Goal] = None
        for point, obj in world.objs.items():
            spot_id = str(obj.get("id", ""))
            wanted = obj.get("type") == "challenge" or (self.visit_observatory and obj.get("type") == "observe")
            if not wanted or spot_id in memory.done or point not in table:
                continue
            if spot_id not in memory.info and obj.get("status") in ("solved", "failed"):
                continue
            if obj.get("type") == "observe":
                return Goal("task", point, float("inf"), spot_id)  # read the console before anything else
            if now_server_ms < memory.revisit.get(spot_id, 0):
                continue
            walk = table[point][0] * step_s
            if time_left is not None and walk + 5 > time_left:
                continue
            expected = self.expected_marks(memory, spot_id)
            if expected <= 0:
                continue  # this kind of task pays nothing more
            score = expected / (walk + self.solve_seconds)
            if best is None or score > best.score:
                best = Goal("task", point, score, spot_id)
        frontier = nearest_frontier(world, table, memory.stale)
        if frontier:
            point, d = frontier
            score = self.explore_weight * self.default_marks / (d * step_s + self.solve_seconds)
            if best is None or score > best.score:
                best = Goal("explore", point, score)
        return best

    def lift(self, world: World, memory: Memory) -> Optional[Goal]:
        """The nearest lift we can walk to."""
        best = None
        for point, obj in world.objs.items():
            if obj.get("type") == "exit" and point not in memory.hazards and point != world.me:
                table = self.table(world, memory, allow=point)
                if point in table and (best is None or table[point][0] < best[0]):
                    best = (table[point][0], point)
        return None if best is None else Goal("exit", best[1], 0.0)

    def waiting_here(self, world: World, memory: Memory) -> bool:
        """Is any task we can walk to still open, for a next try or for you?"""
        inside = self.table(world, memory)
        return any(p in inside for p, o in world.objs.items() if o.get("type") == "challenge" and o.get("status") not in ("solved", "failed"))

    def work_beyond(self, world: World, memory: Memory) -> bool:
        """Is there an open task, or unexplored ground, that we cannot walk to from here?"""
        inside = self.table(world, memory)
        if any(p not in inside for p, o in world.objs.items() if o.get("type") == "challenge" and o.get("status") not in ("solved", "failed")):
            return True
        return any(p not in inside and p not in memory.stale and is_frontier(world, p) and passable(world, p, set())
                   for p in self._known_squares(world))

    def way_out(self, world: World, memory: Memory) -> Optional[Goal]:
        """Shut in a room with nothing left to do there: take its lift if there is work outside."""
        goal = self.lift(world, memory)
        if goal is None or self.waiting_here(world, memory):  # a lift ride may be one way
            return None
        return goal if self.work_beyond(world, memory) else None

    @staticmethod
    def _known_squares(world: World):
        return ((i % world.w, i // world.w) for i, code in enumerate(world.grid) if code != UNKNOWN)

    def next_revisit(self, world: World, memory: Memory, now_server_ms: float) -> Optional[float]:
        waits = [t for spot_id, t in memory.revisit.items() if spot_id not in memory.done and t > now_server_ms]
        return min(waits) if waits else None
