"""What the real ROE (29 Nov 2026) added: stream offers, late orders, corrections and reconciliation, a changed
specification for the service desk, changed demand at the food stall and new forensics questions. Data is invented."""
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from gameagent.core.desk import Desk
from games.T32026.ROE.maze import forensics
from games.T32026.ROE.maze.labs import forecast, stream_rules
from games.T32026.ROE.maze.labs.stream import StreamRun
from games.T32026.ROE.maze.world import World
from tests.test_t32026_roe_maze_labs import FakeStream, visit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills" / "tds-roe-game-solver" / "scripts"))
import service_desk  # noqa: E402

NOTICES = [
    {"effective_from": 1, "notice": 'Reply to every message that has an "id".'},
    {"effective_from": 10, "notice": "Codes: MAZE20 = 20% off. An unknown code gives no discount."},
    {"effective_from": 20, "notice": "Rates: 1 INR cent = 1 paise, 1 USD cent = 85 paise. Convert after the coupon."},
    {"effective_from": 30, "notice": 'Bundle offer: for sku "tee-01", every 3rd unit in a line is free (count 7 pays for 5).'},
]


class RealStream(unittest.TestCase):
    def reply(self, seq, body, state):
        return stream_rules.handle(seq, body, [n for n in NOTICES if n["effective_from"] <= seq + 5], state)

    def test_offer_late_order_correction_and_reconciliation(self):
        state = {}
        line = {"sku": "tee-01", "unit_price": 100, "qty": 7}
        self.assertEqual(self.reply(40, {"id": "a", "items": [line], "coupon": "MAZE20"}, state)["total"], 400)
        late = {"v": 2, "order": {"ref": "b", "lines": [{"sku": "tee-01", "price_cents": 100, "count": 7}]}, "currency": "USD", "placed_seq": 25}
        self.assertEqual(self.reply(41, late, state), {"id": "b", "total": 59500})  # before the offer existed
        self.reply(42, {"type": "refund", "id": "r", "order_id": "b", "amount": 500}, state)
        corrected = self.reply(43, {"type": "correction", "id": "k", "order_id": "b", "lines": [{"sku": "tee-01", "unit_price": 100, "qty": 3}]}, state)
        self.assertEqual(corrected, {"id": "k", "order_id": "b", "total": 25500, "remaining": 25000})
        self.assertEqual(self.reply(44, {"type": "correction", "id": "k2", "order_id": "?", "lines": []}, state)["error"], "UNKNOWN_ORDER")
        self.assertEqual(self.reply(45, {"type": "reconcile", "id": "q"}, state), {"id": "q", "orders": 2, "open": 400 + 25000})
        self.reply(46, {"type": "cancel", "id": "c", "order_id": "a"}, state)
        self.assertEqual(self.reply(47, {"type": "reconcile", "id": "q2"}, state), {"id": "q2", "orders": 2, "open": 25000})

    def test_an_edit_reprices_every_earlier_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = StreamRun(FakeStream(lambda: None), Desk(tmp), lambda text: None)
            run.history = [(2, {"id": "a", "price": 100, "quantity": 2}), (3, {"id": "b", "price": 100, "quantity": 1, "tip": 5})]
            replies = {}
            for seq, body in run.history:
                run.answer(seq, body)
            run.state["orders"]["a"]["total"] = 999  # priced by a rule that was wrong at the time
            text = run.path.read_text(encoding="utf-8").replace('"currency", "coupon", "category"}', '"currency", "coupon", "category", "tip"}')
            run.path.write_text(text + "\n# edited\n", encoding="utf-8")
            self.assertTrue(run.reload())
            run.replay(replies)
            self.assertEqual(run.state["orders"]["a"]["total"], 200)
            self.assertEqual(replies, {3: {"id": "b", "total": 100}})  # only what was still owed


