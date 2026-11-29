"""An AI agent driving a real game process only through `ctl`, including a lab the engine has never heard of."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from gameagent.control_client import run as ctl_run
from gameagent.core.desk import Desk
from games.T32026.ROE.maze import sim as sim_module
from games.T32026.ROE.maze.control import ControlError
from games.T32026.ROE.maze.rules import ALLOWED
from games.T32026.ROE.maze.strategy import Goal
from tests.mock_maze_server import MockMaze
from tests.rehearsal_model import answer as solve
from tests.test_t32026_roe_maze import build

ROOT = Path(__file__).resolve().parent.parent


class Driver:
    """What an agent does: one shell command in, one JSON reply out."""

    def __init__(self, logs: Path) -> None:
        self.logs = logs

    def __call__(self, *words: str, expect: bool = True) -> dict:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ctl_run(["--logs", str(self.logs), "--timeout", "90", *words])
        reply = json.loads(out.getvalue())
        if expect is not None:
            assert reply.get("ok") is expect, (words, reply)
            assert code == (0 if expect else 1), (words, code)
        return reply


class AnAgentDrivesTheGame(unittest.TestCase):
    def test_a_whole_game_by_direct_commands(self):
        with mock.patch.object(sim_module, "STEP_MS", 25), tempfile.TemporaryDirectory() as tmp:
            logs = Path(tmp)
            maze = MockMaze(seed=4, delay=(0.003, 0.015), cols=3, rows=2, tasks=5, levels=False, new_lab=True, minutes=20).start()
            env = {**os.environ, "MAZE_ORIGIN": maze.origin, "MAZE_LINK": "rehearsal", "PYTHONIOENCODING": "utf-8"}
            with (logs / "game.out").open("w", encoding="utf-8") as output:
                game = subprocess.Popen([sys.executable, "-m", "gameagent", "play", "maze", "--manual", "--world", "practice-sat", "--logs", str(logs),
                                         "--yes"], cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
            try:
                self.drive(maze, game, logs)
            except BaseException:
                print((logs / "game.out").read_text(encoding="utf-8", errors="replace")[-3000:])
                raise
            finally:
                if game.poll() is None:
                    game.kill()
                maze.stop()

    def drive(self, maze, game, logs: Path) -> None:
        end = time.monotonic() + 30
        while not (logs / "desk" / "status.json").exists():
            self.assertIsNone(game.poll(), "the game stopped before it was ready")
            self.assertLess(time.monotonic(), end, "no status file")
            time.sleep(0.1)
        ctl = Driver(logs)
        self.assertIn("submit <spot>", " ".join(ctl("help")["commands"]))
        first = ctl("state")
        self.assertFalse(first["autopilot"])
        time.sleep(1.5)
        self.assertEqual(ctl("state")["at"], first["at"], "manual mode must wait for commands")

        for _ in range(40):
            explored = ctl("explore", "20")
            if explored["nothing_left_to_explore"]:
                break
        spots = {s["id"]: s for s in ctl("spots")["spots"]}
        self.assertTrue({"q0", "q1", "q2", "q3", "q4", "router", "lock", "mystery"} <= set(spots), sorted(spots))

        solved = 0
        for spot_id in sorted(spots, key=lambda s: spots[s]["steps"] or 999):
            if not (spot_id.startswith("q") or spot_id == "lock") or spots[spot_id]["steps"] is None:
                continue
            task = ctl("open", spot_id)["spot"]
            self.assertNotIn("client_check", task)
            reply = ctl("submit", spot_id, str(solve(task["prompt"])))
            solved += reply["result"] == "solved"
        self.assertGreaterEqual(solved, 5)

        question = ctl("web", "router")["question"]["prompt"]
        self.assertEqual(ctl("webanswer", "router", maze.sim.route_answer(question))["result"], "solved")

        self.assertEqual(ctl("lab", "mystery")["lab"], "mystery")
        doc = ctl("labdoc", "mystery")
        self.assertEqual(doc["actions_mentioned"], ["submit", "task"])
        self.assertIn("submit {total}", doc["api_notes"])
        numbers = ctl("labcall", "mystery", "task")["reply"]["task"]["numbers"]
        script = logs / "desk" / "play.py"
        script.write_text("task = lab('mystery', 'task')['task']\nresult = lab('mystery', 'submit', {'total': sum(task['numbers'])})\n"
                          "say('gained %s' % result['gained'])\n", encoding="utf-8")
        self.assertEqual(sum(numbers), 50)
        self.assertEqual(ctl("script", "run", "play.py")["running"], "play")
        for _ in range(100):
            if ctl("scripts")["scripts"]["play"] == "finished":
                break
            time.sleep(0.1)
        self.assertEqual(next(s for s in maze.sim.spots.values() if s["id"] == "mystery")["earned"], 7)
        (logs / "desk" / "body.json").write_text('{"total": 1}', encoding="utf-8")
        self.assertEqual(ctl("labcall", "mystery", "submit", "@body.json")["reply"]["gained"], 0)

        # mistakes are explained, never fatal
        for words, expected in ((("nonsense",), "unknown command"), (("open", "nowhere"), "no spot"), (("labcall", "mystery", "../x"), "use: labcall"),
                                (("labcall", "ghost", "task"), "no ticket"), (("labcall", "mystery", "task", "{bad"), "not JSON"),
                                (("labcall", "mystery", "nothing"), "404"), (("script", "run", "..\\..\\game.py"), "inside"),
                                (("travel", "a", "b"), "use: travel"), (("submit", "q0"), "use: submit")):
            self.assertIn(expected, ctl(*words, expect=False)["error"], words)

        maze.sim.spots[next(p for p, s in maze.sim.spots.items() if s["id"] == "q4")]["prompt"] = "Pay ₹5 → how much?"
        raw = io.StringIO()
        with contextlib.redirect_stdout(raw):
            ctl_run(["--logs", str(logs), "open", "q4"])
        self.assertTrue(raw.getvalue().isascii())
        self.assertEqual(json.loads(raw.getvalue())["spot"]["prompt"], "Pay ₹5 → how much?")
        self.assertTrue(ctl("look")["result"])
        self.assertIn("messages", ctl("messages"))
        self.assertTrue(ctl("auto", "on")["autopilot"])
        self.assertFalse(ctl("auto", "off")["autopilot"])
        state = ctl("state")
        self.assertEqual(state["marks"], maze.sim.total)
        self.assertEqual(maze.sim.violations, [])
        self.assertTrue({c["t"] for c in maze.sim.commands} <= ALLOWED)
        with (logs / "inbox.txt").open("a", encoding="utf-8") as f:
            f.write("quit\n")
        game.wait(30)
        text = "".join(p.read_text(encoding="utf-8", errors="replace") for p in logs.rglob("*") if p.is_file() and "result-" not in p.name)
        for secret in ("LT-mystery", "T-router-", "mock-session"):
            self.assertNotIn(secret, text)
        self.assertEqual(ctl("state", expect=False)["error"], "that game has finished")


class ControlRules(unittest.TestCase):
    def drive(self, **sim):
        sim_, world, agent = build(2, **sim)
        agent.desk = Desk(tempfile.mkdtemp())
        agent.conn.connect()
        agent.wait_until_ready()
        return sim_, world, agent

    def test_the_last_try_needs_your_say_so_and_people_only_stays_closed(self):
        sim, world, agent = self.drive()
        for _ in range(30):
            if agent.control.run("1", "explore 30")["nothing_left_to_explore"]:
                break
        spot = next(s for s in sim.spots.values() if s["id"] == "q0")
        spot.update(tries=1, attempts=1)
        refused = agent.control.run("2", "submit q0 wrong")
        self.assertFalse(refused["ok"])
        self.assertIn("--last", refused["error"])
        self.assertEqual(spot["tries"], 1)
        self.assertEqual(agent.control.run("3", f"submit q0 {spot['answer']} --last")["result"], "solved")
        for command in ("take gift", "claim x", "chat hello", "gamble dice x"):
            self.assertFalse(agent.control.run("4", command)["ok"], command)
        self.assertEqual(sim.violations, [])

    def test_task_data_reaches_the_player_unchanged_but_secrets_do_not(self):
        from gameagent.core.journal import redact

        data = {"prompt": "How many unique: a@x.com b@y.org a@x.com", "email": "kept@in.task", "ticket": "T", "token": "K",
                "link": "https://m/#ticket=ABC"}
        seen = redact(data, emails=False)
        self.assertEqual((seen["prompt"], seen["email"]), (data["prompt"], data["email"]))
        self.assertEqual((seen["ticket"], seen["token"], seen["link"]), ("<redacted>", "<redacted>", "https://m/#ticket=<redacted>"))
        self.assertNotIn("@x.com", json.dumps(redact(data)))
        sim, world, agent = self.drive()
        for _ in range(30):
            if agent.control.run("1", "explore 30")["nothing_left_to_explore"]:
                break
        spot = next(s for s in sim.spots.values() if s["id"] == "q0")
        spot["prompt"] = data["prompt"]
        self.assertEqual(agent.control.run("2", "open q0")["spot"]["prompt"], data["prompt"])
        self.assertIn("a@x.com", Path(agent.desk.folder, "reply-2.json").read_text(encoding="utf-8"))

    def test_a_file_answer_is_sent_exactly_and_a_typed_one_may_have_lines(self):
        sim, world, agent = self.drive()
        folder = Path(agent.desk.folder)
        (folder / "regex.txt").write_text(r"\d+\n", encoding="utf-8")
        self.assertEqual(agent.control._answer_text("spot @regex.txt", folder), ("spot", r"\d+\n", False))
        self.assertEqual(agent.control._answer_text('spot "a\\nb" --last', folder), ("spot", "a\nb", True))
        self.assertIn("cannot read", agent.control.run("1", "submit q0 @nothing.txt")["error"])

    def test_exploring_gives_up_on_a_square_it_cannot_reach(self):
        sim, world, agent = self.drive()
        calls = []

        def stuck(point, seconds=0, allow=None):
            calls.append(point)
            raise ControlError("no known safe way")

        agent.control._walk = stuck
        reply = agent.control.run("1", "explore 30")
        self.assertTrue(reply["ok"])
        self.assertEqual(len(calls), len(set(calls)), "the same unreachable square was tried again")

    def test_a_code_returned_by_a_lab_is_held_and_handed_in(self):
        sim, world, agent = self.drive()
        for _ in range(30):
            if agent.control.run("1", "explore 30")["nothing_left_to_explore"]:
                break

        class Lab:
            def call(self, action, body=None):
                return {"correct": True, "token": "CODE-1"}

        class Labs:
            clients = {"relay": Lab()}

            def summary(self):
                return "relay"

            def busy(self):
                return False

        agent.labs = Labs()
        reply = agent.control.run("2", "labcall relay submit")
        self.assertNotIn("CODE-1", json.dumps(reply))
        self.assertIn("handin", reply["reply"]["code_held"])
        self.assertEqual(agent.control.run("3", "handin lab relay")["result"], "handed in")
        self.assertTrue(next(s for s in sim.spots.values() if s["id"] == "lab")["earned"])
        self.assertIn("no code held", agent.control.run("4", "handin lab relay")["error"])
        agent.labs = None

    def explored(self):
        sim, world, agent = self.drive()
        for _ in range(30):
            if agent.control.run("1", "explore 30")["nothing_left_to_explore"]:
                break
        return sim, world, agent

    def test_mistyped_commands_get_a_plain_reason(self):
        sim, world, agent = self.explored()
        other = next((str(o["id"]) for o in world.objs.values() if o.get("type") != "challenge" and o.get("id")), None)
        self.assertIsNotNone(other, "the maze has no object that is not a task")
        for command, expected in (('script run "', "inside"), ('script run my file.py', "inside"), ("explore soon", "use: explore"),
                                  (f"web {other}", "not a task"), (f"submit {other} 1", "not a task"), (f"roll {other}", "not a task")):
            reply = agent.control.run("9", command)
            self.assertFalse(reply["ok"], command)
            self.assertIn(expected, reply["error"], command)
        self.assertEqual(agent.control._answer_text("q0 git log --last 3", "."), ("q0", "git log --last 3", False))

    def test_a_dropped_walk_to_a_room_does_not_hand_over_to_autopilot(self):
        from gameagent.core.protocol import CommandError

        sim, world, agent = self.explored()
        agent.manual = True
        agent._goto = []
        far = next(r for r in world.regions.values() if r.get("id") != (world.region or {}).get("id"))

        def dropped(goal, table):
            raise CommandError("offline", "the connection dropped")

        with mock.patch.object(agent, "walk", dropped):
            self.assertFalse(agent.control.run("2", f"goto {far['name']}")["ok"])
        self.assertEqual(agent._goto, [])
        before = world.me
        for _ in range(5):
            agent.tick()
        self.assertEqual(world.me, before)

    def test_the_users_pause_holds_and_their_lift_command_works_in_manual_mode(self):
        sim, world, agent = self.explored()
        agent.manual = True
        agent.handle_command("pause")
        refused = agent.control.run("2", "explore 5")
        self.assertIn("paused", refused["error"])
        self.assertTrue(agent.control.run("3", "auto on")["ok"])
        self.assertTrue(agent.paused, "only the user lifts their own pause")
        self.assertTrue(agent.control.run("4", "state")["ok"])
        agent.control.run("5", "auto off")
        agent.handle_command("resume")
        lift = Goal("exit", next(p for p in world.objs if p != world.me), 0.0)
        walked = []
        with mock.patch.object(agent.strategy, "lift", lambda *a: lift), mock.patch.object(agent, "walk", lambda goal, table: walked.append(goal)):
            agent.tick()
            self.assertEqual(walked, [], "manual mode waits")
            agent.handle_command("lift")
            agent.tick()
        self.assertEqual(walked, [lift])

    def test_exploring_while_the_player_thinks_walks_but_opens_nothing(self):
        sim, world, agent = self.drive()
        agent.manual = True
        self.assertTrue(agent.control.run("1", "auto explore")["exploring_while_you_think"])
        start, known = world.me, len(world.objs)
        for _ in range(150):
            agent.tick()
        self.assertNotEqual(world.me, start)
        self.assertGreater(len(world.objs), known)
        self.assertFalse({c["t"] for c in sim.commands} & {"examine", "answer", "roll", "link", "token"})
        self.assertFalse(agent.control.run("2", "auto off")["exploring_while_you_think"])
        here = world.me
        for _ in range(10):
            agent.tick()
        self.assertEqual(world.me, here)
        agent.control.run("3", "auto explore")
        agent.handle_command("pause")
        for _ in range(10):
            agent.tick()
        self.assertEqual(world.me, here, "the user's pause stops the walk")

    def test_exploring_while_you_think_never_crosses_a_door_that_shuts_behind_you(self):
        crossed, stayed = [], 0
        for seed in range(1, 9):
            sim, world, agent = build(seed, traps=0)
            agent.desk = Desk(tempfile.mkdtemp())
            agent.conn.connect()
            agent.wait_until_ready()
            agent.manual = True
            agent.strategy.visit_observatory = True  # as after you opened the observatory
            agent.control.run("1", "auto explore")
            for _ in range(1500):
                agent.tick()
                if world.me in world.one_way_squares() | world.debrief_squares():
                    crossed.append((seed, world.me))
                    break
            console = next((p for p, o in world.objs.items() if o.get("type") == "observe"), None)
            if console is not None and agent.control.run("2", f"travel {console[0]} {console[1]}")["ok"]:
                for _ in range(40):
                    agent.tick()
                self.assertEqual(world.me, console, "reading the observatory: only a command moves you")
                stayed += 1
        self.assertEqual(crossed, [])
        self.assertGreater(stayed, 0, "no maze let the test reach the observatory")

    def test_every_reply_says_the_time_left_and_how_long_you_took(self):
        sim, world, agent = self.drive()
        first = agent.control.run("1", "help")["clock"]
        self.assertIsNone(first["since_your_last_reply_s"])
        agent.conn.pump(30)
        second = agent.control.run("2", "nonsense")["clock"]  # refused commands carry it too
        self.assertEqual(second["since_your_last_reply_s"], 30)
        self.assertLess(second["seconds_left"], first["seconds_left"])
        self.assertEqual(second["marks"], sim.total)
        for spot in agent.control.run("3", "spots")["spots"]:
            if spot["steps"] is not None:
                self.assertEqual(spot["walk_seconds"], round(spot["steps"] * world.step_ms / 1000))

    def test_a_task_with_start_questions_can_be_begun_and_answered(self):
        sim, world, agent = self.explored()
        spot = next(s for s in sim.spots.values() if s["id"] == "q0")
        spot["begin"] = True
        self.assertEqual(agent.control.run("2", "open q0")["spot"]["verbs"], ["begin"])
        self.assertEqual(agent.control.run("3", "begin q0")["spot"]["verbs"], ["answer"])
        self.assertIn("no questions to start", agent.control.run("4", "begin q0")["error"])
        self.assertEqual(agent.control.run("5", f"submit q0 {spot['answer']}")["result"], "solved")

    def test_autopilot_starts_questions_only_near_the_end(self):
        for minutes, earliest, latest in ((45, 500, 600), (8, 300, 480)):
            sim, world, agent = self.drive(minutes=minutes)
            spot = next(s for s in sim.spots.values() if s["id"] == "q0")
            spot["begin"] = True
            agent.run()
            self.assertTrue(spot.get("begun"), minutes)
            self.assertTrue(earliest <= spot["begun_with"] <= latest, (minutes, spot["begun_with"]))
            self.assertEqual(sim.violations, [])

    def test_a_cut_off_command_does_not_leave_the_agent_stuck(self):
        sim, world, agent = self.drive()
        self.assertFalse(agent.control.run("1", "travel 999 999")["ok"])
        self.assertTrue(agent.control.run("2", "state")["ok"])
        self.assertEqual(json.loads(Path(agent.desk.folder, "reply-2.json").read_text(encoding="utf-8"))["ok"], True)


if __name__ == "__main__":
    unittest.main()
