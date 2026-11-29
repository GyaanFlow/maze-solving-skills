"""T3 2026 ROE maze: registration, command line and sign-in with your own maze link."""
from __future__ import annotations

import argparse
import datetime
import getpass
import json
import os
import sys
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from gameagent.core.answering import Solver
from gameagent.core.clock import Clock, VirtualClock
from gameagent.core.desk import Desk, DeskModel
from gameagent.core.journal import Journal
from gameagent.core.net import USER_AGENT, follow_file, http_json
from gameagent.core.protocol import Unavailable
from gameagent.core.ws import WebSocket
from gameagent.options import add_common_arguments, build_solver
from gameagent.registry import Game

from .agent import Agent, Options
from .calculators import calculate
from .connection import maze_connection
from .labs.manager import LabManager
from .sim import MazeSim, OracleModel
from .strategy import Strategy
from .website import WebsiteTasks
from .world import World, to_ms

ORIGIN = "https://tds-network-games.sanand.workers.dev"


def maze_origin() -> str:
    """The real maze, or a rehearsal server on this computer. Your link is never sent anywhere else."""
    override = os.environ.get("MAZE_ORIGIN", "").strip().rstrip("/")
    if not override:
        return ORIGIN
    if urlsplit(override).hostname not in ("127.0.0.1", "localhost", "::1"):
        raise Unavailable("MAZE_ORIGIN is for rehearsals and may only point at this computer; remove it to play the real maze")
    return override


def launch_token(link: str) -> str:
    """Accept the whole "Open the maze" link or just its token."""
    link = link.strip().strip("\"'")
    if "launch_token=" in link:
        parts = urlsplit(link)
        for chunk in (parts.fragment, parts.query, link):
            values = parse_qs(chunk).get("launch_token")
            if values:
                return values[0]
        return link.split("launch_token=", 1)[1].split("&", 1)[0]
    if link.startswith("http"):
        raise Unavailable("that link has no launch_token; copy the address of the 'Open the maze' button")
    if not link:
        raise Unavailable("no link given")
    return link


def choose_world(worlds: list, wanted: str, now_ms: float = 0) -> dict:
    if wanted:
        for world in worlds:
            if world.get("id") == wanted:
                return world
        raise Unavailable(f"no maze called '{wanted}' for your link")
    open_worlds = [w for w in worlds if w.get("state") == "open"]
    if len(open_worlds) == 1:
        return open_worlds[0]
    if not open_worlds:
        upcoming = sorted((w for w in worlds if w.get("state") == "upcoming"), key=lambda w: to_ms(w.get("opens")) or float("inf"))
        if upcoming:
            return upcoming[0]
        running = [w for w in worlds if now_ms and to_ms(w.get("closes")) > now_ms]
        if len(running) == 1:
            return running[0]  # entry has closed, but whoever entered may go back in: the maze decides
        raise Unavailable("no maze is open for you right now")
    names = ", ".join(w["id"] for w in open_worlds)
    raise Unavailable(f"several mazes are open; pick one with --world ({names}), or -World with start.ps1")


def local_time(value) -> str:
    ms = to_ms(value)
    return datetime.datetime.fromtimestamp(ms / 1000).strftime("%a %d %b, %I:%M %p") if ms else "at an unknown time"


def wait_until_open(world: dict, refresh, now_ms: float, clock: Clock, say=print, limit: float = 20 * 60) -> dict:
    """Return the maze once it can be entered. Waits if it opens soon; `refresh()` gives (worlds, server time)."""
    name, told = world.get("id"), False
    while world.get("state") == "upcoming":
        opens = to_ms(world.get("opens"))
        left = (opens - now_ms) / 1000.0
        if not opens or left > limit:
            raise Unavailable(f"'{name}' is not open yet: it opens {local_time(world.get('opens'))} (your time). "
                              f"Start again up to {limit / 60:.0f} minutes before that and I will wait for it.")
        if left < -300:
            raise Unavailable(f"'{name}' should be open, but the maze still says it is not. Open it from your exam page to check.")
        if not told:
            told = True
            say(f"'{name}' opens {local_time(world.get('opens'))}. Waiting for it (Ctrl+C stops).")
        clock.sleep(min(15.0, max(1.0, left)))
        worlds, now_ms = refresh()
        world = choose_world(worlds, str(name))
    if world.get("state") == "closed":
        if to_ms(world.get("closes")) <= now_ms:
            raise Unavailable(f"'{name}' has closed (it closed {local_time(world.get('closes'))})")
        say(f"Entry to '{name}' is closed. If you already entered, you can go back in until your time is up.")
    return world


