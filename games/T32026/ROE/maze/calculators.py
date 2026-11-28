"""Exact calculators for common computation tasks, so they need no model.

Each one answers only when the whole task matches its pattern and the data is consistent; otherwise it returns
None and the models (or you) handle the task. The wording comes from the practice maze run of 28 Nov 2026,
where these methods gave correct answers; the numbers are always read from the task.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
from typing import Optional

from gameagent.core.answering import Task


def _numbers(text: str) -> list[int]:
    parts = [p.strip() for p in re.split(r",| and ", text) if p.strip()]
    if not parts or not all(re.fullmatch(r"-?\d+", p) for p in parts):
        raise ValueError("not a list of whole numbers")
    return [int(p) for p in parts]


def _shift(text: str, back: int) -> str:
    return re.sub(r"[a-z]", lambda m: chr((ord(m[0]) - 97 - back) % 26 + 97), text)


def revenue(q: str):
    """Only the plain question: any extra rule between the rows and the question leaves it to a model."""
    m = re.search(r"(?:Here are (\d+) sales rows|Sales rows) as CSV:\n((?:order_id,)?region,qty,price)\n((?:[\w,]+\n)+)"
                  r"What is the total revenue \(qty × price\) for (\w+)\? Type a number\.", q)
    if not m:
        return None
    columns = m[2].split(",")
    rows = [line.split(",") for line in m[3].strip().split("\n")]
    if any(len(row) != len(columns) for row in rows) or (m[1] and len(rows) != int(m[1])):
        return None
    if "order_id" in columns and len({row[0] for row in rows}) != len(rows):
        return None  # repeated orders: the task does not say what to do with them
    at = {name: columns.index(name) for name in columns}
    return sum(int(r[at["qty"]]) * int(r[at["price"]]) for r in rows if r[at["region"]] == m[4])


def delivered_revenue(q: str):
    m = re.search(r"Sales rows \(some quantities are missing\):\norder_id,region,qty,price\n((?:\d+,\w+,\d*,\d+\n)+)"
                  r"Rows with a missing quantity were never delivered\. Leave them out\. What is the total revenue for (\w+)\? Type a number\.", q)
    if not m:
        return None
    rows = [line.split(",") for line in m[1].split()]
    if len({r[0] for r in rows}) != len(rows):
        return None
    return sum(int(qty) * int(price) for _, region, qty, price in rows if region == m[2] and qty)


def counted_once_revenue(q: str):
    m = re.search(r"sent some orders twice\. Each order_id is one real order:\norder_id,region,qty,price\n((?:\d+,\w+,\d+,\d+\n)+)"
                  r"Count each order once\. What is the total revenue for (\w+)\? Type a number\.", q)
    if not m:
        return None
    orders: dict = {}
    for line in m[1].split():
        if orders.setdefault(line.split(",")[0], line) != line:
            return None  # two different rows with one id: the task does not say which is real
    rows = [line.split(",") for line in orders.values()]
    return sum(int(qty) * int(price) for _, region, qty, price in rows if region == m[2])


def routing_table(q: str):
    m = re.search(r"A router has this routing table \(network → interface\):\n((?:\d+\.\d+\.\d+\.\d+/\d+ → \w+\n)+)A packet goes to (\d+\.\d+\.\d+\.\d+)\. "
                  r"The router uses the most specific route that contains the address\. Which interface", q)
    if not m:
        return None
    target, best = _ip(m[2]), (-1, None)
    for address, length, interface in re.findall(r"(\d+\.\d+\.\d+\.\d+)/(\d+) → (\w+)", m[1]):
        base, bits = _ip(address), int(length)
        if base is None or target is None or bits > 32:
            return None
        if base >> (32 - bits) == target >> (32 - bits) and bits > best[0]:
            best = (bits, interface)
    return best[1]


def manifest_mismatches(q: str):
    m = re.search(r"manifest of SHA-256 hashes \(first (\d+) hex characters\):\n((?:[\w.-]+\s+[0-9a-f]+\n)+)"
                  r"These are the files you downloaded \(exact contents, no newline at the end\):\n((?:[\w.-]+: .+\n)+)"
                  r"How many files do not match the manifest\?", q)
    if not m:
        return None
    wanted = dict(re.findall(r"^([\w.-]+)\s+([0-9a-f]+)$", m[2], re.M))
    files = dict(re.findall(r"^([\w.-]+): (.+)$", m[3], re.M))
    if set(wanted) != set(files) or any(len(h) != int(m[1]) for h in wanted.values()):
        return None
    return sum(hashlib.sha256(files[n].encode()).hexdigest()[: int(m[1])] != wanted[n] for n in files)


def change(q: str):
    m = re.search(r"You buy (\d+) snacks\. They cost ₹([\d, ]+)\. You pay ₹(\d+)\. How much change", q)
    if not m:
        return None
    costs = _numbers(m[2])
    return int(m[3]) - sum(costs) if len(costs) == int(m[1]) else None


def page_cost(q: str):
    m = re.search(r"printed jobs of ([\d, and]+) pages\. The first (\d+) pages in total cost ₹(\d+) each\. "
                  r"Each page after that costs ₹(\d+)\. What is the total cost", q)
    if not m:
        return None
    pages, first, price, later = sum(_numbers(m[1])), int(m[2]), int(m[3]), int(m[4])
    return min(pages, first) * price + max(0, pages - first) * later


def sum_of_squares(q: str):
    m = re.search(r"Square each of these numbers, then add the squares: ([\d, and-]+)\. Type a number", q)
    return sum(n * n for n in _numbers(m[1])) if m else None


def multiply_and_add(q: str):
    m = re.search(r"Multiply each of these numbers by (\d+), then add the results: ([\d, and-]+)\. Type a number", q)
    return int(m[1]) * sum(_numbers(m[2])) if m else None


def prime_count(q: str):
    m = re.search(r"How many of these numbers are prime: ([\d, and]+)\?", q)
    if not m:
        return None
    values = _numbers(m[1])
    if max(values) > 10**12:
        return None
    return sum(1 for n in values if n > 1 and all(n % d for d in range(2, int(n**0.5) + 1)))


def median(q: str):
    m = re.search(r"Here are (\d+) [\w ]+: ([\d, and]+)\. What is the median \(", q)
    if not m:
        return None
    values = sorted(_numbers(m[2]))
    if len(values) != int(m[1]):
        return None
    half = len(values) // 2
    if len(values) % 2:
        return values[half]
    total = values[half - 1] + values[half]
    return total // 2 if total % 2 == 0 else total / 2


def cipher(q: str):
    text = re.search(r'The whiteboard says "([a-z ]+)"', q)
    if not text:
        return None
    secret = text[1]
    key = re.search(r'Vigenère cipher with the key "([a-z]+)"', q)
    if key:
        if "Spaces do not use the key" not in q:
            return None
        shifts = iter([ord(key[1][i % len(key[1])]) - 97 for i in range(len(secret))])
        return re.sub(r"[a-z]", lambda m: chr((ord(m[0]) - 97 - next(shifts)) % 26 + 97), secret)
    known = re.search(r"Each letter moved (\d+) places forward", q)
    if known:
        return _shift(secret, int(known[1]))
    clue = re.search(r'same number of places\. You do not know the number\. The last word is "?(\w+)"?\.', q)
    if clue:
        for back in range(26):
            if _shift(secret.split()[-1], back) == clue[1]:
                return _shift(secret, back)
    return None


def log_time(q: str):
    m = re.search(r"What is the total response time \(ms\) of the requests with status ([\d, or]+)\?", q)
    if not m:
        return None
    wanted = set(re.findall(r"\d{3}", m[1]))
    rows = re.findall(r"^/\S+ (\d{3}) (\d+)$", q, re.M)
    return sum(int(ms) for status, ms in rows if status in wanted) if rows and wanted else None


def _ip(text: str) -> Optional[int]:
    parts = [int(p) for p in text.split(".")]
    if len(parts) != 4 or any(p > 255 for p in parts):
        return None
    return (parts[0] << 24) | (parts[1] << 16) | (parts[2] << 8) | parts[3]


def addresses_in_range(q: str):
    m = re.search(r"allows? (\d+\.\d+\.\d+\.\d+)/(\d+)\. How many of these addresses does it allow\? ([\d., ]+)\. Type", q)
    if not m or not 0 <= int(m[2]) <= 32:
        return None
    network, size = _ip(m[1]), 2 ** (32 - int(m[2]))
    found = [_ip(a) for a in re.findall(r"\d+\.\d+\.\d+\.\d+", m[3])]
    if network is None or not found or None in found:
        return None
    network -= network % size
    return sum(1 for a in found if network <= a < network + size)


def hex_to_ipv4(q: str):
    m = re.search(r"label says 0x([0-9a-fA-F]{8})\. (?:Write it as an IPv4 address with dots|That is an IPv4 address in hex\. Write it with dots)", q)
    return ".".join(str(b) for b in bytes.fromhex(m[1])) if m else None


def word_count(q: str):
    m = re.search(r'How many times does the word "(\w+)" appear in this text\? Count whole words\. Text: (.+)$', q, re.S)
    if not m:
        return None
    return sum(1 for w in m[2].split() if re.sub(r"[^a-z0-9-]", "", w.lower()) == m[1].lower())


def sha_prefix(q: str):
    m = re.search(r"What are the first (\d+) characters of the SHA-256 hash \(in hex\) of this exact text: (\S+)\s*$", q)
    return hashlib.sha256(m[2].encode()).hexdigest()[: int(m[1])] if m else None


def matching_file(q: str):
    start = re.search(r"SHA-256 hash that starts with ([0-9a-f]{6,64})\.", q)
    ask = re.search(r"Which file is the real one\?", q)
    if not start or not ask or "no newline at the end" not in q:
        return None
    files = re.findall(r"^([\w.-]+\.\w+): (.+)$", q, re.M)
    matches = [name for name, content in files if hashlib.sha256(content.encode()).hexdigest().startswith(start[1])]
    return matches[0] if len(matches) == 1 else None


def range_overlap(q: str):
    m = re.search(r"Team A uses (\d+\.\d+\.\d+\.\d+)/(\d+)\. Team B uses (\d+\.\d+\.\d+\.\d+)/(\d+)\. How many addresses do both networks contain\?", q)
    if not m or int(m[2]) > 32 or int(m[4]) > 32:
        return None
    ranges = []
    for address, length in ((m[1], int(m[2])), (m[3], int(m[4]))):
        base, size = _ip(address), 2 ** (32 - length)
        if base is None:
            return None
        base -= base % size
        ranges.append((base, base + size))
    return max(0, min(r[1] for r in ranges) - max(r[0] for r in ranges))


def sha_with_newline(q: str):
    m = re.search(r"A file contains the text (\S+) followed by one newline character \(\\n\), as most editors save it\. "
                  r"What are the first (\d+) hex characters of the file's SHA-256 hash\?", q)
    return hashlib.sha256((m[1] + "\n").encode()).hexdigest()[: int(m[2])] if m else None


def sha_utf8(q: str):
    m = re.search(r"What are the first (\d+) hex characters of the SHA-256 hash of the UTF-8 bytes of this exact text: (.+?)\s*$", q)
    return hashlib.sha256(m[2].encode("utf-8")).hexdigest()[: int(m[1])] if m else None


def unreachable_gateway(q: str):
    m = re.search(r"servers have these settings:\n((?:\w+\s+address \d+\.\d+\.\d+\.\d+/\d+\s+gateway \d+\.\d+\.\d+\.\d+\n)+)"
                  r"One server cannot reach its gateway, because the gateway is not in that server's own subnet\. Which server", q)
    if not m:
        return None
    bad = []
    for name, address, length, gateway in re.findall(r"(\w+)\s+address (\d+\.\d+\.\d+\.\d+)/(\d+)\s+gateway (\d+\.\d+\.\d+\.\d+)", m[1]):
        a, g, bits = _ip(address), _ip(gateway), int(length)
        if a is None or g is None or bits > 32:
            return None
        if a >> (32 - bits) != g >> (32 - bits):
            bad.append(name)
    return bad[0] if len(bad) == 1 else None


def joined_revenue(q: str):
    m = re.search(r"Two tables\. Orders:\norder_id,region,product,qty\n((?:\d+,\w+,\w+,\d+\n)+)Prices:\nproduct,price\n((?:\w+,\d+\n)+)"
                  r"Join them on product\. What is the total revenue \(qty × price\) for (\w+)\? Type a number\.", q)
    if not m:
        return None
    orders = [line.split(",") for line in m[1].split()]
    prices = [line.split(",") for line in m[2].split()]
    table = {name: int(value) for name, value in prices}
    if len(table) != len(prices) or len({o[0] for o in orders}) != len(orders) or any(o[2] not in table for o in orders):
        return None  # duplicate or missing rows: the task does not say what to do
    return sum(int(qty) * table[product] for _, region, product, qty in orders if region == m[3])


def hex_bytes(q: str):
    m = re.search(r"shows bytes in hex: ((?:[0-9a-fA-F]{2} )*[0-9a-fA-F]{2})\. Each byte is one ASCII character\. What text do they spell\?", q)
    if not m:
        return None
    data = bytes.fromhex(m[1].replace(" ", ""))
    return data.decode("ascii") if all(32 <= b < 127 for b in data) else None


def base64_note(q: str):
    m = re.search(r"in Base64: ([A-Za-z0-9+/]+={0,2})\. Decode it", q)
    if not m:
        return None
    return base64.b64decode(m[1] + "=" * (-len(m[1]) % 4)).decode("utf-8")


def route_choice(q: str):
    m = re.search(r"A router has (\d+) routes: (.+?) Everything else goes to (\w+)\. A packet goes to (\d+\.\d+\.\d+\.\d+)\. Which interface", q, re.S)
    if not m:
        return None
    routes = re.findall(r"(\d+\.\d+\.\d+\.\d+)/(\d+) goes to (\w+)\.", m[2])
    target = _ip(m[4])
    if len(routes) != int(m[1]) - 1 or target is None or " ".join(f"{a}/{b} goes to {c}." for a, b, c in routes) != " ".join(m[2].split()):
        return None
    best = (-1, m[3])
    for address, length, interface in routes:
        base, bits = _ip(address), int(length)
        if base is None or bits > 32:
            return None
        if base >> (32 - bits) == target >> (32 - bits) and bits > best[0]:
            best = (bits, interface)
    return best[1]


def different_addresses(q: str):
    m = re.search(r"requests from these addresses: ([\d. ,]+)\. How many different addresses are there\?", q)
    if not m:
        return None
    found = [a for a in re.split(r"[ ,]+", m[1]) if a]
    if not all(re.fullmatch(r"\d+\.\d+\.\d+\.\d+", a) and _ip(a) is not None for a in found):
        return None
    return len(set(found))


def nth_smallest(q: str):
    m = re.search(r"times to answer (\d+) requests, in milliseconds: ([\d, and]+)\. Sort the times from smallest to largest\. "
                  r"What is the (\d+)(?:st|nd|rd|th) time\?", q)
    if not m:
        return None
    values, wanted = sorted(_numbers(m[2])), int(m[3])
    return values[wanted - 1] if len(values) == int(m[1]) and 1 <= wanted <= len(values) else None


ALL = (route_choice, different_addresses, nth_smallest, revenue, change, page_cost, sum_of_squares, multiply_and_add, prime_count, median, cipher, log_time, addresses_in_range,
       hex_to_ipv4, word_count, sha_prefix, matching_file, range_overlap, sha_with_newline, routing_table, manifest_mismatches, sha_utf8, unreachable_gateway,
       joined_revenue, delivered_revenue, counted_once_revenue, hex_bytes, base64_note)


def calculate(task: Task) -> Optional[str]:
    """The answer when exactly one calculator recognises the task, else None."""
    if task.questions:
        return None
    answers = []
    for method in ALL:
        try:
            result = method(task.prompt.strip())
        except (ValueError, KeyError, IndexError, OverflowError, UnicodeError, binascii.Error):
            continue
        if result is not None:
            answers.append(str(result))
    return answers[0] if len(set(answers)) == 1 else None
