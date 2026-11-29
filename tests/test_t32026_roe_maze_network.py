"""The real command line against the rehearsal server: sign-in, WebSocket, task page, drops and waiting to open."""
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

from gameagent.cli import main
from gameagent.core.clock import VirtualClock
from gameagent.core.protocol import Connection, Unavailable
from games.T32026.ROE.maze import sim as sim_module
from games.T32026.ROE.maze.game import choose_world, maze_origin, wait_until_open
from games.T32026.ROE.maze.rules import ALLOWED, maze_policy
from tests.mock_maze_server import MODEL_TEST_KEY, MockMaze, iso

ROOT = Path(__file__).resolve().parent.parent


class RealCommandLine(unittest.TestCase):
    def play(self, extra=(), openai=False, **server):
        server.setdefault("cols", 3)
        server.setdefault("rows", 2)
        server.setdefault("tasks", 5)
        server.setdefault("levels", False)
        with mock.patch.object(sim_module, "STEP_MS", 30), tempfile.TemporaryDirectory() as logs:
            maze = MockMaze(delay=(0.005, 0.03), level_wait_ms=1500, **server).start()
            out = io.StringIO()
            try:
                env = {"MAZE_ORIGIN": maze.origin, "MAZE_LINK": "https://x/maze/#launch_token=secret-launch"}
                model = f"command:{Path(sys.executable).as_posix()} tests/rehearsal_model.py"
                if openai:
                    model, env["GAME_BASE_URL"] = "openai:stand-in", f"{maze.origin}/v1"
                started = os.getcwd()
                os.chdir(ROOT)
                try:
                    with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), mock.patch("sys.stdin", io.StringIO()):
                        code = main(["play", "maze", "--model", model, "--world", "practice-sat", "--logs", logs, *extra])
                finally:
                    os.chdir(started)
                journal = "".join(p.read_text() for p in Path(logs).glob("journal-*.jsonl"))
                result = [p.read_text() for p in Path(logs).glob("result-*.txt")]
            finally:
                maze.stop()
        return maze, code, out.getvalue(), journal, result

    def test_a_whole_game_with_a_dropped_connection(self):
        maze, code, out, journal, result = self.play(drop_after=40)
        self.assertEqual(code, 0, out)
        self.assertEqual(maze.sockets, 2, out)
        self.assertEqual(maze.sim.violations, [])
        self.assertTrue({c["t"] for c in maze.sim.commands} <= ALLOWED)
        solved = {s["id"] for s in maze.sim.spots.values() if s["type"] == "challenge" and s["earned"]}
        self.assertGreaterEqual(len(solved & {"q0", "q1", "q2", "q3", "q4", "router", "lock"}), 6, out)  # the drop may cost one task
        self.assertIn("router", solved, out)
        self.assertIn("POST /maze/api/ext/check", maze.requests)
        self.assertTrue(result and result[0].startswith("SIM."), out)
        for secret in ("secret-launch", maze.session, "CODE-router", "T-router-"):
            self.assertNotIn(secret, journal)

    def test_a_whole_game_with_an_openai_style_model(self):
        with mock.patch.dict(os.environ, {"GAME_API_KEY": MODEL_TEST_KEY}):
            maze, code, out, journal, _ = self.play(openai=True)
        self.assertEqual(code, 0, out)
        self.assertIn("POST /v1/chat/completions", maze.requests)
        self.assertGreaterEqual(maze.sim.total, 12, out)
        self.assertNotIn(MODEL_TEST_KEY, journal + out)

    def test_without_a_keyboard_the_timed_game_is_not_entered(self):
        class Silent(io.StringIO):
            def isatty(self):
                return True

        with mock.patch.dict(os.environ, {"MAZE_ORIGIN": "", "MAZE_LINK": "x"}):
            maze = MockMaze(delay=(0.001, 0.002)).start()
            out = io.StringIO()
            try:
                os.environ["MAZE_ORIGIN"] = maze.origin
                with tempfile.TemporaryDirectory() as logs, contextlib.redirect_stdout(out), mock.patch("sys.stdin", Silent()):
                    code = main(["play", "maze", "--world", "practice-sat", "--logs", logs])
            finally:
                maze.stop()
        self.assertEqual((code, maze.sockets), (0, 0), out.getvalue())
        self.assertIn("Not entered", out.getvalue())

    def test_started_just_before_opening_it_waits_and_enters(self):
        started = time.monotonic()
        maze, code, out, _, _ = self.play(opens_in=3)
        self.assertEqual(code, 0, out)
        self.assertIn("Waiting for it", out)
        self.assertGreaterEqual(time.monotonic() - started, 2.5)
        self.assertGreaterEqual(maze.sim.total, 5, out)

    def test_started_hours_early_it_says_when_and_enters_nothing(self):
        maze, code, out, _, _ = self.play(opens_in=8 * 3600)
        self.assertEqual(code, 1)
        self.assertEqual((maze.sockets, maze.sim.commands), (0, []))


