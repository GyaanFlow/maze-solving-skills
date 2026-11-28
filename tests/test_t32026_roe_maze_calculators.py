"""The built-in calculators against task wordings seen on the real practice maze (28 Nov 2026)."""
import hashlib
import unittest

from gameagent.core.answering import Solver, Task
from games.T32026.ROE.maze.calculators import calculate

SEEN = [
    ("Level 1. Here are 8 sales rows as CSV:\nregion,qty,price\nEast,2,29\nNorth,9,59\nNorth,8,31\nNorth,6,22\nSouth,3,29\nEast,5,25\nEast,2,31\n"
     "West,6,66\nWhat is the total revenue (qty × price) for West? Type a number.", "396"),
    ("Level 1. You buy 3 snacks. They cost ₹47, 76, 42. You pay ₹200. How much change do you get, in ₹? Type a number.", "35"),
    ("Level 1. Your team printed jobs of 1, 19, 60, 58, 45, 38 pages. The first 100 pages in total cost ₹7 each. Each page after that costs ₹5. "
     "What is the total cost, in ₹? Type a number.", "1305"),
    ("Level 1. Square each of these numbers, then add the squares: 5, 8, 5, 10. Type a number.", "214"),
    ("Level 1. Multiply each of these numbers by 4, then add the results: 42, 23, 26, 55, 12. Type a number.", "632"),
    ("Level 1. How many of these numbers are prime: 104, 93, 95, 129, 137, 179, 108, 130, 138, 101, 7, 115? Type a number.", "4"),
    ("Level 1. Here are 9 invoice amounts: 578, 113, 215, 932, 736, 799, 718, 156, 941. What is the median (the middle value after you sort "
     "them)? Type a number.", "718"),
    ('Level 1. The whiteboard says "oayyuf pmfm". Each letter moved 12 places forward in the alphabet. What is the original text? Type it in '
     "lower case, with spaces.", "commit data"),
    ('Level 2. The whiteboard says "enlcxa vjcarg mjcj". Each letter moved forward by the same number of places. You do not know the number. '
     "The last word is data. What is the original text? Type it in lower case, with spaces.", "vector matrix data"),
    ('Level 3. The whiteboard says "weqrql csokdv oolqut cefa". This is a Vigenère cipher with the key "maze". The key moves on one letter for '
     "each letter of the text. Spaces do not use the key. What is the original text? Type it in lower case, with spaces.",
     "kernel docker commit data"),
    ("Level 1. Each line is: path, status code, response time in ms.\n/health 200 362\n/health 201 112\n/api/data 404 14\n/api/upload 201 648\n"
     "/api/data 200 340\n/health 500 171\n/api/login 503 492\n/health 201 740\n/api/upload 500 11\n/api/login 404 450\n/api/data 404 115\n"
     "/api/upload 200 666\nWhat is the total response time (ms) of the requests with status 500 or 503? Type a number.", "674"),
    ("Level 1. The firewall allows 10.224.208.0/22. How many of these addresses does it allow? 10.224.210.210, 10.224.214.181, "
     "10.224.214.192, 10.224.208.86, 10.224.213.54, 10.224.209.236, 10.224.210.29, 10.224.210.152. Type a number.", "5"),
    ("Level 1. The label says 0xdb36a8df. Write it as an IPv4 address with dots, for example 10.1.2.3.", "219.54.168.223"),
    ('Level 1. How many times does the word "socket" appear in this text? Count whole words. Text: binary vector socket packet docker socket '
     "buffer cursor tensor binary packet tensor", "2"),
    ("Level 1. What are the first 8 characters of the SHA-256 hash (in hex) of this exact text: deploy-vector-431",
     hashlib.sha256(b"deploy-vector-431").hexdigest()[:8]),
    ("The locksmith's note is in Base64: c29ja2V0LTYw. Decode it. Type the text.", "socket-60"),
]


def ask(prompt, **extra):
    return calculate(Task("t", prompt, **extra))


class Calculators(unittest.TestCase):
    def test_wordings_seen_on_the_maze(self):
        for prompt, expected in SEEN:
            self.assertEqual(ask(prompt), expected, prompt[:80])

    def test_changed_or_inconsistent_tasks_are_left_alone(self):
        for prompt in (
            "",
            "What would you automate first, and why?",
            "Level 5. Square each of these numbers, then add the squares, then subtract 7: 5, 8. Type a number.",
            "Level 5. Square each of these numbers, then add the squares: 5, 8 and nine. Type a number.",
            "Level 1. You buy 4 snacks. They cost ₹47, 76, 42. You pay ₹200. How much change do you get, in ₹? Type a number.",
            "Level 1. Here are 3 sales rows as CSV:\nregion,qty,price\nWest,6,66\nWhat is the total revenue (qty × price) for West? Type a number.",
            "Level 1. Here are 4 invoice amounts: 1, 2, 3. What is the median (middle value)? Type a number.",
            'Level 4. The whiteboard says "abc". It uses a different cipher. What is the original text?',
            'Level 3. The whiteboard says "abc". This is a Vigenère cipher with the key "maze". Spaces use the key too. What is the original text?',
            "Level 1. The firewall allows 10.0.0.0/40. How many of these addresses does it allow? 10.0.0.1. Type a number.",
            "The locksmith's note is in Base64: /w==. Decode it. Type the text.",
        ):
            self.assertIsNone(ask(prompt), prompt)

    def test_tasks_with_several_questions_are_left_alone(self):
        self.assertIsNone(ask(SEEN[3][0], questions=[{"id": "a", "label": "also?"}]))

    def test_the_solver_uses_them_without_any_model(self):
        solver = Solver([], calculators=(calculate,))
        proposal = solver.solve(Task("t", SEEN[1][0]))
        self.assertEqual((proposal.answer, proposal.confident), ("35", True))
        self.assertIsNone(solver.solve(Task("t", "Write a poem.")).answer)


if __name__ == "__main__":
    unittest.main()
