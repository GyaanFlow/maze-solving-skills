"""Lab players, the desk, the room record and how the agent uses them. No network: the labs are faked."""
import datetime
import json
import math
import random
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path

from gameagent.core.answering import Solver, Task
from gameagent.core.clock import VirtualClock
from gameagent.core.desk import Desk, DeskModel
from gameagent.core.llm import make_model
from gameagent.core.protocol import Unavailable
from games.T32026.ROE.maze import forensics
from games.T32026.ROE.maze.labs import forecast, incident, stream_rules
from games.T32026.ROE.maze.labs.bugs import BugsDesk
from games.T32026.ROE.maze.labs.client import LabClient, lab_from_link
from games.T32026.ROE.maze.labs.manager import LabManager
from games.T32026.ROE.maze.labs.stream import StreamRun
from tests.test_t32026_roe_maze import SafetyMixin, build

ORIGIN = "https://tds-network-games.sanand.workers.dev"


class Links(unittest.TestCase):
    def test_only_lab_pages_on_the_mazes_own_address(self):
        self.assertEqual(lab_from_link(ORIGIN, "/maze/lab/stream.html#ticket=abc&return=x"), ("stream", "abc"))
        self.assertEqual(lab_from_link(ORIGIN, f"{ORIGIN}/maze/lab/incident.html", "given"), ("incident", "given"))
        for url in ("https://evil.example/maze/lab/bugs.html#ticket=a", "http://tds-network-games.sanand.workers.dev/maze/lab/bugs.html#ticket=a",
                    f"{ORIGIN}.evil.example/maze/lab/bugs.html#ticket=a", f"{ORIGIN}/maze/ext/#ticket=a", f"{ORIGIN}/maze/lab/../api.html#ticket=a",
                    f"{ORIGIN}/maze/lab/bugs.html", "https://[bad", ""):
            self.assertIsNone(lab_from_link(ORIGIN, url), url)
        with self.assertRaises(ValueError):
            LabClient(ORIGIN, "../auth", "t")

    def test_requests_are_paced_and_go_to_the_lab_with_the_ticket(self):
        clock, seen = VirtualClock(), []
        client = LabClient(ORIGIN, "bugs", "T", lambda url, body, token, timeout: seen.append((url, body, token, clock.now_ms())) or {}, clock, 0.6)
        client.call("task")
        client.call("check", {"tests": []})
        self.assertEqual(seen[0][:3], (f"{ORIGIN}/maze/api/lab/bugs/task", {}, "T"))
        self.assertGreaterEqual(seen[1][3] - seen[0][3], 599)


def services(**changes):
    row = {"coupon_service_retries_per_s": 2, "db_cpu_pct": 55, "search_p95_ms": 200, "payflow_upi_success_pct": 93.5,
           "cardnest_card_success_pct": 93.5, "walletx_success_pct": 93.5}
    for city in ("mumbai", "delhi", "bengaluru", "chennai"):
        row[f"cdn_{city}_p95_ms"], row[f"inventory_lag_{city}_min"] = 200, 2
    return [row, row, {**row, **changes}]


def traces(*errors):
    return [{"error": e} for e in errors]


