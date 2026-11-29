"""Everything the maze has told us so far (fog of war included), rebuilt from its messages."""
from __future__ import annotations

import base64
import datetime
import json
import math
import re
import urllib.parse
from typing import Any, Optional

UNKNOWN, FLOOR, WALL, DOOR, KEYDOOR, COOPDOOR, PAD = range(7)
DIRS = {"n": (0, -1), "s": (0, 1), "w": (-1, 0), "e": (1, 0)}


def to_ms(value: Any) -> float:
    """A server time as milliseconds, whether it arrives as a number, a numeric string or an ISO date. 0 if unusable."""
    if isinstance(value, bool) or value is None:
        return 0.0
    try:
        number = float(value)
        return number if math.isfinite(number) else 0.0
    except (TypeError, ValueError):
        pass
    try:
        moment = datetime.datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    return moment.timestamp() * 1000.0


def decode_blob(blob: str) -> Any:
    """The observatory sends readings as base64 of URL-encoded JSON (the page shows them in several places)."""
    return json.loads(urllib.parse.unquote(base64.b64decode(blob).decode("latin-1")))


class World:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.ready = False
        self.w = self.h = 0
        self.sight, self.step_ms = 5, 180.0
        self.forensics = False
        self.grid = bytearray()
        self.objs: dict[tuple[int, int], dict] = {}
        self.doors: dict[tuple[int, int], dict] = {}
        self.regions: dict[Any, dict] = {}
        self.notes: dict[int, dict] = {}
        self.me = (0, 0)
        self.handle = ""
        self.inventory: dict[str, int] = {}
        self.region: Optional[dict] = None
        self.here: Optional[dict] = None
        self.ledger: list[dict] = []
        self.total = 0.0
        self.ends_at: Optional[float] = None
        self.offset_ms = 0.0
        self.blocked_until = 0.0
        self.jumps = 0  # times the maze moved us (revolving door, lift)
        self.notebook: list[str] = getattr(self, "notebook", [])  # observations survive reconnects
        self.visits: list[dict] = getattr(self, "visits", [])  # every room entered, in order
        self.messages: list[str] = getattr(self, "messages", [])
        self.announcements: list = getattr(self, "announcements", [])  # (server time, text): forensics asks by time

    # ------------------------------------------------------------------ helpers
    def inside(self, x: int, y: int) -> bool:
        return 0 <= x < self.w and 0 <= y < self.h

    def tile(self, x: int, y: int) -> int:
        return self.grid[y * self.w + x] if self.inside(x, y) else WALL

    def note_observation(self, text: str) -> None:
        text = " ".join(str(text).split())
        if text and text not in self.notebook:
            self.notebook.append(text[:600])
            del self.notebook[:-400]

    def remaining_seconds(self, now_ms: float) -> Optional[float]:
        if self.ends_at is None:
            return None
        return (self.ends_at - (now_ms + self.offset_ms)) / 1000.0

    def can_open(self, door: dict) -> bool:
        """The bag holds "key:archive"; the door says id "archive", name "Archive (locked)"."""
        door_id, name = str(door.get("id", "")).lower(), str(door.get("name", "")).lower()
        for item, count in self.inventory.items():
            if str(item).startswith("key:") and count and count > 0:
                wanted = str(item)[4:].lower()
                if wanted and (wanted == door_id or wanted == name or re.search(rf"\b{re.escape(wanted)}\b", name)):
                    return True
        return False

    def _region_squares(self, wanted) -> set:
        squares: set = set()
        for region in self.regions.values():
            try:
                x0, y0, w, h = int(region["x"]), int(region["y"]), int(region["w"]), int(region["h"])
            except (KeyError, TypeError, ValueError):
                continue
            cells = {(x, y) for x in range(x0, x0 + w) for y in range(y0, y0 + h)}
            if wanted(str(region.get("name", "")).strip().lower(), cells):
                squares |= cells
        return squares

    def one_way_squares(self) -> set:
        """Squares of rooms that shut behind you (the observatory): entering the room is final, not only its console."""
        consoles = {p for p, o in self.objs.items() if o.get("type") == "observe"}
        return consoles | self._region_squares(lambda name, cells: name == "observatory" or bool(cells & consoles))

    def debrief_squares(self) -> set:
        return self._region_squares(lambda name, cells: "(observatory)" in name)

    def saw_readings(self) -> bool:
        return any(note.startswith("Observatory") for note in self.notebook)

    # ------------------------------------------------------------------ messages
    def apply(self, m: dict, now_ms: float) -> None:
        handler = getattr(self, f"_on_{m.get('t')}", None)
        if handler:
            handler(m, now_ms)

    def _on_init(self, m: dict, now_ms: float) -> None:
        notebook, messages, visits, announcements = self.notebook, self.messages, self.visits, self.announcements
        self.reset()
        self.notebook, self.messages, self.visits, self.announcements = notebook, messages, visits, announcements
        world = m.get("world") or {}
        self.w, self.h = int(world.get("w", 0)), int(world.get("h", 0))
        self.sight = int(world.get("sight", 5))
        self.step_ms = float(world.get("step_ms", 180) or 180)
        self.forensics = bool(world.get("forensics"))
        raw = m.get("map") or ""
        self.grid = bytearray(self.w * self.h)
        for i, ch in enumerate(raw[: len(self.grid)]):
            self.grid[i] = max(0, min(255, ord(ch) - 48))
        self._add_things(m)
        for r in m.get("regions") or []:
            self.regions[r.get("id")] = r
        me = m.get("me") or {}
        self.me = (int(me.get("x", 0)), int(me.get("y", 0)))
        self.handle = str(me.get("handle", ""))
        self.inventory = dict(me.get("inventory") or {})
        self._set_clock(m.get("clock"))
        self.here = m.get("here")
        self.ledger = list(m.get("ledger") or [])
        self.total = float(m.get("total") or 0)
        self._set_region(m.get("region"))
        start = self.region or {}
        if start.get("name") and start["name"] != "corridor" and not self.visits:  # the room you start in counts too
            self.visits.append({"at": now_ms + self.offset_ms, "room": str(start["name"]), "type": start.get("type"), "sign": None,
                                "sensor": None, "look": None})
        self.ready = True

    def _add_things(self, m: dict) -> None:
        for o in m.get("objs") or []:
            key = (int(o["x"]), int(o["y"]))
            self.objs[key] = {**self.objs.get(key, {}), **o}
        for d in m.get("doors") or []:
            self.doors[(int(d["x"]), int(d["y"]))] = d
        for n in m.get("notes") or []:
            if "id" in n:
                self.notes[n["id"]] = n

    def _on_tiles(self, m: dict, now_ms: float) -> None:
        flat = m.get("tiles") or []
        for i in range(0, len(flat) - 1, 2):
            index, code = int(flat[i]), int(flat[i + 1])
            if 0 <= index < len(self.grid):
                self.grid[index] = max(0, min(255, code))
        self._add_things(m)
        for r in m.get("regions") or []:
            self.regions[r.get("id")] = r

    def _on_me(self, m: dict, now_ms: float) -> None:
        if m.get("jump"):
            self.jumps += 1
        self.me = (int(m.get("x", self.me[0])), int(m.get("y", self.me[1])))

    def _on_here(self, m: dict, now_ms: float) -> None:
        self.here = m.get("spot")
        if isinstance(self.here, dict) and self.here.get("type") == "observe":
            self.record_readings(self.here)

    def record_readings(self, spot: dict) -> None:
        if spot.get("display"):
            self.note_observation(f"Observatory screen: {spot['display']}")
        for field, label in (("skin", "hidden maintenance text"), ("trace", "console trace"), ("stream", "live readings")):
            blob = spot.get(field)
            if blob:
                try:
                    self.note_observation(f"Observatory {label}: {json.dumps(decode_blob(blob), ensure_ascii=False)}")
                except (ValueError, UnicodeError):
                    self.note_observation(f"Observatory {label} (not decoded): {str(blob)[:200]}")

    def _set_region(self, region: Any) -> None:
        self.region = region if isinstance(region, dict) else None

    def _on_region(self, m: dict, now_ms: float) -> None:
        self._set_region(m.get("region"))
        name = (self.region or {}).get("name", "corridor")
        if self.region and name != "corridor" and (not self.visits or self.visits[-1]["room"] != name):
            self.visits.append({"at": now_ms + self.offset_ms, "room": str(name), "type": self.region.get("type"), "sign": m.get("sign"),
                                "sensor": m.get("sensor") if isinstance(m.get("sensor"), dict) else None, "look": None})
            del self.visits[:-2000]
        if m.get("sign"):
            self.note_observation(f"Sign in {name}: {m['sign']}")
        for key in ("sensor", "reading"):
            if m.get(key):
                self.note_observation(f"Sensor in {name}: {m[key]}")

    def _on_ledger(self, m: dict, now_ms: float) -> None:
        self.ledger = list(m.get("ledger") or [])
        self.total = float(m.get("total") or 0)

    def _set_clock(self, clock: Any) -> None:
        if isinstance(clock, dict) and to_ms(clock.get("ends_at")):
            self.ends_at = to_ms(clock["ends_at"])

    def _on_time(self, m: dict, now_ms: float) -> None:
        sent, server = m.get("c"), m.get("s")
        if sent is not None and server is not None:
            self.offset_ms = float(server) - (float(sent) + (now_ms - float(sent)) / 2)

    def _on_text(self, m: dict, now_ms: float) -> None:
        text = str(m.get("text") or "")
        if text:
            self.messages.append(text)
            del self.messages[:-100]
            if "announcement" in text.lower():
                self.announcements.append((now_ms + self.offset_ms, text))
                del self.announcements[:-500]
        self._set_clock(m.get("clock"))
        if to_ms(m.get("until")):
            self.blocked_until = to_ms(m["until"])
        if m.get("trap") and text:
            self.note_observation(f"Trap at {self.me}: {text}")

    def _on_board(self, m: dict, now_ms: float) -> None:
        self._set_clock(m.get("clock"))

    def _on_trade(self, m: dict, now_ms: float) -> None:
        if m.get("inventory") is not None:
            self.inventory = dict(m["inventory"])

    def _on_note(self, m: dict, now_ms: float) -> None:
        note = m.get("note") or {}
        if "id" in note:
            self.notes[note["id"]] = note
