"""T3 2026 ROE maze: the whole agent against the simulator, plus the rules that belong to this maze."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from gameagent.core.answering import Solver
from gameagent.core.clock import Clock, VirtualClock
from gameagent.core.journal import Journal
from gameagent.core.policy import PolicyError
from gameagent.core.protocol import Unavailable
from gameagent.core.ws import WsClosed, WsError
from games.T32026.ROE.maze.agent import Agent, Options
from games.T32026.ROE.maze.answers import client_ok, maze_canon, task_from_spot
from games.T32026.ROE.maze.connection import maze_connection
from games.T32026.ROE.maze.game import choose_world, launch_token
from games.T32026.ROE.maze.rules import ALLOWED, PERSON_ONLY, maze_policy
from games.T32026.ROE.maze.sim import MazeSim, OracleModel
from games.T32026.ROE.maze.strategy import Memory, Strategy
from games.T32026.ROE.maze.world import World, to_ms

MAZE = Path(__file__).resolve().parent.parent / "games" / "T32026" / "ROE" / "maze"


def build(seed=1, models=None, options=None, strategy=None, journal=None, say=None, **sim_args):
    clock = VirtualClock()
    sim = MazeSim(seed=seed, clock=clock, **sim_args)
    world = World()
    conn = maze_connection(sim.channel, lambda m: world.apply(m, clock.now_ms()), clock=clock, journal=journal)
    if models is None:
        models = [OracleModel(sim, "a"), OracleModel(sim, "b")]
    else:
        models = [OracleModel(sim, name, rate, seed) for name, rate in models]
    log = []
    agent = Agent(conn, world, Solver(models, use_code=False), strategy or Strategy(), options or Options(), clock=clock, say=say or log.append,
                  website=sim.website)
    agent.log = log
    return sim, world, agent


def challenges(sim):
    """The tasks the agent can finish by itself with the default settings."""
    return [s for s in sim.spots.values() if s["type"] == "challenge" and s["id"] not in ("lab", "essay", "debrief", "router")]


class SafetyMixin(unittest.TestCase):
    def assert_safe(self, sim, agent):
        self.assertEqual(sim.violations, [], "a people-only command reached the maze")
        sent = {c.get("t") for c in sim.commands}
        self.assertTrue(sent <= ALLOWED, sent - ALLOWED)
        for flag, honest in sim.client_flags:
            self.assertEqual(flag, honest, "client_ok must be computed honestly")


class AgentPlays(SafetyMixin):
    def test_solves_most_tasks_on_many_layouts(self):
        solved = possible = 0
        for seed in range(1, 31):
            sim, world, agent = build(seed)
            stats = agent.run()
            self.assert_safe(sim, agent)
            self.assertEqual(stats.wrong, 0, f"seed {seed}")
            self.assertEqual(stats.errors, 0, f"seed {seed}")
            self.assertTrue(agent.receipt, f"seed {seed}")
            done = [s for s in challenges(sim) if s["earned"]]
            solved += len(done)
            possible += len(challenges(sim))
        self.assertGreaterEqual(solved / possible, 0.93, f"{solved}/{possible}")

    def test_different_maze_sizes(self):
        for cols, rows, tasks in ((2, 2, 4), (6, 4, 16), (8, 6, 24)):
            sim, world, agent = build(7, cols=cols, rows=rows, tasks=tasks, minutes=90)
            agent.run()
            self.assert_safe(sim, agent)
            done = sum(1 for s in challenges(sim) if s["earned"])
            self.assertGreaterEqual(done / len(challenges(sim)), 0.85, (cols, rows, done))

    def test_disagreeing_models_never_submit_a_wrong_answer(self):
        wrong = submitted = 0
        for seed in range(1, 16):
            sim, world, agent = build(seed, models=[("good", 0.0), ("shaky", 0.5), ("other", 0.5)])
            stats = agent.run()
            self.assert_safe(sim, agent)
            wrong += stats.wrong
            submitted += stats.submitted
        self.assertEqual(wrong, 0)
        self.assertGreater(submitted, 50)

    def test_useless_models_leave_tries_for_you(self):
        sim, world, agent = build(3, models=[("x", 1.0), ("y", 1.0)])
        stats = agent.run()
        self.assertEqual(stats.submitted, 0)
        self.assertTrue(all(s["tries"] >= 2 for s in challenges(sim)))
        self.assertGreaterEqual(sum(1 for t in agent.todos if t.kind == "task"), 6)

    def test_one_wrong_try_then_hands_the_task_over(self):
        sim, world, agent = build(4, models=[("same", 1.0)])
        agent.solver.min_agree = 1
        stats = agent.run()
        self.assertTrue(all(s["tries"] >= 1 for s in challenges(sim)), "never burns the last try")
        self.assertEqual(stats.solved, 0)
        self.assertEqual(stats.wrong, stats.submitted)

    def test_without_a_model_it_explores_and_lists_everything(self):
        sim, world, agent = build(5, models=[])
        stats = agent.run()
        self.assertEqual(stats.submitted, 0)
        kinds = {t.kind for t in agent.todos}
        self.assertTrue({"task", "gift", "observatory"} <= kinds, kinds)
        main = [i for i, c in enumerate(sim.grid) if c != 2 and i % sim.w < sim.main_w]
        self.assertGreater(len(sim.seen & set(main)), 0.8 * len(main))

    def test_survives_dropped_connections_without_repeating_answers(self):
        for seed in (2, 8, 13):
            sim, world, agent = build(seed, drop_every=37)
            agent.conn.max_reconnects = 100
            stats = agent.run()
            self.assert_safe(sim, agent)
            self.assertGreater(sim.channels, 3)
            answers = [(c["spot"], c["answer"], c.get("sim_prompt")) for c in sim.commands if c.get("t") == "answer"]
            self.assertEqual(len(answers), len(set(answers)), "an answer was sent twice")
            self.assertGreaterEqual(sum(1 for s in challenges(sim) if s["earned"]), 7, f"seed {seed}")

    def test_unknown_messages_and_new_spot_types(self):
        for seed in range(1, 9):
            sim, world, agent = build(seed, surprises=True)
            agent.run()
            self.assert_safe(sim, agent)
            portal = next(p for p, s in sim.spots.items() if s["type"] == "portal")
            self.assertNotEqual(world.me, portal)
            self.assertGreaterEqual(sum(1 for s in challenges(sim) if s["earned"]), 8, f"seed {seed}")

    def test_observatory_is_not_entered_unless_allowed(self):
        for seed in range(1, 8):
            sim, world, agent = build(seed)
            sky = next(p for p, s in sim.spots.items() if s["type"] == "observe")
            visited = []
            moved = sim._moved
            sim._moved = lambda *a, **k: (visited.append(sim.pos), moved(*a, **k))
            agent.run()
            self.assertNotIn(sky, visited, f"seed {seed}")
            self.assertFalse([p for p in visited if p[0] > sim.main_w], f"entered the observatory room, seed {seed}")
            self.assertFalse(any("Observatory" in n for n in world.notebook))

    def test_observatory_visit_records_solves_the_debrief_and_takes_the_lift_back(self):
        for seed in range(1, 11):
            sim, world, agent = build(seed, strategy=Strategy(visit_observatory=True))
            stats = agent.run()
            self.assert_safe(sim, agent)
            self.assertEqual((stats.errors, stats.wrong), (0, 0), f"seed {seed}")
            notes = " | ".join(world.notebook)
            for expected in ("Reading 42", "crew of 7", "valve", "13"):
                self.assertIn(expected, notes, f"seed {seed}")
            self.assertTrue(next(s for s in sim.spots.values() if s["id"] == "debrief")["earned"], f"debrief, seed {seed}")
            self.assertLess(world.me[0], sim.main_w, f"still shut in, seed {seed}")
            self.assertGreaterEqual(sum(1 for s in challenges(sim) if s["earned"]) / len(challenges(sim)), 0.9, f"seed {seed}")

    def test_console_headers_join_the_notes(self):
        sim, world, agent = build(6, strategy=Strategy(visit_observatory=True), options=Options(console_headers=lambda: '{"x-vault": "9"}'))
        agent.run()
        self.assertIn("x-vault", " | ".join(world.notebook))

    def test_stays_open_for_your_commands(self):
        sim, world, agent = build(2, options=Options(stay_open=True))
        for _ in range(20000):
            if not agent.tick() if world.ready else False:
                break
            if not world.ready:
                agent.conn.connect() if agent.conn.channel is None else None
                agent.wait_until_ready()
            if agent._announced_idle:
                break
        self.assertTrue(agent._announced_idle)
        self.assertTrue(agent.tick())
        agent.handle_command("quit")
        self.assertFalse(agent.tick())

    def test_stops_before_time_and_keeps_the_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "result.txt"
            sim, world, agent = build(9, minutes=2.5, options=Options(reserve_seconds=45, receipt_path=path))
            agent.run()
            left = (sim.ends_at - sim.clock.now_ms()) / 1000
            self.assertGreater(left, 20)
            self.assertTrue(path.read_text().startswith("SIM."))

    def test_traps_cost_time_but_do_not_stop_the_game(self):
        for seed in range(1, 11):
            sim, world, agent = build(seed, traps=14)
            stats = agent.run()
            self.assertEqual(stats.errors, 0, f"seed {seed}")
            self.assert_safe(sim, agent)
            self.assertGreaterEqual(sum(1 for s in challenges(sim) if s["earned"]), 6, f"seed {seed}")

    def test_confirm_mode_asks_before_submitting(self):
        asked = []
        sim, world, agent = build(1, options=Options(confirm=True))
        agent.ask = lambda question: asked.append(question) or "n"
        stats = agent.run()
        self.assertTrue(asked)
        self.assertEqual(stats.submitted, 0)

    def test_your_commands(self):
        sim, world, agent = build(5, models=[])
        agent.run()
        item = next(t for t in agent.todos if t.kind == "task")
        spot = sim.spots[item.point]
        self.assertIn(f"#{item.number}", agent.handle_command("list"))
        self.assertIn(spot["prompt"], agent.handle_command(f"show {item.number}"))
        self.assertIn("Paused", agent.handle_command("pause"))
        agent.handle_command(f"answer {item.number} {spot['answer']}")
        self.assertFalse(agent.paused)
        for _ in range(800):
            agent.tick()
            if item.done:
                break
        self.assertTrue(item.done and spot["earned"] > 0)
        self.assertIn("marks", agent.handle_command("status"))
        agent.world.note_observation("Observatory screen: 7")
        self.assertIn("Observatory screen: 7", agent.handle_command("notes"))
        self.assertIn("Commands", agent.handle_command("nonsense"))
        self.assert_safe(sim, agent)

    def test_journal_has_no_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.jsonl")
            journal.write("auth", {"launch_token": "abc123secret", "url": "https://x/#launch_token=zzzTOPSECRET&tab=1",
                                   "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhIn0.c2lnbmF0dXJl"})
            sim, world, agent = build(1, journal=journal)
            agent.run()
            text = (Path(tmp) / "j.jsonl").read_text()
            for secret in ("abc123secret", "zzzTOPSECRET", "c2lnbmF0dXJl", "SIM."):
                self.assertNotIn(secret, text)
            self.assertIn('"command"', text)


class ConnectionFailures(unittest.TestCase):
    def test_reset_and_unreachable_maze(self):
        clock = VirtualClock()

        class Reset:
            def send_text(self, text):
                raise WsClosed(4001, "reset")

            def recv_text(self, timeout):
                raise WsClosed(4001, "reset")

            def close(self):
                pass

        conn = maze_connection(Reset, lambda m: None, clock=clock, max_reconnects=1)
        with self.assertRaises(Unavailable):
            conn.connect()
            conn.pump(1)

        def refuse():
            raise WsError("upgrade refused: 403")

        with self.assertRaises(Unavailable):
            maze_connection(refuse, lambda m: None, clock=clock, max_reconnects=2).connect()


class Scoring(unittest.TestCase):
    def test_prefers_task_types_that_still_pay_in_full(self):
        strategy, memory = Strategy(), Memory()
        world = World()
        world.apply({"t": "init", "world": {"w": 9, "h": 1, "step_ms": 180}, "map": "1" * 9, "me": {"x": 4, "y": 0},
                     "objs": [{"id": "old", "x": 3, "y": 0, "type": "challenge", "status": "open"},
                              {"id": "new", "x": 6, "y": 0, "type": "challenge", "status": "open"}]}, 0)
        for spot_id, title in (("old", "Sums"), ("new", "Calendar")):
            memory.info[spot_id] = {"id": spot_id, "title": title, "marks": 6}
        self.assertEqual(strategy.choose(world, memory, 0).spot_id, "old")  # same value: the nearer one
        memory.learn({"title": "Sums", "cap_left": 0, "after": 0.2})
        self.assertEqual(strategy.choose(world, memory, 0).spot_id, "new")
        self.assertAlmostEqual(strategy.expected_marks(memory, "old"), 1.2)
        memory.learn({"title": "Sums", "cap_left": 2, "after": 0.5})
        self.assertAlmostEqual(strategy.expected_marks(memory, "old"), 4.0)
        memory.learn({"title": "Calendar", "cap_left": 0, "after": 0})
        memory.learn({"title": "Sums", "cap_left": 0, "after": 0})
        goal = strategy.choose(world, memory, 0)
        self.assertTrue(goal is None or goal.kind == "explore", goal)


class RealServerDifferences(SafetyMixin):
    """Things the real maze might do differently from our first reading of it."""

    def test_steps_without_a_reply_still_work(self):
        sim, world, agent = build(4, silent_steps=True)
        stats = agent.run()
        self.assert_safe(sim, agent)
        self.assertEqual(stats.errors, 0)
        self.assertGreaterEqual(sum(1 for s in challenges(sim) if s["earned"]), 8)

    def test_times_sent_as_dates(self):
        for seed in (1, 5, 9):
            sim, world, agent = build(seed, iso_times=True)
            stats = agent.run()
            self.assertEqual((stats.errors, stats.wrong), (0, 0), f"seed {seed}")
            self.assertGreaterEqual(sum(1 for s in challenges(sim) if s["earned"]), 8)
        self.assertEqual(to_ms(1000), 1000.0)
        self.assertEqual(to_ms("1970-01-01T00:00:02Z"), 2000.0)
        self.assertEqual(to_ms("1970-01-01T05:30:02+05:30"), 2000.0)
        for junk in (None, "", "soon", True, float("nan"), {}):
            self.assertEqual(to_ms(junk), 0.0, junk)

    def test_slow_model_keeps_the_connection_alive(self):
        import time as real_time

        from gameagent.core.llm import Model

        class Slow(Model):
            name = "slow"

            def complete(self, system, prompt):
                real_time.sleep(0.4)
                return "ANSWER: 7"

        clock = Clock()  # real time: thinking and waiting must overlap
        sim = MazeSim(seed=1, clock=clock)
        world = World()
        conn = maze_connection(sim.channel, lambda m: world.apply(m, clock.now_ms()), clock=clock)
        agent = Agent(conn, world, Solver([Slow()], use_code=False), options=Options(background_solving=True), clock=clock, say=lambda text: None)
        conn.connect()
        agent.wait_until_ready(5)
        pumps = []
        original = conn.pump
        conn.pump = lambda seconds=0.0: (pumps.append(seconds), original(seconds))
        started = real_time.monotonic()
        proposal = agent._solve(task_from_spot({"title": "t", "prompt": "p"}, []))
        self.assertTrue(proposal.confident and proposal.answer == "7", proposal)
        self.assertGreaterEqual(real_time.monotonic() - started, 0.75)  # two replies of 0.4 s
        self.assertGreater(len(pumps), 2)

    def test_opinion_and_debrief_tasks_are_left_to_you(self):
        sim, world, agent = build(5)
        agent.run()
        self.assertFalse([c for c in sim.commands if c.get("t") == "answer" and c["spot"] in ("essay", "debrief")])
        self.assertIn("your own words", {t.kind for t in agent.todos})

    def test_key_from_the_bag_opens_the_door_with_that_id(self):
        world = World()
        door = {"id": "archive", "kind": "key", "name": "Archive (locked)"}
        for inventory, opens in (({"key:archive": 1}, True), ({"key:Archive (locked)": 1}, True), ({"key:vault": 1}, False),
                                 ({"key:archive": 0}, False), ({"hint": 1}, False), ({}, False)):
            world.inventory = inventory
            self.assertEqual(world.can_open(door), opens, inventory)

    def test_total_comes_from_the_result_when_there_is_no_ledger(self):
        sim, world, agent = build(2)
        agent.run()
        self.assertGreater(sim.total, 0)
        self.assertEqual(world.total, sim.total)

    def test_a_late_position_is_not_mistaken_for_a_revolving_door(self):
        sim, world, agent = build(4, traps=0)
        moved, handle = sim._moved, sim.handle
        moves, held = [], []

        def late_move(*args, **kwargs):  # every seventh position report only arrives with the next command
            moved(*args, **kwargs)
            moves.append(1)
            if len(moves) % 7 == 0:
                held.append(sim.connection.queue.pop())

        def deliver_then_handle(text):
            while held:
                sim.connection.queue.append(held.pop(0))
            handle(text)

        sim._moved, sim.handle = late_move, deliver_then_handle
        agent.run()
        self.assertGreater(len(moves), 20)
        self.assertEqual(agent.memory.hazards - {p for p, o in world.objs.items() if o.get("type") != "challenge"}, set())

    def test_an_answer_refused_as_too_early_does_not_use_up_the_try(self):
        earned = waited = 0
        for seed in (1, 5, 9):
            said = []
            sim, world, agent = build(seed, hidden_cooldown=True, say=said.append)
            stats = agent.run()
            self.assert_safe(sim, agent)
            self.assertEqual(stats.wrong, 0)
            waited += sum("seconds before you try again" in line for line in said)
            multi = [s for s in challenges(sim) if s["levels_max"] > 1]
            earned += sum(1 for s in multi if s["status"] == "solved")
            self.assertEqual(stats.submitted, stats.solved, "refused answers are not counted")
        self.assertGreater(waited, 0)
        self.assertGreater(earned, 0)

    def test_model_check_before_the_clock_starts(self):
        from gameagent.core.llm import Model, ModelError

        class Fixed(Model):
            def __init__(self, name, reply):
                self.name, self.reply = name, reply

            def complete(self, system, prompt):
                if isinstance(self.reply, Exception):
                    raise self.reply
                return self.reply

        report = Solver([Fixed("good", "ANSWER: 42"), Fixed("bad", "ANSWER: 41"), Fixed("down", ModelError("HTTP 401"))]).check_models()
        self.assertEqual([ok for _, ok, _ in report], [True, False, False])
        self.assertIn("401", report[2][2])


class MazeRules(unittest.TestCase):
    def test_people_only_and_unknown_commands_are_refused(self):
        for allow in (False, True):
            policy = maze_policy(allow_items=allow)
            for name in [*PERSON_ONLY, "buy", "", "STEPUP", "reset"]:
                with self.assertRaises(PolicyError, msg=name):
                    policy.check({"t": name})
            for name in ("step", "answer", "receipt", "examine"):
                policy.check({"t": name})
        with self.assertRaises(PolicyError):
            maze_policy().check({"t": "use"})
        maze_policy(allow_items=True).check({"t": "use"})

    def test_normalisation_matches_the_maze_page(self):
        cases = json.loads((MAZE / "canon_cases.json").read_text(encoding="utf-8"))
        wrong = [(v, t, cs, want, maze_canon(v, t, cs)) for v, t, cs, want in cases if maze_canon(v, t, cs) != want]
        self.assertEqual(wrong, [])
        self.assertGreater(len(cases), 150)

    def test_client_flag_only_for_browser_checked_tasks(self):
        self.assertIsNone(client_ok({"kind": "server"}, "1"))
        spot = {"kind": "client", "client_check": {"salt": "s", "type": "number", "sha256": hashlib.sha256(b"s42").hexdigest()}}
        self.assertTrue(client_ok(spot, " 42.0 "))
        self.assertFalse(client_ok(spot, "41"))

    def test_launch_token(self):
        self.assertEqual(launch_token("https://h/maze/#launch_token=abc.def&world=x"), "abc.def")
        self.assertEqual(launch_token(" https://h/maze/?launch_token=zz "), "zz")
        self.assertEqual(launch_token("rawtoken"), "rawtoken")
        with self.assertRaises(Unavailable):
            launch_token("https://h/maze/")

    def test_choose_world(self):
        worlds = [{"id": "a", "state": "closed"}, {"id": "b", "state": "open"}]
        self.assertEqual(choose_world(worlds, "")["id"], "b")
        self.assertEqual(choose_world(worlds, "a")["id"], "a")
        for bad_worlds, wanted in (([], ""), (worlds, "zzz"), ([{"id": "c", "state": "open"}, worlds[1]], "")):
            with self.assertRaises(Unavailable):
                choose_world(bad_worlds, wanted)



if __name__ == "__main__":
    unittest.main()