class Incidents(unittest.TestCase):
    COUPON = "COUPON_VALIDATE 500 → retried 3 times → PAYMENT_ABORTED (lock wait timeout on table coupons)"
    CRASH = "CHECKOUT_CRASH NullPointerException in CartSummaryView (android 5.4)"

    def test_the_incidents_seen_in_practice(self):
        d = incident.diagnose
        self.assertEqual(d(services(inventory_lag_chennai_min=25), traces("OUT_OF_STOCK item", "UPI_PIN_INCORRECT")), ["inventory:Chennai"])
        self.assertEqual(d(services(coupon_service_retries_per_s=69, db_cpu_pct=97, payflow_upi_success_pct=79.5, cardnest_card_success_pct=79.7,
                                    walletx_success_pct=79.1), traces(*[self.COUPON] * 6)), ["coupon_retry"])
        self.assertEqual(d(services(cdn_mumbai_p95_ms=4680), traces("ASSET_TIMEOUT menu.js from edge-mum")), ["cdn:Mumbai"])
        self.assertEqual(d(services(coupon_service_retries_per_s=66, db_cpu_pct=94, cardnest_card_success_pct=27.9),
                           traces(*[self.COUPON] * 5, "GATEWAY_TIMEOUT provider=CardNest after 20 s")), ["coupon_retry", "gateway:card"])
        self.assertEqual(sorted(d(services(coupon_service_retries_per_s=66, payflow_upi_success_pct=28), traces(self.CRASH, self.CRASH, self.COUPON))),
                         ["app_bug:android", "coupon_retry", "gateway:upi"])
        self.assertEqual(d(services(db_cpu_pct=96), traces("x")), ["db_capacity"])
        self.assertEqual(d(services(db_cpu_pct=96, search_p95_ms=2400), traces("x")), ["search_slow"])
        self.assertEqual(d(services(), traces("UPI_PIN_INCORRECT", "CARD_DECLINED")), [])
        self.assertEqual(d([], []), [])

    def test_a_level_is_submitted_only_with_a_clear_signal(self):
        sent = []

        def client(rows):
            def call(action, body=None):
                sent.append((action, body))
                if action == "task":
                    return {"level": 2, "task": {"causes": [{"id": "cdn:Delhi"}, {"id": "coupon_retry"}], "max_interventions": 3,
                                                 "interventions": [{"id": "purge_cdn:Delhi"}, {"id": "flag_off:coupons"}]}}
                if action == "investigate":
                    return {"result": {"rows": rows} if body["package"] == "services" else {"traces": []}}
                return {"gained": 5, "quality": 1}

            return type("C", (), {"call": staticmethod(call)})()

        self.assertIsNone(incident.play_level(client(services()))["gained"])
        self.assertNotIn("submit", [a for a, _ in sent])
        self.assertEqual(incident.play_level(client(services(cdn_delhi_p95_ms=3000)))["gained"], 5)
        self.assertEqual(sent[-1], ("submit", {"causes": ["cdn:Delhi"], "interventions": ["purge_cdn:Delhi"]}))


def stall_files(seed=1, sold_out=False, new_item=False, capacity_items=False):
    rng = random.Random(seed)
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    items = {"momos": (80, 45, 0, 2), "ice_cream": (70, 28, 18, 0.5), "popcorn": (60, 12, 9, 0.5)}
    if new_item:
        items["kulfi"] = (60, 20, 10, 1)
    base = {"momos": 60, "ice_cream": 50, "popcorn": 35, "kulfi": 30}

    def demand(item, temp, attendance, evening):
        heat = 1 + 0.04 * (temp - 30) if item in ("ice_cream", "kulfi") else 1.0
        return base[item] * heat * (attendance / 1200) * (1.3 if evening else 1.0) * math.exp(rng.gauss(0, 0.2))

    history = ["date,day,slot,temp_c,rain_mm,attendance,event,item,price,prepared,sold"]
    upcoming = ["date,day,slot,temp_c,rain_mm,attendance,event,item,price"]
    truth = {}
    for d in range(35):
        temp, attendance, past = rng.randint(24, 38), rng.randint(800, 1600), d < 28
        for slot in ("lunch", "evening"):
            for item, (price, *_rest) in items.items():
                real = demand(item, temp, attendance, slot == "evening")
                row = f"d{d:02d},{days[d % 7]},{slot},{temp},0,{attendance},,{item},{price}"
                if past:
                    if item == "kulfi" and d < 24:
                        continue
                    prepared = round(base[item] * (0.8 if sold_out else 3.0))
                    history.append(f"{row},{prepared},{min(prepared, round(real))}")
                else:
                    upcoming.append(row)
                    truth[(f"d{d:02d}", slot, item)] = real
    table = ["item,label,price,unit_cost,leftover_value,prep_minutes"] + [f"{k},{k},{v[0]},{v[1]},{v[2]},{v[3]}" for k, v in items.items()]
    return {"history_csv": "\n".join(history), "upcoming_csv": "\n".join(upcoming), "items_csv": "\n".join(table)}, truth, items


def profit(plan, truth, items):
    total = 0.0
    for p in plan:
        price, cost, left, _ = items[p["item"]]
        sold = min(p["quantity"], truth[(p["date"], p["slot"], p["item"])])
        total += sold * price + (p["quantity"] - sold) * left - p["quantity"] * cost
    return total


