"""Send one command to a running game and print its JSON reply: `python -m gameagent ctl state`.

The game must have been started with --desk (or --manual) and the same --logs folder.
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path


def run(argv: list) -> int:
    logs, timeout = Path("runs"), 150.0
    while len(argv) >= 2 and argv[0] in ("--logs", "--timeout"):
        if argv[0] == "--logs":
            logs = Path(argv[1])
        else:
            timeout = float(argv[1])
        argv = argv[2:]
    if not argv:
        print("usage: python -m gameagent ctl [--logs runs] [--timeout 150] <command ...>   (try: ctl help)", file=sys.stderr)
        return 2
    desk, inbox = logs / "desk", logs / "inbox.txt"
    status = desk / "status.json"
    if not status.exists():
        print(json.dumps({"ok": False, "error": f"no running game found in {logs.resolve()}: start it with --desk from this folder"}))
        return 1
    try:
        if json.loads(status.read_text(encoding="utf-8")).get("finished"):
            print(json.dumps({"ok": False, "error": "that game has finished"}))
            return 1
    except ValueError:
        pass
    request = uuid.uuid4().hex[:12]
    command = " ".join(argv).replace("\r", "").replace("\n", "\\n")
    reply = desk / f"reply-{request}.json"
    with open(inbox, "ab") as f:
        f.write(f"ctl {request} {command}\n".encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if reply.exists():
            try:
                data = json.loads(reply.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                time.sleep(0.05)
                continue
            reply.unlink(missing_ok=True)
            # plain ASCII: every shell shows it exactly (the rupee sign arrives as ₹ instead of "?")
            sys.stdout.write(json.dumps(data, indent=1, ensure_ascii=True) + "\n")
            return 0 if data.get("ok") else 1
        time.sleep(0.1)
    print(json.dumps({"ok": False, "error": "no reply yet: the game may be answering a desk question (check events.log) or has stopped"}))
    return 1
