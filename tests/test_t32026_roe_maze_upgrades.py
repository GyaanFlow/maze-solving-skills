"""Website tasks, parallel attempts, think-time limit, step pacing and last-try protection."""
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from gameagent.core.answering import Solver, Task
from gameagent.core.journal import Journal
from gameagent.core.llm import Model, ModelError
from gameagent.core.protocol import CommandError, Unavailable
from games.T32026.ROE.maze import sim as sim_module
from games.T32026.ROE.maze.agent import Options
from games.T32026.ROE.maze.calculators import calculate
from games.T32026.ROE.maze.strategy import Strategy
from games.T32026.ROE.maze.website import WebsiteTasks
from tests.test_t32026_roe_maze import SafetyMixin, build, challenges

ORIGIN = "https://tds-network-games.sanand.workers.dev"
ROUTER = ("A router has 4 routes: 10.0.0.0/8 goes to eth0. 10.223.0.0/16 goes to eth1. 10.223.164.0/24 goes to eth2. Everything else goes to eth3. "
          "A packet goes to 10.224.164.250. Which interface does the router use? Type eth0, eth1, eth2 or eth3.")


def ask(prompt):
    return calculate(Task("t", prompt))


class WebsiteCalculators(unittest.TestCase):
    def test_wordings_seen_on_the_maze(self):
        self.assertEqual(ask(ROUTER), "eth0")
        self.assertEqual(ask(ROUTER.replace("10.224.164.250", "10.223.164.9")), "eth2")
        self.assertEqual(ask(ROUTER.replace("10.224.164.250", "10.223.1.1")), "eth1")
        self.assertEqual(ask(ROUTER.replace("10.224.164.250", "192.168.1.1")), "eth3")
        self.assertEqual(ask("A server got requests from these addresses: 10.0.3.6 10.0.2.6 10.0.0.2 10.0.0.2 10.0.2.6 10.0.3.4 10.0.0.2 "
                             "10.0.0.2 10.0.2.6 10.0.0.2 10.0.0.2 10.0.0.2. How many different addresses are there? Type a number."), "4")
        self.assertEqual(ask("A website took these times to answer 10 requests, in milliseconds: 912, 185, 407, 233, 181, 969, 641, 849, 479, "
                             "977. Sort the times from smallest to largest. What is the 9th time? (This is the 90th percentile.) Type a number."), "969")

    def test_different_rules_are_left_alone(self):
        for prompt in (ROUTER.replace("A router has 4 routes", "A router has 5 routes"),
                       ROUTER.replace("10.223.0.0/16 goes to eth1.", "10.223.0.0/16 is blocked."),
                       ROUTER.replace("10.224.164.250", "10.224.164.999"),
                       "A server got requests from these addresses: 10.0.0.999. How many different addresses are there?",
                       "A website took these times to answer 3 requests, in milliseconds: 1, 2. Sort the times from smallest to largest. What is the 1st time?",
                       "A website took these times to answer 2 requests, in milliseconds: 1, 2. Sort the times from smallest to largest. What is the 3rd time?"):
            self.assertIsNone(ask(prompt), prompt)


class TaskPage(unittest.TestCase):
    def test_only_the_mazes_own_task_page_is_opened(self):
        page = WebsiteTasks(ORIGIN)
        self.assertEqual(page.ticket_from(f"{ORIGIN}/maze/ext/#ticket=abc&return=x"), "abc")
        self.assertEqual(page.ticket_from(f"{ORIGIN}/maze/ext?ticket=q1"), "q1")
        self.assertEqual(page.ticket_from(f"{ORIGIN}/maze/ext/", "given"), "given")
        for url in ("https://exam.sanand.workers.dev/tds-2026-09-roe-x#ticket=abc", f"{ORIGIN}/maze/jigsaw/#ticket=abc",
                    "http://tds-network-games.sanand.workers.dev/maze/ext/#ticket=abc", f"{ORIGIN}.evil.example/maze/ext/#ticket=abc",
                    "https://tds-network-games.sanand.workers.dev@evil.example/maze/ext/#ticket=abc", f"{ORIGIN}/maze/ext/../api#ticket=abc",
                    f"{ORIGIN}/maze/ext/", "", "not a link", "https://[bad"):
            self.assertIsNone(page.ticket_from(url), url)

    def test_requests_look_like_the_pages_own(self):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                seen.append(("GET", self.path, None))
                if "old" in self.path:
                    return self.reply(400, {"message": "This link is too old."})
                self.reply(200, {"title": "Router", "prompt": ROUTER, "hints": []})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append(("POST", self.path, body))
                self.reply(200, {"correct": body["answer"] == "eth0", "message": "m", "token": "CODE"})

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            page = WebsiteTasks(f"http://127.0.0.1:{server.server_port}")
            self.assertEqual(page.task("a b&c=1")["prompt"], ROUTER)
            self.assertEqual(page.check("a", "eth0"), {"correct": True, "message": "m", "token": "CODE"})
            with self.assertRaises(Unavailable) as caught:
                page.task("old")
            self.assertIn("too old", str(caught.exception))
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(seen[0][:2], ("GET", "/maze/api/ext/task?ticket=a%20b%26c%3D1"))
        self.assertEqual(seen[1], ("POST", "/maze/api/ext/check", {"ticket": "a", "answer": "eth0"}))


