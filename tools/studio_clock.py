"""Map ESP32 uptime to the computer's monotonic clock using USB round trips."""

from collections import deque
from dataclasses import dataclass, replace


MAX_ROUND_TRIP_NS = 25_000_000
SAMPLE_WINDOW_NS = 6_000_000_000
MIN_SAMPLES = 3


@dataclass(frozen=True)
class ClockEstimate:
    offset_ns: int
    round_trip_ns: int
    observed_ns: int

    def expired(self, now_ns):
        return now_ns - self.observed_ns > SAMPLE_WINDOW_NS

    def host_time_ns(self, board_ms):
        return board_ms * 1_000_000 + self.offset_ns


class BoardClock:
    def __init__(self):
        self.observations = deque()
        self.last_board_us = None
        self.synchronized = False

    def observe(self, sent_ns, received_ns, board_us):
        if self.last_board_us is not None and board_us < self.last_board_us:
            self.observations.clear()
            self.synchronized = False
        self.last_board_us = board_us
        round_trip = received_ns - sent_ns
        if 0 <= round_trip <= MAX_ROUND_TRIP_NS:
            midpoint = sent_ns + round_trip // 2
            self.observations.append(ClockEstimate(midpoint - board_us * 1000,
                                                    round_trip, received_ns))

    def estimate(self, now_ns):
        while self.observations and self.observations[0].expired(now_ns):
            self.observations.popleft()
        if not self.observations:
            self.synchronized = False
        elif len(self.observations) >= MIN_SAMPLES:
            self.synchronized = True
        if not self.synchronized:
            return None
        best = min(self.observations, key=lambda sample: sample.round_trip_ns)
        # A newer valid probe keeps the link fresh even if an earlier probe gives
        # the best offset and is about to age out between reader iterations.
        return replace(best, observed_ns=self.observations[-1].observed_ns)
