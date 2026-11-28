"""A stand-in "model" program for rehearsals: reads the prompt, answers the simulator's task types.

    --model "command:python tests/rehearsal_model.py"
"""
import datetime
import re
import sys


def answer(prompt: str):
    if m := re.search(r"What is (\d+) \+ (\d+)\?", prompt):
        return int(m[1]) + int(m[2])
    if m := re.search(r"What is (\d+) \* (\d+) \+ (\d+)\?", prompt):
        return int(m[1]) * int(m[2]) + int(m[3])
    if m := re.search(r"Add these numbers: ([-\d, ]+)\.", prompt):
        return sum(int(n) for n in m[1].split(","))
    if m := re.search(r"letter a appear in (\w+)\?", prompt):
        return m[1].count("a")
    if m := re.search(r"Sort these words alphabetically: ([a-z, ]+)\.", prompt):
        return ",".join(sorted(w.strip() for w in m[1].split(",")))
    if m := re.search(r"Which weekday was (\d{4}-\d\d-\d\d)\?", prompt):
        return datetime.date.fromisoformat(m[1]).strftime("%A")
    if "number did the observatory screen show" in prompt:
        return 42
    return "UNKNOWN"


def main() -> None:
    sys.stdin.reconfigure(encoding="utf-8")
    prompt = sys.stdin.read()
    result = answer(prompt)
    if "Write one Python program" in prompt:
        print(f"```python\nprint({result!r})\n```")
    else:
        print(f"ANSWER: {result}")


if __name__ == "__main__":
    main()