def router(sim):
    return next(s for s in sim.spots.values() if s["id"] == "router")


class AgentOnTheTaskPage(SafetyMixin):
    def test_all_levels_are_solved_and_the_codes_handed_in(self):
        for seed in range(1, 11):
            sim, world, agent = build(seed)
            stats = agent.run()
            self.assert_safe(sim, agent)
            self.assertEqual((stats.errors, stats.wrong), (0, 0), f"seed {seed}")
            self.assertEqual((router(sim)["status"], router(sim)["earned"]), ("solved", 9), f"seed {seed}")
            self.assertEqual(world.total, sim.total)

    def test_the_exam_website_is_left_to_you(self):
        sim, world, agent = build(2)
        agent.run()
        self.assertNotIn("lab", [c.get("spot") for c in sim.commands if c.get("t") in ("link", "token")])
        self.assertTrue(any("solve <question>" in t.detail for t in agent.todos if t.kind == "website task"))

    def test_wrong_answers_are_tried_once_per_level(self):
        sim, world, agent = build(3, models=[("a", 1.0), ("b", 1.0)])
        agent.solver.min_agree = 1
        agent.run()
        self.assertEqual(len(sim.website.checks), 1)
        self.assertEqual(router(sim)["earned"], 0)

    def test_a_task_page_that_is_down_is_retried_then_handed_over(self):
        sim, world, agent = build(4)
        sim.website.failures = 1
        agent.run()
        self.assertEqual(router(sim)["status"], "solved")
        sim, world, agent = build(4)
        sim.website.failures = 99
        stats = agent.run()
        self.assertEqual(router(sim)["earned"], 0)
        self.assertEqual(99 - sim.website.failures, 3)
        self.assertEqual(stats.errors, 0)

    def test_a_dropped_hand_in_keeps_the_code_for_the_next_visit(self):
        sim, world, agent = build(5)
        original = agent.conn.command
        dropped = []

        def flaky(cmd, *args, **kwargs):
            if cmd["t"] == "token" and not dropped:
                dropped.append(cmd)
                raise CommandError("offline", "gone")
            return original(cmd, *args, **kwargs)

        agent.conn.command = flaky
        agent.run()
        self.assertEqual(router(sim)["status"], "solved")
        self.assertEqual(len(sim.website.checks), 3, "the dropped level was not answered again")

    def test_confirm_mode_also_covers_the_task_page(self):
        sim, world, agent = build(6, options=Options(confirm=True))
        agent.ask = lambda question: "n"
        agent.run()
        self.assertEqual(sim.website.checks, [])

    def test_after_your_code_the_agent_comes_back_for_the_next_level(self):
        sim, world, agent = build(8)
        agent.website, website = None, agent.website
        agent.run()
        self.assertEqual(router(sim)["earned"], 0)
        agent.website = website
        item = next(t for t in agent.todos if t.kind == "website task" and t.spot_id == "router")
        agent.conn.connect() if agent.conn.channel is None else None
        agent.handle_command(f"code {item.number} CODE-router-1")
        agent.stopping = False
        for _ in range(3000):
            if not agent.tick() or router(sim)["status"] == "solved":
                break
        self.assertEqual((router(sim)["status"], router(sim)["earned"]), ("solved", 9), agent.log[-6:])

    def test_tickets_and_codes_stay_out_of_the_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.jsonl")
            journal.write("reply", {"r": {"url": "https://x/maze/ext/#ticket=SECRET1&return=y", "ticket": "SECRET2", "nonce": "SECRET3"}})
            journal.write("command", {"t": "token", "token": "SECRET4"})
            journal.write("agent_reply", "https://x/maze/#world=a&child=SECRET5")
            sim, world, agent = build(2, journal=journal)
            agent.run()
            text = (Path(tmp) / "j.jsonl").read_text()
        for secret in ("SECRET", "CODE-router", "T-router-"):
            self.assertNotIn(secret, text)

    def test_solve_command_answers_a_pasted_question(self):
        sim, world, agent = build(1)
        agent.solver.calculators = (calculate,)
        self.assertEqual(agent.handle_command(f"solve {ROUTER}"), "Answer: eth0")
        self.assertIn("No answer", agent.handle_command("solve what is love?"))