class FoodStall(unittest.TestCase):
    def check(self, minimum, **kwargs):
        files, truth, items = stall_files(**kwargs)
        plan = forecast.make_plan(files)
        self.assertEqual(len(plan), len(truth))
        average = {name: sum(v for k, v in truth.items() if k[2] == name) / 14 for name in items}
        naive = profit([{**p, "quantity": round(average[p["item"]])} for p in plan], truth, items)
        perfect = profit([{**p, "quantity": round(truth[(p["date"], p["slot"], p["item"])])} for p in plan], truth, items)
        self.assertGreater(profit(plan, truth, items), minimum * perfect, (profit(plan, truth, items), naive, perfect))

    def test_plenty_prepared(self):
        self.check(0.80, seed=1)
        self.check(0.80, seed=2)

    def test_sold_out_history_and_a_new_item(self):
        self.check(0.65, seed=3, sold_out=True)
        self.check(0.70, seed=4, new_item=True)

    def test_kitchen_minutes_are_respected(self):
        files, _, items = stall_files(5)
        plan = forecast.make_plan(files, capacity=60)
        used = {}
        for p in plan:
            used[(p["date"], p["slot"])] = used.get((p["date"], p["slot"]), 0) + p["quantity"] * items[p["item"]][3]
        self.assertTrue(all(v <= 60 for v in used.values()), used)
        self.assertGreater(min(used.values()), 55)

    def test_empty_history_is_refused(self):
        with self.assertRaises(ValueError):
            forecast.make_plan({"history_csv": "item\n", "upcoming_csv": "item\n", "items_csv": "item,price\n"})


NOTICES = [
    {"effective_from": 1, "notice": 'Welcome. Reply to every message that has an "id".'},
    {"effective_from": 20, "notice": 'Purchases now have an "items" list instead of price and quantity.'},
    {"effective_from": 52, "notice": "Rates: 1 INR cent = 1 paise, 1 USD cent = 84 paise, 1 EUR cent = 90 paise. Convert after the coupon."},
    {"effective_from": 88, "notice": "Codes: MAZE20 = 20% off, SAVE10 = 10% off, WELCOME5 = 5% off. An unknown code gives no discount."},
    {"effective_from": 287, "notice": 'Items now have a "category". Merch lines get 18% tax: line total × 118 / 100, before the coupon.'},
    {"effective_from": 425, "notice": "Loyalty points: one point for every full ₹50 of the final total (total in paise ÷ 5000, rounded down)."},
]


class StreamRules(unittest.TestCase):
    def reply(self, seq, body, state=None):
        return stream_rules.handle(seq, body, [n for n in NOTICES if n["effective_from"] <= seq + 15], state if state is not None else {})

    def test_every_change_seen_in_practice(self):
        self.assertEqual(self.reply(2, {"id": "a", "price": 70600, "quantity": 5}), {"id": "a", "total": 353000})
        self.assertEqual(self.reply(90, {"id": "b", "price": 333, "quantity": 1, "coupon": "WELCOME5"})["total"], 316)
        self.assertEqual(self.reply(90, {"id": "c", "price": 333, "quantity": 1, "coupon": "NOPE"})["total"], 333)
        self.assertEqual(self.reply(290, {"id": "d", "currency": "USD", "coupon": "SAVE10", "items": [
            {"unit_price": 105, "qty": 1, "category": "merch"}, {"unit_price": 100, "qty": 2, "category": "food"}]})["total"], 24487)
        v2 = {"v": 2, "order": {"ref": "z", "lines": [{"sku": "s", "price_cents": 100, "count": 3}]}, "coupon": "SAVE10"}
        self.assertEqual(self.reply(200, v2), {"id": "z", "total": 270})
        self.assertEqual(self.reply(430, {"id": "p", "price": 12000, "quantity": 1}), {"id": "p", "total": 12000, "points": 2})
        self.assertIsNone(self.reply(5, {"notice": "x"}))
        self.assertIsNone(self.reply(5, {"snapshot": {}}))

    def test_refunds_cancellations_and_repeats(self):
        state = {}
        self.reply(2, {"id": "o", "price": 1000, "quantity": 1}, state)
        refund = {"type": "refund", "id": "r1", "order_id": "o", "amount": 400}
        first = self.reply(130, refund, state)
        self.assertEqual(first, {"id": "r1", "order_id": "o", "refunded": 400, "remaining": 600})
        self.assertEqual(self.reply(131, refund, state), first)  # the same message twice is applied once
        self.assertEqual(self.reply(132, {**refund, "id": "r2", "amount": 700}, state), {"id": "r2", "error": "REFUND_TOO_LARGE"})
        self.assertEqual(self.reply(133, {**refund, "id": "r3", "order_id": "?"}, state), {"id": "r3", "error": "UNKNOWN_ORDER"})
        self.assertEqual(self.reply(360, {"type": "cancel", "id": "c1", "order_id": "o"}, state),
                         {"id": "c1", "order_id": "o", "status": "cancelled", "refund": 600})
        self.assertEqual(self.reply(361, {"type": "cancel", "id": "c2", "order_id": "o"}, state)["error"], "ORDER_CANCELLED")
        self.assertEqual(self.reply(362, {**refund, "id": "r4", "amount": 1}, state)["error"], "ORDER_CANCELLED")

    def test_anything_new_is_reported_not_guessed(self):
        for body in ({"id": "x", "price": 1, "quantity": 1, "tip": 5}, {"type": "exchange", "id": "x"}, {"id": "x", "price": 1, "quantity": 1, "currency": "GBP"},
                     {"id": "x", "items": [{"unit_price": 1, "qty": 1, "gift": True}]}):
            with self.assertRaises(stream_rules.Unknown, msg=body):
                self.reply(500, body)


