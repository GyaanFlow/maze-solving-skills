"""Calculators against wordings and levels seen on the v4 practice maze (28 Nov 2026). The maze accepted these answers."""
import unittest

from gameagent.core.answering import Task
from games.T32026.ROE.maze.calculators import calculate

SEEN = [
    ("Level 1. A server rack label says 0x832e2a71. That is an IPv4 address in hex. Write it with dots, for example 10.1.2.3.", "131.46.42.113"),
    ("Level 2. The download page says the real file has a SHA-256 hash that starts with 7ddc9363. Here are four files and their exact contents "
     "(no newline at the end):\nreport-1.txt: socket kernel 92\nreport-2.txt: matrix cache 69\nreport-3.txt: tensor buffer 36\n"
     "report-4.txt: pixel binary 82\nWhich file is the real one? Type its name.", "report-2.txt"),
    ("Level 3. A file contains the text matrix-branch-863 followed by one newline character (\\n), as most editors save it. What are the first 8 "
     "hex characters of the file's SHA-256 hash?", "597bd130"),
    ("Level 3. Two teams set up networks. Team A uses 10.218.253.0/24. Team B uses 10.218.253.64/26. How many addresses do both networks "
     "contain? Type 0 if they do not overlap.", "64"),
    ("Level 4. A router has this routing table (network → interface):\n10.28.0.0/16 → vpn0\n0.0.0.0/0 → eth3\n10.28.132.128/26 → eth0\n"
     "10.28.128.0/20 → wan0\nA packet goes to 11.0.9.190. The router uses the most specific route that contains the address. Which interface "
     "does the packet leave from? Type the interface name.", "eth3"),
    ("Level 5. Five servers have these settings:\nweb1  address 10.138.195.51/25  gateway 10.138.195.1\nauth1  address 10.138.196.104/25  "
     "gateway 10.138.196.1\napi1  address 10.138.197.68/25  gateway 10.138.198.1\nweb2  address 10.138.198.6/25  gateway 10.138.198.1\n"
     "queue1  address 10.138.199.54/25  gateway 10.138.199.1\nOne server cannot reach its gateway, because the gateway is not in that server's "
     "own subnet. Which server is it? Type its name.", "api1"),
    ("Level 1. Sales rows as CSV:\norder_id,region,qty,price\n1003,South,3,19\n1006,South,3,24\n1024,North,1,24\n1036,North,4,19\n"
     "What is the total revenue (qty × price) for North? Type a number.", "100"),
    ("Level 2. Two tables. Orders:\norder_id,region,product,qty\n1001,West,samosa,2\n1006,North,samosa,8\n1009,West,vada,3\nPrices:\n"
     "product,price\nvada,48\nsamosa,89\nJoin them on product. What is the total revenue (qty × price) for West? Type a number.", "322"),
    ("Level 3. Sales rows (some quantities are missing):\norder_id,region,qty,price\n1001,East,7,43\n1007,North,,46\n1043,East,2,46\nRows with a "
     "missing quantity were never delivered. Leave them out. What is the total revenue for East? Type a number.", "393"),
    ("Level 4. The shop's system sent some orders twice. Each order_id is one real order:\norder_id,region,qty,price\n1030,East,2,53\n"
     "1030,East,2,53\n1049,South,9,47\n1060,East,2,47\nCount each order once. What is the total revenue for East? Type a number.", "200"),
    ('Level 2. The whiteboard says "hsjkwj umjkgj vsls". Each letter moved forward by the same number of places. You do not know the number. '
     'The last word is "data". What is the original text?', "parser cursor data"),
    ('Level 3. The whiteboard says "cggux mgxebx zialox". It is a Vigenère cipher with the key "agent". Letter i of the key (a = 0, b = 1, …) '
     "moved letter i of the text forward. Spaces do not use the key. What is the original text?", "cache matrix tensor"),
    ("Level 4. A sticky note shows bytes in hex: 63 6f 6d 6d 69 74. Each byte is one ASCII character. What text do they spell?", "commit"),
]


def ask(prompt):
    return calculate(Task("t", prompt))


class NewWordings(unittest.TestCase):
    def test_answers_the_maze_accepted(self):
        for prompt, expected in SEEN:
            self.assertEqual(ask(prompt), expected, prompt[:90])

    def test_extra_rules_or_unclear_data_are_left_alone(self):
        sales = SEEN[6][0]
        for prompt in (
            sales.replace("What is the total", "Refunded orders do not count. What is the total"),
            sales.replace("1006,South,3,24", "1003,South,3,25"),
            SEEN[9][0].replace("1030,East,2,53\n1049", "1030,East,3,53\n1049"),
            SEEN[2][0].replace("one newline character", "two newline characters"),
            SEEN[5][0].replace("gateway 10.138.198.1\nweb2", "gateway 10.138.197.1\nweb2"),
        ):
            self.assertIsNone(ask(prompt), prompt[:120])


if __name__ == "__main__":
    unittest.main()