class LastTry(SafetyMixin):
    def test_a_restart_never_spends_your_last_try(self):
        sim, world, agent = build(7, models=[("a", 1.0), ("b", 1.0)])
        agent.solver.min_agree = 1
        agent.run()
        before = {s["id"]: s["tries"] for s in sim.spots.values() if "tries" in s}
        for s in sim.spots.values():
            s["cooldown_until"] = 0
        sim2_agent = build(7, models=[("a", 1.0), ("b", 1.0)])[2]  # a fresh agent, without any memory
        sim2_agent.conn = agent.conn.__class__(sim.channel, sim2_agent.conn.on_event, agent.conn.policy, clock=sim.clock)
        sim2_agent.clock, sim2_agent.website, sim2_agent.solver.min_agree = sim.clock, sim.website, 1
        for model in sim2_agent.solver.models:
            model.sim = sim
        sim2_agent.run()
        spent_last = [s["id"] for s in sim.spots.values() if s.get("tries") == 0 and before.get(s["id"]) == 1]
        self.assertEqual(spent_last, [])


class ShutIn(SafetyMixin):
    def test_your_request_takes_the_lift_out_of_the_debrief_room(self):
        sim, world, agent = build(3, strategy=Strategy(visit_observatory=True), options=Options(stay_open=True),
                                  models=[("a", 1.0), ("b", 1.0)])
        agent.conn.connect()
        agent.wait_until_ready()
        for _ in range(6000):
            agent.tick()
            if agent._announced_idle:
                break
        self.assertTrue(agent._announced_idle)
        if world.me[0] <= sim.debrief_door[0]:
            self.fail("expected the agent to wait in the debrief room, where a task is still open for you")
        item = next(t for t in agent.todos if t.kind == "task" and t.point[0] < sim.main_w)
        spot = sim.spots[item.point]
        spot["cooldown_until"] = 0
        agent.handle_command(f"answer {item.number} {spot['answer']}")
        for _ in range(3000):
            agent.tick()
            if item.done:
                break
        self.assert_safe(sim, agent)
        self.assertTrue(item.done and spot["earned"] > 0, agent.log[-5:])


    def waiting_in_the_debrief_room(self, **options):
        sim, world, agent = build(3, strategy=Strategy(visit_observatory=True), options=Options(stay_open=True, **options))
        for s in sim.spots.values():
            if s["id"] == "debrief":
                s["prompt"] = "A question nothing can answer."
        for model in agent.solver.models:
            complete = model.complete
            model.complete = lambda system, prompt, c=complete: "ANSWER: UNKNOWN" if "nothing can answer" in prompt else c(system, prompt)
        agent.conn.connect()
        agent.wait_until_ready()
        return sim, world, agent

    def test_it_does_not_wait_in_the_room_for_the_rest_of_the_game(self):
        sim, world, agent = self.waiting_in_the_debrief_room(lift_after=60)
        for _ in range(20000):
            if not agent.tick() or (agent._announced_idle and world.me[0] < sim.main_w):
                break
        self.assert_safe(sim, agent)
        self.assertTrue(any("type 'lift'" in line for line in agent.log), agent.log[-8:])
        self.assertTrue(any("Taking the lift" in line for line in agent.log), agent.log[-8:])
        self.assertLess(world.me[0], sim.main_w)
        self.assertGreaterEqual(sum(1 for s in challenges(sim) if s["earned"]) / len(challenges(sim)), 0.9)

    def test_lift_command_leaves_at_once(self):
        sim, world, agent = self.waiting_in_the_debrief_room(lift_after=100000)
        for _ in range(20000):
            agent.tick()
            if agent._announced_idle:
                break
        self.assertGreater(world.me[0], sim.debrief_door[0])
        self.assertEqual(agent.handle_command("lift"), "Going to the lift.")
        for _ in range(300):
            agent.tick()
        self.assertLess(world.me[0], sim.main_w)
        self.assertIn("do not see a lift", agent.handle_command("lift"))

    def test_used_up_time_is_explained(self):
        sim, world, agent = build(1, minutes=0)
        agent.run()
        self.assertTrue(any("already used up" in line for line in agent.log), agent.log)
        self.assertEqual([c for c in sim.commands if c.get("t") in ("step", "answer")], [])

    def test_a_slow_lift_report_does_not_end_the_game(self):
        for seed in (3, 6):
            sim, world, agent = build(seed, strategy=Strategy(visit_observatory=True))
            moved, receive, held = sim._moved, sim_module._Channel.recv_text, []

            def slow_move(*args, **kwargs):
                moved(*args, **kwargs)
                if kwargs.get("jump"):  # the report of the ride arrives 2.5 seconds late
                    held.append((sim.clock.now_ms() + 2500, sim.connection.queue.pop()))

            def late_delivery(channel, timeout=1.0):
                while held and sim.clock.now_ms() >= held[0][0]:
                    channel.queue.append(held.pop(0)[1])
                return receive(channel, timeout)

            sim._moved = slow_move
            with mock.patch.object(sim_module._Channel, "recv_text", late_delivery):
                agent.run()
            self.assert_safe(sim, agent)
            self.assertLess(world.me[0], sim.main_w, f"seed {seed}")
            self.assertGreaterEqual(sum(1 for s in challenges(sim) if s["earned"]) / len(challenges(sim)), 0.9, f"seed {seed}")


