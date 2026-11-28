"""Answer rules that belong to this maze only."""
from __future__ import annotations

import hashlib
import math
import re
from typing import Optional

from gameagent.core.answering import Task


def _js_number(n: float) -> str:
    if n == 0:
        return "0"
    if n == int(n) and abs(n) < 1e21:
        return str(int(n))
    text = repr(n)
    if "e" in text:
        mantissa, exp = text.split("e")
        e = int(exp)
        if -7 < e < 0:
            return f"{n:.{20}f}".rstrip("0")
        text = f"{mantissa}e{'+' if e > 0 else ''}{e}"
    return text


def maze_canon(value: str, kind: str, case_sensitive: bool) -> str:
    """Same rules as the maze page applies before it checks an answer in the browser."""
    value = str(value)
    if kind == "number":
        cleaned = re.sub(r"[,\s\u20b9$]", "", value)
        if value.strip() == "":
            return ""
        try:
            n = float(int(cleaned, 0)) if re.fullmatch(r"0[xXbBoO][0-9a-fA-F]+", cleaned) else float(cleaned or 0)
        except ValueError:
            return ""
        if not math.isfinite(n) or "_" in cleaned:
            return ""
        return _js_number(math.floor(n * 1e9 + 0.5) / 1e9)
    if kind == "list":
        items = [s.strip() for s in re.split(r"[,\n]", value) if s.strip()]
        return ",".join(items if case_sensitive else [s.lower() for s in items])
    text = re.sub(r"\s+", " ", value.strip())
    return text if case_sensitive else text.lower()


def client_ok(spot: dict, answer: str) -> Optional[bool]:
    """Exactly the flag the maze page sends for "checked on your computer" tasks. Never forced, never used to guess."""
    check = spot.get("client_check")
    if spot.get("kind") != "client" or not isinstance(check, dict):
        return None
    canon = maze_canon(answer, check.get("type", ""), bool(check.get("case_sensitive")))
    return hashlib.sha256((str(check.get("salt", "")) + canon).encode()).hexdigest() == check.get("sha256")


def needs_your_own_words(spot: dict) -> bool:
    """Opinion tasks that a person marks later: they are yours to write."""
    return bool(re.search(r"mark(ed)? (this )?after the exam", f"{spot.get('policy', '')} {spot.get('text', '')}", re.I))


def about_the_observatory(spot: dict) -> bool:
    return bool(re.match(r"\s*debrief", str(spot.get("title", "")), re.I)) or "(observatory)" in str(spot.get("region", "")).lower()


def questions_of(spot: dict) -> list:
    return [str(q.get("text", q) if isinstance(q, dict) else q) for q in (spot.get("questions") or [])]


def task_from_spot(spot: dict, notebook: list) -> Task:
    questions = questions_of(spot)
    return Task(title=str(spot.get("title") or ""), prompt=str(spot.get("prompt") or ""), text=str(spot.get("text") or ""),
                hints=list(spot.get("hints") or []), answer_type=str(spot.get("answer_type") or ""), questions=questions,
                notes=list(notebook) if questions or about_the_observatory(spot) else [])