def add_arguments(p: argparse.ArgumentParser) -> None:
    add_common_arguments(p)
    p.add_argument("--check-model", action="store_true", help="only test that your model works, then stop")
    p.add_argument("--no-calculators", action="store_true", help="do not use the built-in exact calculators")
    p.add_argument("--no-website-tasks", action="store_true", help="leave the tasks on the maze's separate task page to you")
    p.add_argument("--desk", action="store_true", help="let the AI agent you use drive through files in <logs>/desk, and answer what is left")
    p.add_argument("--no-labs", action="store_true", help="leave the lab games to you")
    p.add_argument("--auto-stream", action="store_true", help="start the one-attempt live stream as soon as it is found")
    p.add_argument("--manual", action="store_true", help="with --desk: wait for the AI agent's commands instead of choosing tasks")
    p.add_argument("--world", default="", help="maze id, for example practice-open")
    p.add_argument("--list", action="store_true", help="only list the mazes your link can open (does not start the clock)")
    p.add_argument("--allow-items", action="store_true", help="allow spending hint and other items")
    p.add_argument("--visit-observatory", action="store_true", help="let the agent enter the observatory (you cannot go back)")


def _confirmed(question: str) -> bool:
    try:
        return input(question).strip().lower() == "y"
    except EOFError:  # no keyboard to answer with: do not start a timed game
        return False


def _read_keyboard(agent: Agent) -> None:
    def read() -> None:
        for line in sys.stdin:
            if line.strip():
                agent.inbox.put(line)

    threading.Thread(target=read, daemon=True).start()