class FakeStream:
    """Twelve messages; number 8 has a field the shipped rules do not know."""

    def __init__(self, on_unknown):
        self.messages = [{"seq": 1, "body": NOTICES[0]}] + [{"seq": i, "body": {"id": f"m{i}", "price": 100, "quantity": i}} for i in range(2, 13)]
        self.messages[7]["body"] = {"id": "m8", "price": 100, "quantity": 8, "tip": 7}
        self.on_unknown, self.replies, self.started, self.syncs = on_unknown, {}, 0, 0
        self.min_interval = 0.0
        self.clock = VirtualClock()

    def call(self, action, body=None, timeout=0):
        if action == "task":
            return {"sandbox": {"messages": [NOTICES[0], {"id": "s", "price": 5, "quantity": 2}], "expected": [None, {"id": "s", "total": 10}]}}
        if action == "start":
            self.started += 1
            return {}
        self.syncs += 1
        if self.syncs == 3:
            raise Unavailable("HTTP 503")
        for r in body["responses"]:
            self.replies[r["seq"]] = r["reply"]
        new = [m for m in self.messages if m["seq"] > body["after"]][:3]
        if self.syncs == 6:
            self.on_unknown()
        return {"messages": new, "results": [{"seq": r["seq"], "ok": True} for r in body["responses"]],
                "score": {"earned": len(self.replies), "correct": len(self.replies)}, "finished": self.syncs >= 10}


class StreamRunner(unittest.TestCase):
    def test_runs_reloads_your_edit_and_answers_what_was_waiting(self):
        with tempfile.TemporaryDirectory() as tmp:
            said = []
            run = None

            def edit_rules():
                text = run.path.read_text(encoding="utf-8")
                text = text.replace('{"type", "id", "price", "quantity", "items", "currency", "coupon", "category"}',
                                    '{"type", "id", "price", "quantity", "items", "currency", "coupon", "category", "tip"}')
                run.path.write_text(text + "\n# edited\n", encoding="utf-8")

            lab = FakeStream(edit_rules)
            run = StreamRun(lab, Desk(tmp), said.append, interval=0.01)
            self.assertEqual(run.check_sandbox(), (1, 1))
            score = run.run(threading.Event())
            self.assertEqual(lab.started, 1)
            self.assertEqual(lab.replies[8], {"id": "m8", "total": 800}, said)
            self.assertEqual(sorted(lab.replies), list(range(2, 13)))
            self.assertEqual(score["earned"], 11)
            self.assertTrue(any("NEEDS A RULE at message 8" in line for line in said), said)
            self.assertIn("applies from 1", (Path(tmp) / "stream-notices.txt").read_text(encoding="utf-8"))

    def test_a_broken_edit_keeps_the_last_good_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            said = []
            run = StreamRun(FakeStream(lambda: None), Desk(tmp), said.append)
            run.path.write_text("def handle(:\n", encoding="utf-8")
            self.assertFalse(run.reload())
            self.assertEqual(run.answer(2, {"id": "a", "price": 2, "quantity": 3}), {"id": "a", "total": 6})
            self.assertIn("does not load", said[-1])


