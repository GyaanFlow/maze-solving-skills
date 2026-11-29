"""Forensics desk: "what did you see?" answered from the agent's own record of every room it entered.

Each visit holds the server time, the room, its sign, its hidden sensor readings and what "look around" showed;
announcements are kept with their time. An answer is given only when the record settles it; anything else is None and
goes to the model or to you. Rooms are counted only for "when you selected Start questions", where the real maze
agreed with the record.
"""
from __future__ import annotations

import datetime
import re
from typing import Optional

INDIA = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def clock_of(ms: float) -> str:
    return datetime.datetime.fromtimestamp(ms / 1000.0, INDIA).strftime("%H:%M:%S")


def _first(visits: list, room: str) -> Optional[dict]:
    return next((v for v in visits if v["room"].lower() == room.strip().lower()), None)


def _sign_time(visit: Optional[dict]) -> Optional[int]:
    found = re.findall(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", (visit or {}).get("sign") or "")
    return int(found[-1][0]) * 60 + int(found[-1][1]) if found else None


def _seen(visits: list, room: str) -> str:
    return " ".join(str(v.get("look") or "") + " " + str(v.get("sign") or "") for v in visits if v["room"].lower() == room.strip().lower())


def answer_one(question: str, visits: list, announcements: tuple = ()) -> Optional[str]:
    q = " ".join(str(question).split())

    if re.search(r"How many different rooms had you entered when you selected Start questions", q):
        return str(len({v["room"] for v in visits})) if visits else None
    m = re.search(r"At (\d\d):(\d\d):(\d\d) there was an announcement\. What was", q)
    if m:
        asked = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])
        near = []
        for at, text in announcements:
            h, minute, second = (int(v) for v in clock_of(at).split(":"))
            near.append((abs(h * 3600 + minute * 60 + second - asked), text))
        gap, text = min(near, default=(99, ""))
        found = re.search(r"(?:password|code(?: today)?) is ([\w-]+)", text)
        return found[1] if found and gap <= 4 else None
    m = re.search(r"inlet temperature did the rack display in (.+?) show", q)
    if m:
        found = re.search(r"inlet temperature ([\d.]+)", _seen(visits, m[1]))
        return found[1] if found else None

    m = re.search(r"just before you first entered (.+?)\?", q)
    if m:
        index = next((i for i, v in enumerate(visits) if v["room"].lower() == m[1].lower()), 0)
        earlier = [v["room"] for v in visits[:index] if v["room"].lower() != m[1].lower()]
        return earlier[-1] if earlier else None
    m = re.search(r"sign in (.+?) and the sign in (.+?) each gave a time\. How many minutes", q)
    if m:
        a, b = _sign_time(_first(visits, m[1])), _sign_time(_first(visits, m[2]))
        return None if a is None or b is None else str(abs(a - b))
    m = re.search(r"seconds passed between when you first entered (.+?) and when you first entered (.+?)\?", q)
    if m:
        a, b = _first(visits, m[1]), _first(visits, m[2])
        return None if a is None or b is None else str(round(abs(b["at"] - a["at"]) / 1000.0))
    m = re.search(r"notice in (.+?) said (?:that )?someone has moved\. Who", q)
    if m:
        found = re.search(r"(\w+) has moved", _seen(visits, m[1]))
        return found[1] if found else None
    m = re.search(r"notice in (.+?) said which system has network maintenance", q)
    if m:
        found = re.search(r"maintenance on ([\w-]+)", _seen(visits, m[1]))
        return found[1] if found else None
    for pattern, clue in ((r"In (.+?), a sticker under a desk had an asset tag", r"asset tag ([\w-]+)"),
                          (r"In (.+?), a note on the wall had a guest Wi-Fi code", r"Wi-Fi code ([\w-]+)"),
                          (r"In (.+?), when was the fire extinguisher last checked", r"last checked (\d{1,2} \w+)")):
        m = re.search(pattern, q)
        if m:
            found = re.search(clue, _seen(visits, m[1]))
            return found[1] if found else None
    m = re.search(r"When you first entered (.+?)(?: \(at [\d:]+\))?, the page received a hidden CO.? reading", q)
    if m:
        value = ((_first(visits, m[1]) or {}).get("sensor") or {}).get("co2_ppm")
        return None if value is None else str(value)
    if re.search(r"which one had the highest hidden CO.? reading the first time", q):
        first: dict = {}
        for v in visits:
            first.setdefault(v["room"], (v.get("sensor") or {}).get("co2_ppm"))
        known = [(value, room) for room, value in first.items() if value is not None]
        return max(known)[1] if known else None
    if re.search(r"price of chai", q):
        chai = [(v, found[1]) for v in visits for found in [re.search(r"[Cc]hai ₹\s?(\d+)", str(v.get("sign") or ""))] if found]
        if not chai:
            return None
        asked = re.search(r"at (\d\d:\d\d:\d\d)", q)
        if "first time" in q:
            return chai[0][1]
        if "last of those times" in q:
            return chai[-1][1]
        return next((price for v, price in chai if asked and clock_of(v["at"]) == asked[1]), None)
    if re.search(r"server-rack temperature readings.+highest .*minus the lowest", q):
        readings = [value for v in visits if v.get("type") == "server" for key, value in (v.get("sensor") or {}).items()
                    if "temp" in key.lower() and isinstance(value, (int, float))]
        if len(readings) < 2:
            return None
        spread = round(max(readings) - min(readings), 2)
        return str(int(spread)) if spread == int(spread) else str(spread)
    return None


def answer(questions: list, visits: list, prompt: str = "", announcements: tuple = ()) -> list:
    """One entry per question (None where the record cannot say), using only what was seen before the cut-off."""
    cut = re.search(r"up to (\d\d:\d\d:\d\d) \(India time\)", prompt)
    known = [v for v in visits if not cut or clock_of(v["at"]) <= cut[1]]
    return [answer_one(q, known, announcements) for q in questions]


def rooms_named(questions: list, visits: list) -> list:
    """Rooms the questions mention that have not been visited: going there may unlock an answer."""
    seen = {v["room"].lower() for v in visits}
    named: list = []
    for q in questions:
        for room in re.findall(r"(?:Open Office [A-Z]\d+|Meeting Room \w+|Server Room \w+|Lab \d+|Common Room(?: \d)?|Cafeteria|Library|Storage|Atrium)", str(q)):
            if room.lower() not in seen and room not in named:
                named.append(room)
    return named
