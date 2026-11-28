"""The maze simulator behind a real HTTP and WebSocket server on this computer, for full rehearsals.

    python -m tests.mock_maze_server --port 8765            # then, in another terminal:
    $env:MAZE_ORIGIN = "http://127.0.0.1:8765"; $env:MAZE_LINK = "rehearsal"; .\\start.ps1 -World practice-sat

Replies are delayed like a real network (in order). Nothing here talks to the real maze.
"""
from __future__ import annotations

import argparse
import json
import queue
import random
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from gameagent.core.clock import Clock
from gameagent.core.protocol import Unavailable
from gameagent.core.ws import accept_key, encode_frame, parse_frame
from games.T32026.ROE.maze.sim import MazeSim
from tests.rehearsal_model import answer as model_answer

MODEL_TEST_KEY = "rehearsal-test-key"  # made up: only this local server accepts it


def iso(ms: float) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat().replace("+00:00", "Z")


class MockMaze:
    def __init__(self, port: int = 0, delay: tuple = (0.04, 0.2), opens_in: float = 0.0, drop_after: int = 0, seed: int = 1, **sim_args) -> None:
        self.sim = MazeSim(seed=seed, clock=Clock(), **sim_args)
        self.lock = threading.Lock()
        self.delay, self.drop_after = delay, drop_after
        self.opens = time.time() * 1000 + opens_in * 1000
        self.session = "mock-session"
        self.requests: list[str] = []
        self.sockets = 0
        self.rng = random.Random(seed)
        self.server = ThreadingHTTPServer(("127.0.0.1", port), self._handler())
        self.server.daemon_threads = True
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.sim.website.origin = self.origin

    def start(self) -> "MockMaze":
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _world(self) -> dict:
        now = time.time() * 1000
        return {"id": "practice-sat", "title": "Rehearsal maze", "state": "upcoming" if now < self.opens else "open", "practice": True,
                "opens": iso(self.opens), "closes": iso(self.opens + 7200_000)}

    def _handler(self):
        mock = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def reply(self, status: int, body: dict, headers: dict | None = None):
                data = json.dumps(body).encode()
                self.send_response(status)
                for key, value in {"Content-Type": "application/json", "Content-Length": str(len(data)), "Connection": "close", **(headers or {})}.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)
                self.close_connection = True

            def authorised(self) -> bool:
                if self.headers.get("Authorization") == f"Bearer {mock.session}":
                    return True
                self.reply(401, {"message": "Sign in again."})
                return False

            def website(self, url: str, body):
                try:
                    with mock.lock:
                        self.reply(200, mock.sim.website._request(url, body))
                except (Unavailable, KeyError, ValueError, StopIteration):
                    self.reply(401, {"message": "This link is too old or was changed."})

            def do_POST(self):
                path = urlsplit(self.path).path
                mock.requests.append(f"POST {path}")
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if path == "/maze/api/auth" and body.get("launch_token"):
                    return self.reply(200, {"token": mock.session, "question": "q-rehearsal"})
                if path == "/v1/chat/completions":
                    if self.headers.get("Authorization") != f"Bearer {MODEL_TEST_KEY}":
                        return self.reply(401, {"error": "wrong key"})
                    prompt = str(body["messages"][-1]["content"])
                    result = model_answer(prompt)
                    text = f"```python\nprint({result!r})\n```" if "Write one Python program" in prompt else f"ANSWER: {result}"
                    return self.reply(200, {"choices": [{"message": {"content": text}}]})
                if path.startswith("/maze/api/lab/mystery/"):
                    return self.lab(path.rsplit("/", 1)[1], body)
                if path == "/maze/api/ext/check":
                    return self.website(self.path, body)
                self.reply(404, {"message": "No such address."})

            def lab(self, action: str, body: dict):
                """A lab nobody wrote a player for: add up the numbers the task gives."""
                if self.headers.get("Authorization") != "Bearer LT-mystery":
                    return self.reply(401, {"message": "This link is too old."})
                numbers = [17, 25, 8]
                if action == "task":
                    return self.reply(200, {"level": 1, "task": {"rules": "Send {\"total\": the sum of the numbers} to submit.", "numbers": numbers}})
                if action != "submit":
                    return self.reply(404, {"message": "No such action."})
                with mock.lock:
                    spot = next(s for s in mock.sim.spots.values() if s["id"] == "mystery")
                    right = body.get("total") == sum(numbers) and spot["status"] == "open"
                    if right:
                        spot["status"], spot["earned"] = "solved", spot["marks"]
                        mock.sim.total += spot["marks"]
                return self.reply(200, {"gained": spot["marks"] if right else 0, "correct": right})

            def page(self, path: str):
                text = ('<script type="module">import { api, agentDocs } from "/maze/lab/lab.js";\n'
                        'api("mystery", "task"); api("mystery", "submit", {});\n'
                        'agentDocs("mystery", ["task -> numbers", "submit {total}"])</script>') if path.endswith(".html") else "export const api = 1;"
                data = text.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
                self.close_connection = True

            def do_GET(self):
                parts = urlsplit(self.path)
                mock.requests.append(f"GET {parts.path}")
                if parts.path in ("/maze/lab/mystery.html", "/maze/lab/lab.js"):
                    self.page(parts.path)
                elif parts.path == "/maze/api/worlds":
                    if self.authorised():
                        self.reply(200, {"now": time.time() * 1000, "worlds": [mock._world()]})
                elif parts.path == "/maze/api/ext/task":
                    self.website("task?ticket=" + parse_qs(parts.query).get("ticket", [""])[0], None)
                elif parts.path == "/maze/api/w/practice-sat/console":
                    if self.authorised():
                        self.reply(200, {"ok": True}, {"X-Console-Trace": "trace-77"})
                elif parts.path == "/maze/api/w/practice-sat/ws":
                    self.websocket()
                else:
                    self.reply(404, {"message": "No such address."})

            def websocket(self):
                offered = [p.strip() for p in self.headers.get("Sec-WebSocket-Protocol", "").split(",")]
                if offered != ["tds-maze", mock.session] or mock._world()["state"] != "open":
                    return self.reply(403, {"message": "Not open for you."})
                self.send_response(101)
                self.send_header("Upgrade", "websocket")
                self.send_header("Connection", "Upgrade")
                self.send_header("Sec-WebSocket-Accept", accept_key(self.headers["Sec-WebSocket-Key"]))
                self.send_header("Sec-WebSocket-Protocol", "tds-maze")
                self.end_headers()
                self.close_connection = True
                mock.sockets += 1
                serve_socket(mock, self.connection, first=mock.sockets == 1)

        return Handler