class BugBounty(unittest.TestCase):
    TASK = {"max_tests": 3, "examples": [{"input": {"n": 2}, "expected": 4}], "rules": ["double it"]}

    def desk_for(self, tmp, sent):
        def call(action, body=None):
            sent.append((action, body))
            if action == "task":
                return {"level": 1, "task": self.TASK, "checks": {"next_cost": 0}}
            return {"quality": 1, "feedback": {"message": "caught all"}, "message": "submitted"}

        return BugsDesk(type("C", (), {"call": staticmethod(call)})(), Desk(tmp))

    def test_expected_values_come_from_a_checked_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            sent = []
            bugs = self.desk_for(tmp, sent)
            self.assertIn("bugs-task.json", bugs.task())
            self.assertIn("cannot be read", bugs.run(False))
            (Path(tmp) / "bugs-tests.json").write_text(json.dumps([{"input": {"n": 0}}, {"input": {"n": 7}, "expected": 99}]), encoding="utf-8")
            self.assertIn("give 'expected'", bugs.run(False))
            (Path(tmp) / "bugs-reference.py").write_text("def expected(case):\n    return case['n'] * 3\n", encoding="utf-8")
            self.assertIn("disagrees with a worked example", bugs.run(True))
            self.assertNotIn("submit", [a for a, _ in sent])
            (Path(tmp) / "bugs-reference.py").write_text("def expected(case):\n    return case['n'] * 2\n", encoding="utf-8")
            self.assertIn("quality 1", bugs.run(False))
            self.assertEqual(sent[-1], ("check", {"tests": [{"input": {"n": 0}, "expected": 0}, {"input": {"n": 7}, "expected": 14}]}))
            self.assertIn("submitted", bugs.run(True))
            self.assertTrue((Path(tmp) / "level1-bugs-tests.json").exists())
            (Path(tmp) / "bugs-tests.json").write_text(json.dumps([{"input": {"n": i}, "expected": i} for i in range(4)]), encoding="utf-8")
            self.assertIn("at most 3", bugs.run(False))


class Manager(unittest.TestCase):
    def test_automatic_labs_stop_when_a_level_pays_too_little(self):
        gains = iter([5, 3, 0.2, 9])

        def request(url, body, token, timeout):
            action = url.rsplit("/", 1)[1]
            if action == "task":
                return {"level": 1, "task": {"causes": [{"id": "cdn:Delhi"}], "interventions": [{"id": "purge_cdn:Delhi"}]}}
            if action == "investigate":
                return {"result": {"rows": services(cdn_delhi_p95_ms=3000), "traces": []}}
            return {"gained": next(gains)}

        with tempfile.TemporaryDirectory() as tmp:
            said = []
            labs = LabManager(ORIGIN, Desk(tmp), said.append, request, VirtualClock(), background=False)
            self.assertIn("automatically", labs.attach("/maze/lab/incident.html#ticket=t"))
            self.assertAlmostEqual(labs.gained["incident"], 8.2)
            self.assertIn("incident", labs.summary())
            self.assertIn("no built-in player", labs.attach("/maze/lab/newgame.html#ticket=t"))
            self.assertIn("ONE attempt", labs.attach("/maze/lab/stream.html#ticket=t"))
            self.assertIsNone(labs.attach("https://elsewhere.example/maze/lab/stream.html#ticket=t"))
            self.assertIn("Walk to", labs.command("bugs", "check"))

    def test_a_failing_lab_is_reported_not_raised(self):
        def request(url, body, token, timeout):
            raise Unavailable("HTTP 500")

        with tempfile.TemporaryDirectory() as tmp:
            said = []
            LabManager(ORIGIN, Desk(tmp), said.append, request, VirtualClock(), background=False).attach("/maze/lab/forecast.html#ticket=t")
            self.assertIn("stopped", said[-1])


def at(clock_text):
    moment = datetime.datetime.fromisoformat(f"2026-11-28T{clock_text}+05:30")
    return moment.timestamp() * 1000


def visit(room, clock_text, sign=None, co2=None, look=None, kind="office", **sensor):
    return {"room": room, "at": at(clock_text), "sign": sign, "sensor": {**({"co2_ppm": co2} if co2 else {}), **sensor}, "look": look, "type": kind}