class Pacing(SafetyMixin):
    def test_being_told_to_slow_down_does_not_mark_squares_as_walls(self):
        sim, world, agent = build(2, traps=0)
        original = sim._cmd_step
        count = []

        def strict(cmd):
            count.append(1)
            if len(count) % 3 == 0:
                return sim._err(cmd.get("id"), "too_fast", "Slow down.")
            original(cmd)

        sim._cmd_step = strict
        stats = agent.run()
        self.assert_safe(sim, agent)
        self.assertEqual({p for p in agent.memory.hazards if p not in world.objs}, set())
        self.assertGreater(agent._pace, 1.0)
        self.assertGreaterEqual(sum(1 for s in sim.spots.values() if s["type"] == "challenge" and s["earned"]), 10)


class Slow(Model):
    concurrent = True

    def __init__(self, name, answer="7", seconds=0.4):
        self.name, self.answer, self.seconds = name, answer, seconds
        self.calls = 0

    def complete(self, system, prompt):
        self.calls += 1
        time.sleep(self.seconds)
        if isinstance(self.answer, Exception):
            raise self.answer
        return f"ANSWER: {self.answer}"


class Parallel(unittest.TestCase):
    def test_needed_attempts_run_at_the_same_time(self):
        a, b = Slow("a"), Slow("b")
        started = time.monotonic()
        proposal = Solver([a, b], use_code=False).solve(Task("t", "p"))
        self.assertLess(time.monotonic() - started, 0.7)
        self.assertEqual((proposal.answer, proposal.confident, a.calls, b.calls), ("7", True, 1, 1))

    def test_only_as_many_extra_attempts_as_are_still_needed(self):
        a, b, c = Slow("a", "1", 0.05), Slow("b", "2", 0.05), Slow("c", "2", 0.05)
        proposal = Solver([a, b, c], use_code=False).solve(Task("t", "p"))
        self.assertEqual((proposal.answer, proposal.confident), ("2", True))
        self.assertEqual((a.calls, b.calls, c.calls), (1, 1, 1))

    def test_failing_and_broken_models_end_cleanly(self):
        for error in (ModelError("HTTP 401"), RuntimeError("broken adapter")):
            a, b = Slow("a", error, 0.01), Slow("b", error, 0.01)
            proposal = Solver([a, b], use_code=False).solve(Task("t", "p"))
            self.assertEqual((proposal.answer, proposal.confident), (None, False))
            self.assertEqual(a.calls + b.calls, 4)

    def test_a_hanging_model_is_abandoned_after_the_think_limit(self):
        from gameagent.core.clock import Clock
        from games.T32026.ROE.maze.agent import Agent
        from games.T32026.ROE.maze.connection import maze_connection
        from games.T32026.ROE.maze.sim import MazeSim
        from games.T32026.ROE.maze.world import World

        clock = Clock()
        sim, world = MazeSim(seed=1, clock=clock), World()
        conn = maze_connection(sim.channel, lambda m: world.apply(m, clock.now_ms()), clock=clock)
        agent = Agent(conn, world, Solver([Slow("hang", seconds=5)], use_code=False),
                      options=Options(background_solving=True, think_seconds=0.6), clock=clock, say=lambda text: None)
        conn.connect()
        agent.wait_until_ready(5)
        started = time.monotonic()
        proposal = agent._solve(Task("t", "p"))
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertFalse(proposal.confident)
        self.assertIn("longer than", proposal.reason)


if __name__ == "__main__":
    unittest.main()
