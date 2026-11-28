"""Time source. The simulator swaps in a virtual clock so a 45-minute game runs in seconds."""
from __future__ import annotations

import time


class Clock:
    def now_ms(self) -> float:
        return time.time() * 1000.0

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


class VirtualClock(Clock):
    def __init__(self, start_ms: float = 1_000_000.0) -> None:
        self.t = float(start_ms)

    def now_ms(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            self.t += max(seconds * 1000.0, 0.001)  # always advance, or tiny float remainders loop forever