class RoomRecord(unittest.TestCase):
    VISITS = [
        visit("Atrium", "20:16:00", co2=500),
        visit("Open Office A7", "20:17:00", "A notice says: Suresh has moved to Lab 2.", 600, "A note on the wall: guest Wi-Fi code quartz-25."),
        visit("Cafeteria", "20:25:07", "The price board says: Chai ₹25.", 501, kind="cafeteria"),
        visit("Open Office C6", "20:26:00", "A notice says: Network maintenance on search at 10:05.", 984, "tag: last checked 18 Nov."),
        visit("Open Office A3", "20:28:00", "A notice says: Network maintenance on chat at 14:35.", 418, "A sticker under a desk: asset tag AT-8195."),
        visit("Server Room S1", "20:29:00", co2=410, kind="server", rack_temp_c=24),
        visit("Server Room S2", "20:31:00", co2=410, kind="server", rack_temp_c=31.5),
        visit("Cafeteria", "20:50:00", "The price board says: Chai ₹30.", 700, kind="cafeteria"),
    ]

    def test_the_questions_seen_in_practice(self):
        cases = {
            "Which room did you enter just before you first entered Cafeteria?": "Open Office A7",
            "The sign in Open Office C6 and the sign in Open Office A3 each gave a time. How many minutes after the earlier time is the later one?": "270",
            "How many seconds passed between when you first entered Open Office A7 and when you first entered Cafeteria? (within 3 seconds is fine)": "487",
            "A notice in Open Office A7 said someone has moved. Who?": "Suresh",
            "A notice in Open Office C6 said which system has network maintenance?": "search",
            "In Open Office A3, a sticker under a desk had an asset tag. What was it?": "AT-8195",
            "In Open Office A7, a note on the wall had a guest Wi-Fi code. What was it?": "quartz-25",
            "In Open Office C6, when was the fire extinguisher last checked? (for example 4 Nov)": "18 Nov",
            "When you first entered Open Office A3 (at 20:28:00), the page received a hidden CO₂ reading for the room. What was it, in ppm?": "418",
            "Of the rooms you entered, which one had the highest hidden CO₂ reading the first time you entered it?": "Open Office C6",
            "What was the price of chai on the board in Cafeteria, in ₹? (the first time you entered it, at 20:25:07)": "25",
            "You entered a cafeteria or common room 7 times. What was the price of chai the last of those times, in ₹?": "30",
            "You saw 5 server-rack temperature readings as you walked. What is the highest reading minus the lowest, in °C?": "7.5",
        }
        for question, expected in cases.items():
            self.assertEqual(forensics.answer_one(question, self.VISITS), expected, question)

    def test_only_what_was_seen_before_the_cut_off_and_no_guessing(self):
        question = "You entered a cafeteria or common room 7 times. What was the price of chai the last of those times, in ₹?"
        self.assertEqual(forensics.answer([question], self.VISITS, "Answer about what you saw up to 20:30:00 (India time).")[0], "25")
        for question in ("How many different rooms had you entered when you opened this desk?", "What colour was the door?",
                         "In Lab 9, a note on the wall had a guest Wi-Fi code. What was it?", "At 20:45:00 there was an announcement. What was the lift code?"):
            self.assertIsNone(forensics.answer_one(question, self.VISITS), question)
        self.assertIsNone(forensics.answer_one("Which room did you enter just before you first entered Atrium?", self.VISITS))
        self.assertEqual(forensics.rooms_named(["In Lab 9, a sticker in Open Office A7"], self.VISITS), ["Lab 9"])


class DeskFolder(unittest.TestCase):
    def test_a_question_waits_for_the_answer_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a-1.txt").write_text("stale", encoding="utf-8")
            desk = Desk(tmp, fresh=True)

            def helper():
                while not Path(tmp, "q-1.txt").exists():
                    time.sleep(0.02)
                Path(tmp, "a-1.txt").write_text("42\n", encoding="utf-8")

            threading.Thread(target=helper, daemon=True).start()
            proposal = Solver([DeskModel(desk, 10)], use_code=True).solve(Task("t", "p"))
            self.assertEqual((proposal.answer, proposal.confident), ("42", True))
            self.assertIn("QUESTION q-1.txt", Path(tmp, "events.log").read_text(encoding="utf-8"))

    def test_skip_timeout_and_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            desk = Desk(tmp)
            self.assertIsNone(desk.ask("q", timeout=0.3))
            self.assertFalse(Solver([DeskModel(desk, 0.2)]).solve(Task("t", "p")).confident)
            desk.write("status.json", {"token": "SECRET", "url": "https://x/#ticket=SECRET2"})
            desk.log("see https://x/#launch_token=SECRET3")
            text = Path(tmp, "status.json").read_text() + Path(tmp, "events.log").read_text()
            self.assertNotIn("SECRET", text)
        self.assertIsInstance(make_model("desk"), DeskModel)


