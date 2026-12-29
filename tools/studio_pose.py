"""Choose a drum from calibrated gravity directions while the stick is at rest."""

from dataclasses import dataclass
import math


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _angular_limit(degrees):
    return math.cos(math.radians(degrees))


@dataclass(frozen=True)
class PoseUpdate:
    action: str
    note: int | None = None


class PoseSelector:
    def __init__(self):
        self.poses = {}
        self.enabled = False
        self.capturing = None
        self.capture_start = 0
        self.clear_stillness()

    def clear_stillness(self):
        self.anchor = None
        self.since = 0
        self.total = (0.0, 0.0, 0.0)
        self.count = 0

    def begin_capture(self, note, now_ms):
        self.capturing = note
        self.capture_start = now_ms
        self.clear_stillness()

    def cancel_capture(self):
        self.capturing = None
        self.clear_stillness()

    def update(self, sample):
        capture = self.capturing
        if capture is not None:
            elapsed = sample.ms - self.capture_start
            if elapsed > 6000:
                self.cancel_capture()
                return PoseUpdate("timeout", capture)
            if elapsed < 1000:
                return None
        elif not self.enabled or len(self.poses) < 2:
            return None

        length = math.hypot(sample.ax, sample.ay, sample.az)
        if sample.phase != 0 or sample.speed > 28 or not 830 <= length <= 1170:
            self.clear_stillness()
            return None
        pose = tuple(value / length for value in (sample.ax, sample.ay, sample.az))
        if (self.anchor is None or sample.ms < self.since or
                _dot(pose, self.anchor) < _angular_limit(6)):
            self.clear_stillness()
            self.anchor = pose
            self.since = sample.ms
        # A USB gap must not count as a stable pose.
        if self.count and sample.ms - self.last_sample_ms > 65:
            self.clear_stillness()
            self.anchor = pose
            self.since = sample.ms
        self.last_sample_ms = sample.ms
        self.count += 1
        self.total = tuple(a + b for a, b in zip(self.total, pose))
        dwell_ms = 300 if capture is not None else 180
        if sample.ms - self.since < dwell_ms or self.count < 5:
            return None
        # Bound the accumulated history so a long hold doesn't dilute the latest pose.
        average = tuple(value / math.hypot(*self.total) for value in self.total)
        if capture is not None:
            self.cancel_capture()
            for other, reference in self.poses.items():
                if other != capture and _dot(average, reference) > _angular_limit(25):
                    return PoseUpdate("too_close", other)
            self.poses[capture] = average
            return PoseUpdate("saved", capture)

        self.total = average
        self.count = 5
        scores = sorted(((_dot(average, ref), note) for note, ref in self.poses.items()), reverse=True)
        best, note = scores[0]
        separation = (math.acos(max(-1, min(1, scores[1][0]))) -
                      math.acos(max(-1, min(1, best))))
        if best >= _angular_limit(16) and separation >= math.radians(7):
            return PoseUpdate("select", note)
        return None
