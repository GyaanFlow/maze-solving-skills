"""A Connection configured for the maze protocol."""
from gameagent.core.protocol import Connection

from .rules import FATAL_CLOSE, RESENDABLE, maze_hello, maze_policy


def maze_connection(open_channel, on_event, clock=None, journal=None, allow_items: bool = False, max_reconnects: int = 8) -> Connection:
    return Connection(open_channel, on_event, maze_policy(allow_items), clock=clock, journal=journal, max_reconnects=max_reconnects,
                      resendable=RESENDABLE, fatal_close=FATAL_CLOSE, hello=maze_hello)
