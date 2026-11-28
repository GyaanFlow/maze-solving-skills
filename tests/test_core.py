"""Shared core: WebSocket client, policy, sandbox, answering, model adapters, files, logs and the game registry."""
import argparse
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from gameagent.core.answering import Solver, Task, comparable, parse_reply
from gameagent.core.journal import redact
from gameagent.core.llm import Command, Model, ModelError, OpenAICompatible, make_model
from gameagent.core.net import follow_file, http_json
from gameagent.core.policy import Policy, PolicyError
from gameagent.core.protocol import Unavailable
from gameagent.core.sandbox import run_code
from gameagent.core.ws import WebSocket, WsClosed, WsError, accept_key, encode_frame, parse_frame
from gameagent.registry import Game, discover, find


class Scripted(Model):
    def __init__(self, name, replies):
        self.name, self.replies = name, list(replies)

    def complete(self, system, prompt):
        reply = self.replies.pop(0) if self.replies else "ANSWER: UNKNOWN"
        if isinstance(reply, Exception):
            raise reply
        return reply


def ws_server(script):
    """One-connection WebSocket server running `script(conn, read_message)` in a thread."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    seen = {}

    def serve():
        conn, _ = listener.accept()
        try:
            raw = b""
            while b"\r\n\r\n" not in raw:
                raw += conn.recv(4096)
            headers = dict(line.split(": ", 1) for line in raw.decode().split("\r\n")[1:] if ": " in line)
            seen.update(headers)
            conn.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          f"Sec-WebSocket-Accept: {accept_key(headers['Sec-WebSocket-Key'])}\r\n\r\n").encode())
            buffer = bytearray()

            def read():
                while True:
                    frame = parse_frame(buffer)
                    if frame:
                        del buffer[: frame[3]]
                        return frame[1], frame[2]
                    chunk = conn.recv(65536)
                    if not chunk:
                        return None, b""
                    buffer.extend(chunk)

            script(conn, read)
        finally:
            conn.close()
            listener.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return f"ws://127.0.0.1:{listener.getsockname()[1]}/maze/api/w/x/ws", seen, thread


class WebSocketClient(unittest.TestCase):
    def test_text_large_fragmented_ping_and_close(self):
        got = {}

        def script(conn, read):
            got["first"] = read()
            conn.sendall(encode_frame(1, b"hello", False))
            big = ("x" * 200_000).encode()
            conn.sendall(encode_frame(1, big, False))
            first = bytearray(encode_frame(1, b"par", False))
            first[0] &= 0x7F  # not final
            conn.sendall(bytes(first))
            conn.sendall(encode_frame(9, b"are-you-there", False))  # ping between fragments
            conn.sendall(encode_frame(0, b"ts", False))
            got["pong"] = read()
            conn.sendall(encode_frame(8, (4001).to_bytes(2, "big") + b"reset", False))
            read()

        url, headers, thread = ws_server(script)
        ws = WebSocket(url, protocols=("tds-maze", "session-token"))
        ws.send_text("hi é")
        self.assertEqual(ws.recv_text(3), "hello")
        self.assertEqual(len(ws.recv_text(5)), 200_000)
        self.assertEqual(ws.recv_text(3), "parts")
        with self.assertRaises(WsClosed) as closed:
            ws.recv_text(3)
        self.assertEqual(closed.exception.code, 4001)
        thread.join(5)
        self.assertEqual(got["first"], (1, "hi é".encode()))
        self.assertEqual(got["pong"], (10, b"are-you-there"))
        self.assertEqual(headers["Sec-WebSocket-Protocol"], "tds-maze, session-token")

    def test_timeout_returns_none_and_keeps_partial_data(self):
        release = threading.Event()

        def script(conn, read):
            frame = encode_frame(1, b"slow message", False)
            conn.sendall(frame[:4])
            release.wait(5)
            conn.sendall(frame[4:])
            read()

        url, _, thread = ws_server(script)
        ws = WebSocket(url)
        self.assertIsNone(ws.recv_text(0.2))
        release.set()
        self.assertEqual(ws.recv_text(3), "slow message")
        ws.close()

    def test_bad_address_and_refused_upgrade(self):
        with self.assertRaises(WsError):
            WebSocket("https://example.com")
        with self.assertRaises(WsError):
            WebSocket("ws://127.0.0.1:1/", timeout=2)

    def test_frame_roundtrip(self):
        for size in (0, 1, 125, 126, 65535, 65536):
            payload = os.urandom(size)
            fin, opcode, data, used = parse_frame(bytearray(encode_frame(2, payload, True)))
            self.assertEqual((fin, opcode, data), (True, 2, payload))


class GenericPolicy(unittest.TestCase):
    def test_person_only_wins_and_unknown_is_refused(self):
        policy = Policy({"go", "buy"}, {"buy": "buy things"}, {"hint"}, allow_optional=True, field="op")
        policy.check({"op": "go"})
        policy.check({"op": "hint"})
        for name in ("buy", "other", ""):
            with self.assertRaises(PolicyError, msg=name):
                policy.check({"op": name})
        with self.assertRaises(PolicyError):
            Policy({"go"}, optional={"hint"}, field="op").check({"op": "hint"})


class Sandbox(unittest.TestCase):
    def test_normal_calculations(self):
        ok, out = run_code("import math, statistics, datetime, collections, re, json, hashlib\n"
                           "print(math.factorial(6), statistics.median([3,1,2]), datetime.date(2026,11,29).strftime('%A'),\n"
                           " collections.Counter('aab')['a'], re.findall(r'\\d+','a1b22'), hashlib.sha256(b'x').hexdigest()[:6],\n"
                           " datetime.datetime.strptime('2026-01-02','%Y-%m-%d').day)")
        self.assertTrue(ok, out)
        self.assertEqual(out, "720 2 Sunday 2 ['1', '22'] 2d7116 2")
        ok, out = run_code("class A:\n    def __init__(self): self.v = 3\nprint(A().v, sorted([3,1,2]))")
        self.assertTrue(ok, out)

    def test_escape_attempts_fail(self):
        attempts = [
            "open('x.txt','w').write('1')", "import os", "from os import system", "import subprocess", "import socket",
            "__import__('os')", "eval('1')", "exec('import os')", "print(().__class__.__bases__[0].__subclasses__())",
            "import statistics\nstatistics.sys.modules['os'].getcwd()", "from statistics import sys", "import random\nrandom._os.getcwd()",
            "getattr(1, '__class__')", "globals()['__builtins__']", "import json\njson.codecs.open('x','w')", "breakpoint()",
            "import re\nprint(re.__builtins__)", "import datetime\ndatetime.sys.exit()", "while True: pass",
        ]
        for source in attempts:
            ok, out = run_code(source, timeout=3)
            self.assertFalse(ok, f"{source!r} -> {out}")
        self.assertFalse(Path("x.txt").exists())

    def test_runtime_hook_blocks_what_the_static_check_misses(self):
        # reaching a module through a format string or a library helper must still not open files or sockets
        ok, out = run_code("import csv\nprint('{0.field_size_limit}'.format(csv))")
        self.assertTrue(ok, out)
        ok, out = run_code("import zlib\nraise SystemExit(3)")
        self.assertFalse(ok)

    def test_no_secrets_in_the_child(self):
        os.environ["MAZE_API_KEY"] = "super-secret"
        try:
            ok, out = run_code("import string\nprint(string.Template('$x').safe_substitute({}))")
            self.assertTrue(ok, out)
            self.assertNotIn("super-secret", out)
        finally:
            del os.environ["MAZE_API_KEY"]


class Answers(unittest.TestCase):
    def test_parse_reply(self):
        self.assertEqual(parse_reply("work\nANSWER: 12", False), "12")
        self.assertEqual(parse_reply("**Answer:** `7`", False), "7")
        self.assertEqual(parse_reply("Final answer: Tuesday\n", False), "Tuesday")
        self.assertEqual(parse_reply("42", False), "42")
        self.assertIsNone(parse_reply("I am not sure.\nIt could be anything.", False))
        self.assertIsNone(parse_reply("ANSWER: UNKNOWN", False))
        self.assertEqual(parse_reply("ANSWER:\n1) 4\n2) north\n- 9", True), "4\nnorth\n9")

    def test_comparable(self):
        self.assertEqual(comparable("1,200", "number"), comparable("1200.0", "number"))
        self.assertEqual(comparable("Tuesday.", ""), comparable("tuesday", ""))
        self.assertEqual(comparable("a, b ,c", "list"), comparable("A,B,C", "list"))
        self.assertNotEqual(comparable("a,b", "list"), comparable("b,a", "list"))
        self.assertNotEqual(comparable("12", "number"), comparable("13", "number"))

    def test_agreement_rules(self):
        spot = Task(title="t", prompt="p", answer_type="number")
        agree = Solver([Scripted("m", ["ANSWER: 5", "```python\nprint(2+3)\n```"])])
        result = agree.solve(spot)
        self.assertTrue(result.confident and result.answer == "5", result)
        differ = Solver([Scripted("m", ["ANSWER: 5", "```python\nprint(7)\n```", "ANSWER: 8", "```python\nprint(9)\n```"])])
        self.assertFalse(differ.solve(spot).confident)
        majority = Solver([Scripted("m", ["ANSWER: 5", "```python\nprint(7)\n```", "ANSWER: 7"])])
        self.assertEqual(majority.solve(spot).answer, "7")
        broken = Solver([Scripted("m", [ModelError("down"), ModelError("down"), ModelError("down")])])
        self.assertIsNone(broken.solve(spot).answer)
        self.assertIsNone(Solver([]).solve(spot).answer)
        evil = Solver([Scripted("m", ["```python\nimport os\nprint(1)\n```"] * 4)])
        self.assertFalse(evil.solve(spot).confident)

    def test_prompt_carries_the_task_and_notes_only_for_questions(self):
        solver = Solver([])
        text = solver.build_prompt(Task(title="T", prompt="P", hints=["h1"], answer_type="number"), "direct")
        for expected in ("<task>", "T", "P", "h1", "single number", "ANSWER:"):
            self.assertIn(expected, text)
        debrief = solver.build_prompt(Task(questions=["q one", "q two"], notes=["the sign said 7"]), "direct")
        self.assertIn("the sign said 7", debrief)
        self.assertIn("exactly 2 lines", debrief)


class ModelAdapters(unittest.TestCase):
    def serve(self, replies):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((self.path, self.headers.get("Authorization"), body))
                status, payload = replies.pop(0)
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}/v1", seen

    def test_openai_compatible(self):
        good = {"choices": [{"message": {"content": "ANSWER: 3"}}]}
        base, seen = self.serve([(429, {}), (200, good)])
        model = OpenAICompatible("any-model", base_url=base, api_key="k")
        self.assertEqual(model.complete("s", "p"), "ANSWER: 3")
        self.assertEqual(seen[-1][0], "/v1/chat/completions")
        self.assertEqual(seen[-1][1], "Bearer k")
        self.assertEqual(seen[-1][2]["model"], "any-model")
        base, _ = self.serve([(401, {})])
        with self.assertRaises(ModelError):
            OpenAICompatible("m", base_url=base, api_key="bad").complete("s", "p")
        base, _ = self.serve([(200, {"unexpected": True})])
        with self.assertRaises(ModelError):
            OpenAICompatible("m", base_url=base, api_key="", retries=0).complete("s", "p")

    def test_command_model(self):
        program = f'command:"{sys.executable}" -c "import sys; sys.stdin.read(); print(\'ANSWER: 9\')"'
        self.assertIn("ANSWER: 9", make_model(program).complete("s", "p"))
        with self.assertRaises(ModelError):
            Command("definitely-not-a-program-xyz").complete("s", "p")

    def test_specs(self):
        self.assertEqual(make_model("openai:foo").name, "openai:foo")
        self.assertEqual(make_model("human").name, "human")
        for bad in ("", "openai", "magic:1"):
            with self.assertRaises(ModelError):
                make_model(bad)


class FilesAndLogs(unittest.TestCase):
    def test_command_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "inbox.txt"
            path.write_text("old line\n", encoding="utf-8")
            got, stop = [], threading.Event()
            thread = follow_file(path, got.append, stop, interval=0.05)
            with path.open("ab") as f:
                f.write(b"\xef\xbb\xbfstatus\r\nanswer 2 4")
                f.flush()
                time.sleep(0.3)
                f.write(b"2\n\n")
            time.sleep(0.3)
            stop.set()
            thread.join(2)
            self.assertEqual(got, ["status", "answer 2 42"])

    def test_logs_hide_tokens_and_emails(self):
        clean = redact({"email": "a@b.com", "note": "mail someone.else@school.ac.in now", "claims": {"sub": "x@y.in"}})
        self.assertNotIn("@", json.dumps(clean))

    def test_unreachable_server_gives_a_clear_error(self):
        with self.assertRaises(Unavailable):
            http_json("http://127.0.0.1:1/x", timeout=2)


class Registry(unittest.TestCase):
    def test_every_game_loads_and_can_be_found(self):
        games, problems = discover()
        self.assertEqual(problems, {})
        self.assertIn("T32026/ROE/maze", games)
        for wanted in ("T32026/ROE/maze", "t32026/roe/maze", "roe-maze", "maze"):
            self.assertEqual(find(games, wanted).key, "T32026/ROE/maze")
        for game in games.values():
            self.assertTrue(game.title and game.exam_url.startswith("https://"))
            game.add_arguments(argparse.ArgumentParser())
        self.assertFalse(any(k.startswith("_") for k in games))
        with self.assertRaises(LookupError):
            find(games, "nothing-like-this")

    def test_template_is_a_working_game(self):
        from games._template.game import GAME

        self.assertIsInstance(GAME, Game)
        parser = argparse.ArgumentParser()
        GAME.add_arguments(parser)
        self.assertEqual(GAME.run(parser.parse_args(["--sim", "1", "--logs", tempfile.mkdtemp()])), 0)

    def test_games_can_live_at_any_depth(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "pkg_depth_games"
            for folder in ("solo", "x/y", "a/b/c/d"):
                (root / folder).mkdir(parents=True)
                (root / folder / "game.py").write_text("from gameagent.registry import Game\nGAME = Game('G', 'https://x', lambda p: None, lambda a: 0)\n", encoding="utf-8")
            sys.path.insert(0, tmp)
            try:
                games, problems = discover(root)
            finally:
                sys.path.remove(tmp)
            self.assertEqual(problems, {})
            self.assertEqual(sorted(games), ["a/b/c/d", "solo", "x/y"])
            self.assertEqual(find(games, "solo").key, "solo")

    def test_a_broken_game_does_not_break_the_others(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "pkg_broken_games"
            good, bad = root / "A" / "good", root / "A" / "bad"
            good.mkdir(parents=True)
            bad.mkdir(parents=True)
            (good / "game.py").write_text("from gameagent.registry import Game\nGAME = Game('G', 'https://x', lambda p: None, lambda a: 0)\n", encoding="utf-8")
            (bad / "game.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")
            sys.path.insert(0, tmp)
            try:
                games, problems = discover(root)
            finally:
                sys.path.remove(tmp)
            self.assertEqual(list(games), ["A/good"])
            self.assertIn("boom", problems["A/bad"])



class SecretsAtTheWrongPrompt(unittest.TestCase):
    def test_a_key_given_as_the_address_is_refused_without_echo_or_request(self):
        from gameagent.core.llm import ModelError, OpenAICompatible

        secret = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJzZWNyZXQifQ.c2lnbmF0dXJlLXNlY3JldA"
        with self.assertRaises(ModelError) as caught:
            OpenAICompatible("m", base_url=secret, api_key=secret)
        self.assertNotIn("eyJ", str(caught.exception))

    def test_errors_never_contain_the_key(self):
        from gameagent.core.llm import ModelError, OpenAICompatible

        for key in ("plain-secret-key-123456", "sk-abcdefghijklmnopqrstuvwx"):
            model = OpenAICompatible("m", base_url=f"http://127.0.0.1:9/{key}", api_key=key, retries=0, timeout=2)
            with mock.patch("urllib.request.urlopen", side_effect=ValueError(f"bad url {key}")):
                with self.assertRaises(ModelError) as caught:
                    model.complete("s", "p")
            self.assertNotIn(key, str(caught.exception))

    def test_the_services_reason_is_shown_without_the_key(self):
        import io
        import urllib.error

        from gameagent.core.llm import ModelError, OpenAICompatible

        key = "plain-secret-key-123456"
        for body, shown in ((b'{"message": "Budget used up for plain-secret-key-123456"}', "Budget used up for <key>"),
                            (b'{"error": {"message": "unknown model"}}', "unknown model"), (b"<html>no</html>", "HTTP 400"), (b"[1]", "HTTP 400")):
            refusal = urllib.error.HTTPError("http://x", 400, "Bad Request", {}, io.BytesIO(body))
            with mock.patch("urllib.request.urlopen", side_effect=refusal):
                with self.assertRaises(ModelError) as caught:
                    OpenAICompatible("m", base_url="http://127.0.0.1:9", api_key=key).complete("s", "p")
            self.assertIn(shown, str(caught.exception))
            self.assertNotIn(key, str(caught.exception))

if __name__ == "__main__":
    unittest.main()
