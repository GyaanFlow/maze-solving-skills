"""A reference web service for the API service desk (all six levels seen on 29 Nov 2026), standard library only.

    python service_desk.py --code svc-... --key key-...

Code and key come from `labcall service task`. It listens on this computer only; the desk needs a public address, so
the USER must agree before you open a tunnel to it, and you stop both when the game ends. Read the task text of each
level: if it asks for something else, change this file and restart.
"""
from __future__ import annotations

import argparse
import json
import math
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Service:
    def __init__(self, code: str, key: str, fee: float = 10, coupon: str = "ROE13", percent: float = 20, free: str = "napkin") -> None:
        self.code, self.key, self.fee, self.coupon, self.percent, self.free = code, key, fee, coupon, percent, free
        self.orders: dict = {}
        self.lock = threading.Lock()

    def total(self, body: bytes) -> tuple:
        """(data, total, None) or (None, None, what is wrong)."""
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None, None, "body is not JSON"
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            return None, None, "items must be a list"

        def number(value) -> bool:
            return type(value) in (int, float) and math.isfinite(value)

        total = 0.0
        for item in data["items"]:
            if not isinstance(item, dict):
                return None, None, "each item must be an object"
            qty, price = item.get("qty"), item.get("price")
            if not number(qty) or qty != int(qty) or qty < 1:
                return None, None, "qty must be a whole number of at least 1"
            if not number(price) or price < 0:
                return None, None, "price must be a number of at least 0"
            if item.get("sku") != self.free:
                total += price * qty
        if data.get("coupon") == self.coupon:
            total = total * (100 - self.percent) / 100  # off the items, before the fee
        if data["items"]:
            total += self.fee
        return data, math.floor(total + 0.5 + 1e-9), None  # half rounds up

    def handle(self, method: str, path: str, headers: dict, body: bytes) -> tuple:
        """(status, JSON object)."""
        path = path.split("?")[0].rstrip("/") or "/"
        if path == "/verify":
            return 200, {"code": self.code}
        if path not in ("/total", "/orders", "/orders/summary"):
            return 404, {"error": "not found"}
        if {k.lower(): v for k, v in headers.items()}.get("x-api-key") != self.key:
            return 401, {"error": "missing or wrong API key"}
        if path == "/orders/summary" and method == "GET":
            with self.lock:
                return 200, {"count": len(self.orders), "revenue": sum(self.orders.values())}
        if method != "POST" or path == "/orders/summary":
            return 405, {"error": "method not allowed"}
        data, total, wrong = self.total(body)
        if wrong:
            return 400, {"error": wrong}
        if path == "/total":
            return 200, {"total": total}
        order = data.get("order_id")
        if not isinstance(order, str) or not order:
            return 400, {"error": "order_id must be a non-empty string"}
        with self.lock:
            if order in self.orders:  # a retry: same answer, stored once
                return 200, {"order_id": order, "total": self.orders[order]}
            self.orders[order] = total
        return 201, {"order_id": order, "total": total}


def server(service: Service, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def serve(self) -> None:
            length = min(int(self.headers.get("content-length") or 0), 200_000)
            status, reply = service.handle(self.command, self.path, dict(self.headers), self.rfile.read(length) if length else b"")
            out = json.dumps(reply).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = serve

        def log_request(self, code="-", size="-") -> None:
            print(self.command, self.path.split("?")[0], int(code) if isinstance(code, int) else code, flush=True)

        def log_message(self, *args) -> None:
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)  # this computer only


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--code", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--fee", type=float, default=10)
    parser.add_argument("--coupon", default="ROE13")
    parser.add_argument("--percent", type=float, default=20)
    parser.add_argument("--free", default="napkin", help="the sku that costs nothing")
    args = parser.parse_args(argv)
    httpd = server(Service(args.code, args.key, args.fee, args.coupon, args.percent, args.free), args.port)
    print(f"Serving on http://127.0.0.1:{httpd.server_address[1]} (Ctrl+C stops)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
