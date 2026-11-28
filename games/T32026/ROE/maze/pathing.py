"""Breadth-first routes over the part of the map we know."""
from __future__ import annotations

from collections import deque
from typing import Iterable, Optional

from .world import DIRS, DOOR, FLOOR, KEYDOOR, PAD, UNKNOWN, World

Point = tuple[int, int]


def passable(world: World, point: Point, avoid: set[Point]) -> bool:
    if point in avoid:
        return False
    code = world.tile(*point)
    if code in (FLOOR, DOOR, PAD):
        return True
    if code == KEYDOOR:
        return world.can_open(world.doors.get(point) or {})
    return False


def distances(world: World, start: Point, avoid: set[Point]) -> dict[Point, tuple[int, Optional[Point]]]:
    """For every reachable known square: (steps from start, previous square)."""
    seen: dict[Point, tuple[int, Optional[Point]]] = {start: (0, None)}
    queue = deque([start])
    while queue:
        here = queue.popleft()
        d = seen[here][0]
        for dx, dy in DIRS.values():
            nxt = (here[0] + dx, here[1] + dy)
            if nxt not in seen and passable(world, nxt, avoid):
                seen[nxt] = (d + 1, here)
                queue.append(nxt)
    return seen


def route(table: dict[Point, tuple[int, Optional[Point]]], goal: Point) -> list[str]:
    """Directions from the table's start to `goal` (empty if already there or unreachable)."""
    if goal not in table:
        return []
    steps: list[str] = []
    here = goal
    while True:
        prev = table[here][1]
        if prev is None:
            break
        delta = (here[0] - prev[0], here[1] - prev[1])
        steps.append(next(k for k, v in DIRS.items() if v == delta))
        here = prev
    return steps[::-1]


def is_frontier(world: World, point: Point) -> bool:
    x, y = point
    return any(world.inside(x + dx, y + dy) and world.tile(x + dx, y + dy) == UNKNOWN for dx, dy in DIRS.values())


def nearest_frontier(world: World, table: dict[Point, tuple[int, Optional[Point]]], skip: Iterable[Point]) -> Optional[tuple[Point, int]]:
    skipped = set(skip)
    best: Optional[tuple[int, Point]] = None
    for point, (d, _) in table.items():
        if d == 0 or point in skipped or not is_frontier(world, point):
            continue
        if best is None or (d, point) < best:
            best = (d, point)
    return None if best is None else (best[1], best[0])