class ChangedDemand(unittest.TestCase):
    def test_older_rows_are_brought_to_the_new_level(self):
        rows = [{"date": f"2026-11-{d:02d}", "item": "x", "attendance": "1000", "sold": "100" if d < 20 else "50", "prepared": "150"}
                for d in range(10, 25)]
        self.assertEqual(forecast.changed_on(["Last month...", "On 2026-11-20, a second food court opened."]), "2026-11-20")
        self.assertEqual(forecast.changed_on(["nothing"]), "")
        scaled = forecast.rescale(rows, "2026-11-20")
        self.assertEqual({r["sold"] for r in scaled}, {"50"})
        self.assertTrue(all(int(r["prepared"]) > int(r["sold"]) for r in scaled))

    def test_the_check_moves_each_item_the_right_way(self):
        plan = [{"date": "d", "slot": "s", "item": i, "quantity": 100} for i in ("short", "waste", "fine")]
        feedback = {"by_item": {"short": {"lost_sales_margin": 9000, "waste_cost": 100}, "waste": {"lost_sales_margin": 0, "waste_cost": 900},
                                "fine": {"lost_sales_margin": 500, "waste_cost": 500}}}
        self.assertEqual([p["quantity"] for p in forecast.adjusted(plan, feedback)], [115, 87, 100])
        self.assertEqual([p["quantity"] for p in forecast.adjusted(plan, feedback, capacity=400)], [100, 87, 100])


class RealForensics(unittest.TestCase):
    def test_announcements_rack_displays_and_room_counts(self):
        visits = [visit("Atrium", "09:10:00"), visit("Server Room S7", "09:27:58", "A rack display shows: inlet temperature 19 °C.", kind="server"),
                  visit("Atrium", "09:29:00")]
        announced = ((visit("x", "09:28:46")["at"], "📢 Announcement: the quiz starts in 27 minutes. The password is copper."),
                     (visit("x", "09:30:02")["at"], "📢 Announcement: the lift code today is slate-12."))
        cases = {"At 09:28:45 there was an announcement. What was the password?": "copper",
                 "At 09:30:02 there was an announcement. What was the lift code?": "slate-12",
                 "At 09:50:00 there was an announcement. What was the password?": None,
                 "What inlet temperature did the rack display in Server Room S7 show, in °C? (the first time)": "19",
                 "How many different rooms had you entered when you selected Start questions? Count each once.": "2"}
        for question, expected in cases.items():
            self.assertEqual(forensics.answer_one(question, visits, announced), expected, question)

    def test_the_world_keeps_the_starting_room_and_announcements(self):
        world = World()
        init = {"t": "init", "world": {"w": 3, "h": 3}, "map": "111111111", "me": {"x": 1, "y": 1},
                "region": {"id": 1, "name": "Lab 2", "type": "lab"}}
        world.apply(init, 1000)
        world.apply({"t": "text", "text": "📢 Announcement: the lift code today is birch-21."}, 2000)
        world.apply(init, 3000)  # a reconnect must not lose or repeat the record
        self.assertEqual([v["room"] for v in world.visits], ["Lab 2"])
        self.assertEqual(len(world.announcements), 1)


class ServiceDesk(unittest.TestCase):
    def test_all_six_levels_over_http(self):
        httpd = service_desk.server(service_desk.Service("svc-test", "key-test"), 0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{httpd.server_address[1]}"

        def call(path, body=None, key="key-test"):
            data = None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
            request = urllib.request.Request(base + path, data=data, headers={"X-Api-Key": key} if key else {})
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    return response.status, json.load(response)
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, json.load(e)

        try:
            self.assertEqual(call("/verify", key=None), (200, {"code": "svc-test"}))
            items = [{"sku": "tea", "price": 20, "qty": 3}, {"sku": "napkin", "price": 9, "qty": 2}]
            self.assertEqual(call("/total", {"items": items}), (200, {"total": 70}))
            self.assertEqual(call("/total", {"items": []}), (200, {"total": 0}))
            self.assertEqual(call("/total", {"items": [{"sku": "a", "price": 13, "qty": 1}], "coupon": "ROE13"}), (200, {"total": 20}))
            for bad in (b"nope", {"items": 5}, {}, {"items": [{"price": -1, "qty": 1}]}, {"items": [{"price": 1, "qty": 1.5}]},
                        {"items": [{"price": 1, "qty": 0}]}, {"items": [{"price": True, "qty": 1}]}):
                status, reply = call("/total", bad)
                self.assertEqual((status, "error" in reply), (400, True), bad)
            self.assertEqual(call("/total", {"items": []}, key="wrong")[0], 401)
            order = {"order_id": "o1", "items": items}
            self.assertEqual(call("/orders", order), (201, {"order_id": "o1", "total": 70}))
            self.assertEqual(call("/orders", order), (200, {"order_id": "o1", "total": 70}))
            self.assertEqual(call("/orders/summary"), (200, {"count": 1, "revenue": 70}))
            self.assertEqual(call("/secret")[0], 404)
            self.assertEqual(httpd.server_address[0], "127.0.0.1")
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