class Opening(unittest.TestCase):
    def test_waiting_follows_the_servers_clock(self):
        clock = VirtualClock()
        base = clock.now_ms()
        server_ahead = 120_000
        world = {"id": "a", "state": "upcoming", "opens": iso(base + server_ahead + 60_000)}

        def refresh():
            now = clock.now_ms() + server_ahead
            return [{**world, "state": "open" if now >= base + server_ahead + 60_000 else "upcoming"}], now

        said = []
        opened = wait_until_open(world, refresh, base + server_ahead, clock, said.append)
        self.assertEqual(opened["state"], "open")
        self.assertEqual(len(said), 1)
        self.assertLess(clock.now_ms() - base, 90_000)

    def test_messages_for_mazes_that_cannot_be_entered(self):
        clock = VirtualClock()
        now = clock.now_ms()
        for world, word in (({"id": "a", "state": "upcoming", "opens": iso(now + 3 * 3600_000)}, "not open yet"),
                            ({"id": "a", "state": "upcoming"}, "unknown time"),
                            ({"id": "a", "state": "upcoming", "opens": iso(now - 3600_000)}, "should be open"),
                            ({"id": "a", "state": "closed", "closes": iso(now)}, "has closed")):
            with self.assertRaises(Unavailable) as caught:
                wait_until_open(world, lambda: ([world], now), now, clock, lambda text: None)
            self.assertIn(word, str(caught.exception))
        self.assertEqual(wait_until_open({"id": "b", "state": "open"}, None, now, clock)["id"], "b")

    def test_you_can_go_back_in_after_entry_has_closed(self):
        clock = VirtualClock()
        now = clock.now_ms()
        late = {"id": "roe", "state": "closed", "join_until": iso(now - 60_000), "closes": iso(now + 3600_000)}
        over = {"id": "old", "state": "closed", "closes": iso(now - 60_000)}
        self.assertEqual(choose_world([over, late], "", now)["id"], "roe")
        said = []
        for wanted in ("", "roe"):
            entered = wait_until_open(choose_world([over, late], wanted, now), None, now, clock, said.append)
            self.assertEqual(entered["id"], "roe")
        self.assertIn("go back in", said[0])
        with self.assertRaises(Unavailable):
            choose_world([over], "", now)

    def test_rehearsal_address_must_be_this_computer(self):
        for bad in ("https://evil.example", "http://127.0.0.1.evil.example", "http://localhost@evil.example", "http://192.168.1.5:80"):
            with mock.patch.dict(os.environ, {"MAZE_ORIGIN": bad}), self.assertRaises(Unavailable, msg=bad):
                maze_origin()
        with mock.patch.dict(os.environ, {"MAZE_ORIGIN": "http://127.0.0.1:8765/"}):
            self.assertEqual(maze_origin(), "http://127.0.0.1:8765")
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(maze_origin(), "https://tds-network-games.sanand.workers.dev")


class BusyServer(unittest.TestCase):
    def test_a_stream_of_messages_cannot_hold_the_agent(self):
        class Chatter:
            sent = 0

            def send_text(self, text):
                pass

            def recv_text(self, timeout):
                self.sent += 1
                if self.sent > 100_000:
                    raise AssertionError("pump never returned")
                return json.dumps({"t": "others", "list": []})

            def close(self):
                pass

        conn = Connection(Chatter, lambda m: None, maze_policy(), clock=VirtualClock())
        conn.pump(0.0)
        self.assertLess(conn.channel.sent, 1000)


class Console(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows console")
    def test_characters_the_console_cannot_show_do_not_stop_the_program(self):
        script = "import sys; from gameagent.cli import main; main(['list']); print('\\u20b9 \\u21e7 ok')"
        done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, env={**os.environ, "PYTHONIOENCODING": "cp1252"}, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(b"ok", done.stdout)


if __name__ == "__main__":
    unittest.main()
