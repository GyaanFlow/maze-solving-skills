"""Small WebSocket (RFC 6455) client using only the standard library: text messages, ping/pong, fragments, close."""
from __future__ import annotations

import base64
import hashlib
import os
import socket
import ssl
import struct
import time
from typing import Optional
from urllib.parse import urlsplit

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 16 * 1024 * 1024


class WsError(Exception):
    """Handshake or protocol failure."""


class WsClosed(Exception):
    def __init__(self, code: int = 1006, reason: str = "") -> None:
        super().__init__(f"connection closed ({code}) {reason}".strip())
        self.code = code
        self.reason = reason


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + _GUID).encode()).digest()).decode()


def encode_frame(opcode: int, payload: bytes, mask: bool) -> bytes:
    head = bytearray([0x80 | opcode])
    mbit = 0x80 if mask else 0
    n = len(payload)
    if n < 126:
        head.append(mbit | n)
    elif n < 65536:
        head.append(mbit | 126)
        head += struct.pack("!H", n)
    else:
        head.append(mbit | 127)
        head += struct.pack("!Q", n)
    if not mask:
        return bytes(head) + payload
    key = os.urandom(4)
    head += key
    return bytes(head) + _xor(payload, key)


def _xor(data: bytes, key: bytes) -> bytes:
    if not data:
        return b""
    full = (key * (len(data) // 4 + 1))[: len(data)]
    return (int.from_bytes(data, "big") ^ int.from_bytes(full, "big")).to_bytes(len(data), "big")


def parse_frame(buf: bytearray) -> Optional[tuple[bool, int, bytes, int]]:
    """Return (fin, opcode, payload, bytes_used) or None if the buffer holds no complete frame yet."""
    if len(buf) < 2:
        return None
    fin, opcode = bool(buf[0] & 0x80), buf[0] & 0x0F
    masked, n, pos = bool(buf[1] & 0x80), buf[1] & 0x7F, 2
    if n == 126:
        if len(buf) < 4:
            return None
        n, pos = struct.unpack_from("!H", buf, 2)[0], 4
    elif n == 127:
        if len(buf) < 10:
            return None
        n, pos = struct.unpack_from("!Q", buf, 2)[0], 10
    if n > MAX_MESSAGE:
        raise WsError("frame too large")
    key = b""
    if masked:
        if len(buf) < pos + 4:
            return None
        key, pos = bytes(buf[pos : pos + 4]), pos + 4
    if len(buf) < pos + n:
        return None
    payload = bytes(buf[pos : pos + n])
    if masked:
        payload = _xor(payload, key)
    return fin, opcode, payload, pos + n


class WebSocket:
    def __init__(self, url: str, protocols: tuple[str, ...] = (), user_agent: str = "tds-game-agent/0.2", timeout: float = 20.0) -> None:
        parts = urlsplit(url)
        if parts.scheme not in ("ws", "wss"):
            raise WsError("url must start with ws:// or wss://")
        host = parts.hostname or ""
        port = parts.port or (443 if parts.scheme == "wss" else 80)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        try:
            sock = socket.create_connection((host, port), timeout=timeout)
            if parts.scheme == "wss":
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        except OSError as e:
            raise WsError(f"cannot connect to {host}:{port}: {e}") from None
        self.sock = sock
        self.buf = bytearray()
        self._fragments: list[bytes] = []
        self._fragment_op = 0
        self.closed = False
        key = base64.b64encode(os.urandom(16)).decode()
        default_port = port in (80, 443)
        lines = [
            f"GET {path} HTTP/1.1",
            f"Host: {host}" + ("" if default_port else f":{port}"),
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
            f"User-Agent: {user_agent}",
        ]
        if protocols:
            lines.append("Sec-WebSocket-Protocol: " + ", ".join(protocols))
        try:
            sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
            raw = b""
            while b"\r\n\r\n" not in raw:
                chunk = sock.recv(4096)
                if not chunk:
                    raise WsError("server closed the connection during the handshake")
                raw += chunk
                if len(raw) > 65536:
                    raise WsError("handshake response too large")
        except OSError as e:
            sock.close()
            raise WsError(f"handshake failed: {e}") from None
        head, rest = raw.split(b"\r\n\r\n", 1)
        rows = head.decode("latin-1").split("\r\n")
        status = rows[0].split(" ", 2)
        if len(status) < 2 or status[1] != "101":
            sock.close()
            raise WsError(f"upgrade refused: {rows[0]}")
        headers = {k.strip().lower(): v.strip() for k, _, v in (r.partition(":") for r in rows[1:])}
        if headers.get("sec-websocket-accept") != accept_key(key):
            sock.close()
            raise WsError("bad Sec-WebSocket-Accept")
        self.buf += rest

    def send_text(self, text: str) -> None:
        self._send(0x1, text.encode("utf-8"))

    def _send(self, opcode: int, payload: bytes) -> None:
        if self.closed:
            raise WsClosed(1006, "already closed")
        try:
            self.sock.settimeout(20)
            self.sock.sendall(encode_frame(opcode, payload, mask=True))
        except OSError as e:
            self.closed = True
            raise WsClosed(1006, str(e)) from None

    def recv_text(self, timeout: float = 1.0) -> Optional[str]:
        """Next text message, or None if none arrives within `timeout` seconds."""
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            frame = parse_frame(self.buf)
            if frame is not None:
                fin, opcode, payload, used = frame
                del self.buf[:used]
                if opcode == 0x8:
                    code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else 1005
                    try:
                        self._send(0x8, payload[:2])
                    except WsClosed:
                        pass
                    self.close()
                    raise WsClosed(code, payload[2:].decode("utf-8", "replace"))
                if opcode == 0x9:
                    self._send(0xA, payload)
                    continue
                if opcode == 0xA:
                    continue
                if opcode in (0x1, 0x2):
                    self._fragments, self._fragment_op = [payload], opcode
                elif opcode == 0x0 and self._fragments:
                    self._fragments.append(payload)
                else:
                    raise WsError(f"unexpected opcode {opcode}")
                if sum(map(len, self._fragments)) > MAX_MESSAGE:
                    raise WsError("message too large")
                if fin:
                    data, self._fragments = b"".join(self._fragments), []
                    if self._fragment_op == 0x1:
                        return data.decode("utf-8", "replace")
                continue
            if self.closed:
                raise WsClosed(1006, "already closed")
            remaining = deadline - time.monotonic()
            try:
                self.sock.settimeout(max(0.001, remaining))
                chunk = self.sock.recv(65536)
            except (socket.timeout, TimeoutError, BlockingIOError, ssl.SSLWantReadError):
                if time.monotonic() >= deadline:
                    return None
                continue
            except OSError as e:
                self.closed = True
                raise WsClosed(1006, str(e)) from None
            if not chunk:
                self.closed = True
                raise WsClosed(1006, "connection lost")
            self.buf += chunk

    def close(self) -> None:
        if not self.closed:
            self.closed = True
        try:
            self.sock.close()
        except OSError:
            pass