class AgentWithLabsAndRecords(SafetyMixin):
    def test_a_lab_spot_is_handed_to_the_lab_player(self):
        sim, world, agent = build(2)
        spot = next(s for s in sim.spots.values() if s["id"] == "lab")
        spot.update(kind="external", lab="incident")
        original = sim._cmd_link

        def link(cmd):
            if cmd.get("spot") != "lab":
                return original(cmd)
            sim._ok(cmd.get("id"), {"url": "/maze/lab/incident.html#ticket=t", "ticket": "t", "kind": "external"})

        sim._cmd_link = link
        taken = []

        class Labs:
            stop = threading.Event()

            def attach(self, url, ticket):
                taken.append((url, ticket))
                return "playing it"

            def busy(self):
                return False

            def summary(self):
                return "ok"

            def command(self, word, rest):
                return "lab command"

        agent.labs = Labs()
        agent.run()
        self.assert_safe(sim, agent)
        self.assertEqual(taken, [("/maze/lab/incident.html#ticket=t", "t")])
        self.assertEqual(agent.handle_command("stream start"), "lab command")

    def test_questions_about_rooms_are_answered_from_the_record(self):
        sim, world, agent = build(3, models=[])
        moved, entered = sim._moved, []

        def with_rooms(*args, **kwargs):
            moved(*args, **kwargs)
            x, y = sim.pos
            region = next((r for r in sim.regions if r["x"] <= x < r["x"] + r["w"] and r["y"] <= y < r["y"] + r["h"]), None)
            if region and (not entered or entered[-1] != region["name"]):
                entered.append(region["name"])
                sim.connection.push({"t": "region", "region": region, "sign": f"The sign says {region['id']:02d}:30.", "sensor": {"co2_ppm": 400 + region["id"]}})

        sim._moved = with_rooms
        target = next(s for s in sim.spots.values() if s["id"] == "q3")
        original = sim._cmd_answer

        def answer(cmd):
            if cmd["spot"] != "q3":
                return original(cmd)
            sim._ok(cmd["id"], {"result": "solved", "spot": {**sim.view(target), "status": "solved", "verbs": []}})

        view = sim.view

        def questions(spot):
            out = view(spot)
            if spot["id"] == "q3":
                out.update(questions=["Which room did you enter just before you first entered Room 2?",
                                      "What colour was the sky?"], tries_left=None)
            return out

        sim._cmd_answer, sim.view = answer, questions
        sent = []
        keep = sim.handle

        def watch(text):
            if '"answer"' in text and '"q3"' in text:
                sent.append(json.loads(text)["answer"])
            keep(text)

        sim.handle = watch
        agent.run()
        self.assert_safe(sim, agent)
        self.assertGreater(len(world.visits), 3)
        self.assertTrue(any(v["look"] for v in world.visits))
        if "Room 2" in entered and entered.index("Room 2") > 0:
            first = entered[entered.index("Room 2") - 1]
            self.assertEqual(sent[:1], [f"{first}\nunknown"])
        self.assertIn("Entered", "Entered" if world.visits else "")
        self.assertIn("Room", agent.handle_command("rooms"))
        self.assertIn("Walking to Room 3", agent.handle_command("goto room 3"))
        self.assertIn("No room", agent.handle_command("goto nowhere"))

    def test_the_desk_shows_status_and_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            sim, world, agent = build(4)
            agent.desk = Desk(tmp)
            agent.run()
            status = json.loads(Path(tmp, "status.json").read_text(encoding="utf-8"))
            self.assertTrue(status["finished"])
            self.assertEqual(status["marks"], world.total)
            self.assertTrue(status["yours"])


if __name__ == "__main__":
    unittest.main()
