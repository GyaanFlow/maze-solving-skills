"""Who may do what in the maze.

The maze says it may ask you to sign in again before you take a gift, trade, bet or push a team door,
"to show that a person, not a program, is acting". The agent therefore never sends those commands and
never sends the sign-in confirmation.
"""
from gameagent.core.policy import Policy

# "begin" is a task's own "Start questions" button
ALLOWED = frozenset({"time", "step", "travel", "stop", "examine", "inspect", "answer", "link", "token", "roll", "receipt", "task", "radio", "begin"})
# spend items from your bag: off unless you pass --allow-items
OPTIONAL_ITEM_COMMANDS = frozenset({"hint", "use"})
PERSON_ONLY = {
    "stepup": "confirm that you are a person (sign in with Google)",
    "take": "take a gift",
    "claim": "take an item from a donation box",
    "gamble": "bet an item at a dice table",
    "offer": "offer a trade",
    "accept": "accept a trade",
    "decline": "decline a trade",
    "give": "give an item to another student",
    "donate": "leave an item in a donation box",
    "press": "push a team door",
    "chat": "talk to other students",
    "note": "leave a note",
    "helpful": "vote on a note",
    "pick": "choose a radio song",
}
RESENDABLE = ("time", "examine", "inspect", "receipt", "radio", "task", "travel", "stop")
FATAL_CLOSE = {4001: "the maze was reset by the organisers; open it again from the exam page"}


def maze_policy(allow_items: bool = False) -> Policy:
    return Policy(ALLOWED, PERSON_ONLY, OPTIONAL_ITEM_COMMANDS, allow_items)


def maze_hello(now_ms: float) -> list:
    return [{"t": "time", "c": int(now_ms)}]