def serve_socket(mock: MockMaze, sock, first: bool) -> None:
    outgoing: "queue.Queue" = queue.Queue()
    alive = threading.Event()
    alive.set()

    def sender() -> None:
        while alive.is_set():
            try:
                due, text = outgoing.get(timeout=0.2)
            except queue.Empty:
                continue
            time.sleep(max(0.0, due - time.monotonic()))
            try:
                sock.sendall(encode_frame(0x1, text.encode("utf-8"), mask=False))
            except OSError:
                alive.clear()

    threading.Thread(target=sender, daemon=True).start()
    last_due = 0.0

    def flush(channel) -> None:
        nonlocal last_due
        while channel.queue:
            last_due = max(last_due, time.monotonic() + mock.rng.uniform(*mock.delay))
            outgoing.put((last_due, channel.queue.popleft()))

    with mock.lock:
        channel = mock.sim.channel()
        flush(channel)
    buffer, received = bytearray(), 0
    try:
        sock.settimeout(0.5)
        while alive.is_set():
            frame = parse_frame(buffer)
            if frame is None:
                try:
                    chunk = sock.recv(65536)
                except TimeoutError:
                    continue
                if not chunk:
                    break
                buffer += chunk
                continue
            _, opcode, payload, used = frame
            del buffer[:used]
            if opcode == 0x8:
                break
            if opcode != 0x1:
                continue
            received += 1
            if first and mock.drop_after and received == mock.drop_after:
                break  # the connection dies once, mid game
            with mock.lock:
                if mock.sim.connection is not channel:
                    break
                channel.send_text(payload.decode("utf-8"))
                flush(channel)
    except OSError:
        pass
    finally:
        alive.clear()


def main() -> None:
    p = argparse.ArgumentParser(description="rehearsal maze server")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--minutes", type=float, default=45)
    p.add_argument("--opens-in", type=float, default=0, help="seconds until the maze opens")
    p.add_argument("--drop-after", type=int, default=0, help="drop the first connection after this many commands")
    args = p.parse_args()
    mock = MockMaze(args.port, opens_in=args.opens_in, drop_after=args.drop_after, seed=args.seed, minutes=args.minutes)
    print(f"Rehearsal maze on {mock.origin} (Ctrl+C to stop)", flush=True)
    try:
        mock.server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
