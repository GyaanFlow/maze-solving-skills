"""Food stall: estimate demand from the history, then prepare the profit-maximising quantity (standard library only).

Demand per item is log-normal in the weather, crowd, slot, weekday, events and price. Sold-out rows only say demand
was at least that much, so they are handled as censored (Tobit, by expectation-maximisation). The quantity is the
newsvendor quantile; with a kitchen-time limit, minutes go to the items that earn the most per minute.
Practice quality: 0.82 to 0.93.
"""
from __future__ import annotations

import csv
import io
import math
import re

from gameagent.core.protocol import Unavailable

NORMAL = math.sqrt(2 * math.pi)


def pdf(z: float) -> float:
    return math.exp(-z * z / 2) / NORMAL


def cdf(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def quantile(p: float) -> float:
    low, high = -6.0, 6.0
    for _ in range(60):
        middle = (low + high) / 2
        low, high = (middle, high) if cdf(middle) < p else (low, middle)
    return low


def solve(matrix: list, vector: list) -> list:
    n = len(vector)
    a, b = [row[:] for row in matrix], vector[:]
    for i in range(n):
        pivot = max(range(i, n), key=lambda r: abs(a[r][i]))
        a[i], a[pivot], b[i], b[pivot] = a[pivot], a[i], b[pivot], b[i]
        if abs(a[i][i]) < 1e-12:
            continue
        for r in range(i + 1, n):
            factor = a[r][i] / a[i][i]
            if factor:
                a[r] = [x - factor * y for x, y in zip(a[r], a[i])]
                b[r] -= factor * b[i]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        rest = b[i] - sum(a[i][c] * x[c] for c in range(i + 1, n))
        x[i] = rest / a[i][i] if abs(a[i][i]) > 1e-12 else 0.0
    return x


def rows_of(text: str) -> list:
    return list(csv.DictReader(io.StringIO(text.strip())))


def number(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


class Demand:
    """Fitted once per level from the history table."""

    def __init__(self, history: list, base_price: dict) -> None:
        self.days = sorted({r.get("day", "") for r in history})
        self.events = sorted({r.get("event", "") for r in history if r.get("event")})
        self.base_price = base_price
        self.history = history
        self.models: dict = {}
        for item in sorted({r["item"] for r in history}):
            rows = [r for r in history if r["item"] == item]
            if len(rows) >= 30:
                self.models[item] = self._fit(rows)
        if not self.models:
            raise ValueError("not enough history to estimate demand")

    def features(self, r: dict, item: str, price: float) -> list:
        crowd = math.log(max(1.0, number(r.get("attendance"), 1000))) - 7
        temp = (number(r.get("temp_c"), 30) - 30) / 10
        rain = math.log1p(max(0.0, number(r.get("rain_mm"))))
        evening = 1.0 if r.get("slot") == "evening" else 0.0
        base = self.base_price.get(item) or price or 1.0
        return ([1.0, evening, crowd, temp, rain, evening * temp, evening * rain, 1.0 if r.get("event") else 0.0, math.log(max(price, 1.0) / base)]
                + [1.0 if r.get("event") == e else 0.0 for e in self.events] + [1.0 if r.get("day") == d else 0.0 for d in self.days[1:]])

    def _fit(self, rows: list, rounds: int = 40) -> tuple:
        item = rows[0]["item"]
        x = [self.features(r, item, number(r.get("price"))) for r in rows]
        observed = [math.log(max(1.0, number(r.get("sold")))) for r in rows]
        censored = [number(r.get("sold")) >= number(r.get("prepared"), 1e18) for r in rows]
        n = len(x[0])
        events_end = 9 + len(self.events)
        penalty = [1e-6 if i == 0 else 0.4 if i < 7 else 0.5 if i == 7 else 0.1 if i == 8 else 0.8 if i < events_end else 4.0 for i in range(n)]
        gram = [[sum(row[i] * row[j] for row in x) + (penalty[i] if i == j else 0.0) for j in range(n)] for i in range(n)]
        target, sigma, weights = observed[:], 0.35, [0.0] * n
        for _ in range(rounds):
            weights = solve(gram, [sum(row[i] * t for row, t in zip(x, target)) for i in range(n)])
            total = 0.0
            for k, row in enumerate(x):
                mean = sum(a * b for a, b in zip(row, weights))
                extra = 0.0
                if censored[k]:
                    a = (observed[k] - mean) / sigma
                    hazard = pdf(a) / max(1e-6, 1 - cdf(a))
                    target[k] = mean + sigma * hazard
                    extra = sigma * sigma * max(0.0, 1 + a * hazard - hazard * hazard)
                else:
                    target[k] = observed[k]
                total += (target[k] - mean) ** 2 + extra
            sigma = min(0.5, max(0.05, math.sqrt(total / len(x))))
        return weights, sigma

    def predict(self, r: dict) -> tuple:
        """(mean of log demand, spread). A new item borrows a similar item's pattern, scaled by its own few rows."""
        item, price = r["item"], number(r.get("price"))
        if item in self.models:
            weights, sigma = self.models[item]
            return sum(a * b for a, b in zip(self.features(r, item, price), weights)), min(0.45, sigma)
        proxy = "ice_cream" if "ice_cream" in self.models else next(iter(self.models))
        weights, sigma = self.models[proxy]

        def like_proxy(row: dict) -> float:
            return sum(a * b for a, b in zip(self.features(row, proxy, self.base_price.get(proxy, 1.0)), weights))

        own = [row for row in self.history if row["item"] == item]
        shift = sum(math.log(max(1.0, number(row.get("sold")))) - like_proxy(row) for row in own) / len(own) if own else -0.3
        return like_proxy(r) + shift, min(0.45, max(0.3, sigma))


def changed_on(notes: list) -> str:
    """The date a note says demand changed for good ("On 2026-11-21, a second food court opened..."), or ""."""
    found = re.search(r"\bOn (\d{4}-\d{2}-\d{2}),", " ".join(str(n) for n in notes or []))
    return found[1] if found else ""


def rescale(history: list, since: str) -> list:
    """Bring older rows to today's level: per item, sales per visitor after `since` divided by before it."""
    def rate(rows: list) -> float:
        visitors = sum(number(r.get("attendance")) for r in rows)
        return sum(number(r.get("sold")) for r in rows) / visitors if visitors else 0.0

    factors = {}
    for item in {r["item"] for r in history}:
        rows = [r for r in history if r["item"] == item]
        before, after = rate([r for r in rows if r["date"] < since]), rate([r for r in rows if r["date"] >= since])
        factors[item] = after / before if before and after else 1.0
    out = []
    for r in history:
        if r["date"] < since:
            factor, sold_out = factors[r["item"]], number(r.get("sold")) >= number(r.get("prepared"), 1e18)
            sold = round(number(r.get("sold")) * factor)
            prepared = sold if sold_out else max(sold + 1, round(number(r.get("prepared"), sold + 1) * factor))
            r = {**r, "sold": str(sold), "prepared": str(prepared)}
        out.append(r)
    return out


def adjusted(plan: list, feedback: dict, capacity=None) -> list:
    """Nudge each item by what the check says: lost sales mean too few, waste means too many."""
    factors = {}
    for item, row in (feedback.get("by_item") or {}).items():
        ratio = (number(row.get("lost_sales_margin")) + 50) / (number(row.get("waste_cost")) + 50)
        factor = 1.15 if ratio > 3 else 1.08 if ratio > 1.6 else 0.87 if ratio < 0.33 else 0.94 if ratio < 0.65 else 1.0
        factors[item] = min(1.0, factor) if capacity else factor
    return [{**p, "quantity": max(0, round(p["quantity"] * factors.get(p["item"], 1.0)))} for p in plan]


def make_plan(files: dict, capacity=None, since: str = "") -> list:
    history, upcoming = rows_of(files["history_csv"]), rows_of(files["upcoming_csv"])
    if since:
        history = rescale(history, since)
    items = {r["item"]: r for r in rows_of(files["items_csv"])}
    demand = Demand(history, {name: number(r.get("price")) for name, r in items.items()})
    wanted = []
    for r in upcoming:
        info = items[r["item"]]
        mean, spread = demand.predict(r)
        wanted.append({"row": r, "mean": mean, "spread": spread, "price": number(r.get("price")), "cost": number(info.get("unit_cost")),
                       "left": number(info.get("leftover_value")), "minutes": number(info.get("prep_minutes")), "q": 0})
    if capacity:
        slots: dict = {}
        for w in wanted:
            slots.setdefault((w["row"]["date"], w["row"]["slot"]), []).append(w)
        for group in slots.values():
            used = 0.0
            while True:
                best = None
                for w in group:
                    sells = 1 - cdf((math.log(w["q"] + 0.5) - w["mean"]) / w["spread"])
                    gain = sells * (w["price"] - w["left"]) - (w["cost"] - w["left"])
                    if gain > 0 and used + w["minutes"] <= number(capacity) and w["q"] < 5000:
                        rate = gain / max(w["minutes"], 1e-6)
                        if best is None or rate > best[0]:
                            best = (rate, w)
                if best is None:
                    break
                best[1]["q"] += 1
                used += best[1]["minutes"]
    else:
        for w in wanted:
            margin = w["price"] - w["left"]
            ratio = max(0.02, min(0.97, (w["price"] - w["cost"]) / margin)) if margin > 0 else 0.02
            w["q"] = max(0, min(5000, round(math.exp(w["mean"] + w["spread"] * quantile(ratio)))))
    return [{"date": w["row"]["date"], "slot": w["row"]["slot"], "item": w["row"]["item"], "quantity": int(w["q"])} for w in wanted]


def play_level(client) -> dict:
    state = client.call("task")
    task = state.get("task")
    if not task or not state.get("files"):
        return {"level": state.get("level"), "gained": None, "note": "no food stall task is open"}
    plan = make_plan(state["files"], task.get("capacity"), changed_on(task.get("notes")))
    if (state.get("checks") or {}).get("next_cost") == 0:  # the first check of a level is free: use it
        try:
            plan = adjusted(plan, client.call("check", {"plan": plan}).get("feedback") or {}, task.get("capacity"))
        except Unavailable:
            pass
    result = client.call("submit", {"plan": plan})
    if result.get("passed") is False:  # below the pass mark the level repeats; skipping reaches the next, which pays more
        try:
            client.call("skip")
        except Unavailable:
            pass
    return {"level": state.get("level"), "gained": result.get("gained"), "quality": result.get("quality"), "note": str(result.get("message", ""))}