def run(args: argparse.Namespace) -> int:
    args.desk = args.desk or args.manual
    desk = Desk(Path(args.logs) / "desk", fresh=True) if args.desk else None
    if args.desk:
        os.environ["GAME_DESK"] = str(desk.folder)
        if not args.model:
            args.model = ["desk"]
        args.inbox = args.inbox or str(Path(args.logs) / "inbox.txt")
    solver = build_solver(args)
    for model in solver.models:
        if isinstance(model, DeskModel):
            model.desk = desk or model.desk
    solver.calculators = () if args.no_calculators else (calculate,)
    human_only = bool(solver.models) and all(m.name == "human" for m in solver.models)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    logs = Path(args.logs)
    world = World()
    if args.check_model or (args.sim is None and any(m.name != "desk" for m in solver.models)):
        report = solver.check_models()
        for name, ok, note in report:
            print(f"Model {name}: {note}")
        if args.check_model:
            return 0 if report and all(ok for _, ok, _ in report) else 1
        if report and not any(ok for _, ok, _ in report):
            raise Unavailable("no model works yet, so I did not start the maze; fix the model or run without --model")
    if args.sim is not None:
        clock: Clock = VirtualClock()
        sim = MazeSim(seed=args.sim, clock=clock)
        open_channel = sim.channel
        if not solver.models:
            solver = Solver([OracleModel(sim, "a"), OracleModel(sim, "b")], use_code=False, calculators=solver.calculators)
    else:
        clock = Clock()
        origin = maze_origin()
        if origin != ORIGIN:
            print(f"REHEARSAL against {origin}: this is not the real maze.")
        link = os.environ.get("MAZE_LINK") or getpass.getpass("Paste your 'Open the maze' link (it stays hidden), then press Enter: ")
        auth = http_json(f"{origin}/maze/api/auth", {"launch_token": launch_token(link)})
        session = auth.get("token")
        if not session:
            raise Unavailable("sign-in did not return a session; reload the exam page for a new link")

        def refresh() -> tuple:
            listing = http_json(f"{origin}/maze/api/worlds?question={quote(str(auth.get('question', '')))}", token=session)
            return listing.get("worlds", []), to_ms(listing.get("now")) or time.time() * 1000

        worlds, server_now = refresh()
        print("Signed in." )
        if args.list:
            for w in worlds:
                print(f"{str(w.get('id')):22s} {str(w.get('state')):9s} {local_time(w.get('opens'))} to {local_time(w.get('closes'))}  {w.get('title')}")
            return 0
        chosen = wait_until_open(choose_world(worlds, args.world, server_now), refresh, server_now, clock)
        print(f"Maze: {chosen.get('title')}. Your time starts when you first enter it.")
        if not args.yes and sys.stdin.isatty() and not _confirmed("Enter now? [y/N] "):
            print("Not entered. Run it again when you are ready.")
            return 0
        url = origin.replace("http", "ws", 1) + f"/maze/api/w/{quote(chosen['id'])}/ws"

        def open_channel() -> WebSocket:
            return WebSocket(url, protocols=("tds-maze", session))

        if not solver.models:
            print("No model given: the agent solves the calculation tasks it recognises and lists the rest. Add --model for more.")
    journal = Journal(logs / f"journal-{stamp}.jsonl")
    console_headers = None
    if args.sim is None:
        def console_headers() -> str:
            request = urllib.request.Request(f"{origin}/maze/api/w/{quote(chosen['id'])}/console",
                                             headers={"Authorization": f"Bearer {session}", "User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=15) as response:
                skip = {"date", "content-type", "content-length", "server", "cf-ray", "set-cookie", "report-to", "nel", "alt-svc", "connection"}
                shown = {k: v for k, v in response.headers.items() if k.lower() not in skip}
                return json.dumps({"headers": shown, "body": response.read(2000).decode("utf-8", "replace")})
    conn = maze_connection(open_channel, lambda m: world.apply(m, clock.now_ms()), clock=clock, journal=journal, allow_items=args.allow_items)

    def say(text: str) -> None:
        print(text)
        if desk is not None:
            desk.log(text)

    labs = None
    if not args.no_labs and args.sim is None:
        labs = LabManager(origin, desk or Desk(logs / "desk"), say, auto_stream=args.auto_stream, auto=not args.manual)
    website = None if args.no_website_tasks else (WebsiteTasks(origin) if args.sim is None else sim.website)
    agent = Agent(conn, world, solver, Strategy(visit_observatory=args.visit_observatory),
                  Options(confirm=args.confirm, max_tries=args.max_tries, receipt_path=logs / f"result-{stamp}.txt",
                          background_solving=args.sim is None and not args.confirm, console_headers=console_headers, manual=args.manual,
                          reserve_seconds=10.0 if args.desk else 45.0), clock=clock,
                  ask=input if args.confirm else None, website=website, labs=labs, desk=desk, say=say)
    if desk is not None:
        say(f"Desk folder: {desk.folder.resolve()} (commands: {Path(args.inbox).resolve()})")
    print(f"Journal: {journal.path}")
    # typed commands need the keyboard; --confirm and the human model read it themselves
    if args.sim is None and not args.confirm and not human_only and sys.stdin.isatty():
        agent.options.stay_open = True
        _read_keyboard(agent)
        print("Type 'list', 'status', 'pause', 'show 1', 'answer 1 <text>' at any time.")
    stop_inbox = threading.Event()
    if args.inbox:
        agent.options.stay_open = True
        follow_file(Path(args.inbox), agent.inbox.put, stop_inbox)
    try:
        stats = agent.run()
    except KeyboardInterrupt:
        agent.save_receipt()
        stats = agent.stats
        print("\nStopped by you.")
    finally:
        stop_inbox.set()
        conn.close()
    print(f"\n{world.total:g} marks. Visited {stats.visited} spots, solved {stats.solved}, wrong {stats.wrong}, walked {stats.steps} steps.")
    print(agent.handle_command("list"))
    if agent.receipt:
        print(f"Your result is saved in {agent.options.receipt_path}. In the exam select 'Get my result from the maze' (or paste it), then Check and Save.")
    return 0


GAME = Game(title="T3 2026 ROE maze", exam_url="https://exam.sanand.workers.dev/tds-2026-09-roe-practice",
            add_arguments=add_arguments, run=run, aliases=("roe-maze",))
